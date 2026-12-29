"""Old research evidence is readable and revisable, but cannot schedule new hosted work."""
from unittest import TestCase

from studio import org_research as research, org_store as store
from tests.historical_workspace_fixture import History


class ResearchRetirement(TestCase):
    def setUp(self):
        self.h=History()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def test_fresh_creation_and_preview_are_denied_before_install(self):
        with store.database(self.h.path,write=True) as db:
            draft=dict(decision="assign",title="New special assignment",brief="Compare A and B",
                       criterion="Cited result per subject",trial_rule=None)
            current=dict(draft,action="research_scope",request_id="fresh",version=store.settings(db)["version"],
                         member_id="engineering",subjects=["A","B"])
            for call, data in ((research.owner,current),(research.preview,draft)):
                with self.assertRaisesRegex(ValueError,"independent agent assignments"):
                    call(db,self.h.now,data)
            self.assertFalse(research.installed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_historical_scope_keeps_exact_revision_and_can_be_closed(self):
        h=self.h
        with store.database(h.path,write=True) as db:
            before=store.member(db,"engineering")["next_at"]
            # The historical receipt is explicitly seeded, not admitted by a public action.
            old=research._create(db,h.now,store.member(db,"engineering"),"Past research",
                 "Compare examples","Cited result per subject",["A","B"],rule=None)
            self.assertEqual(store.member(db,"engineering")["next_at"],before)
            view,=research.board(db,h.now)
            self.assertIn("no managed worker",view["waiting"])
            self.assertEqual(view["scope_revision"],old["scope_revision"])
            payload=dict(decision="amend",brief="Compare the current A and B examples",
                         criterion="Cited result per subject",scope_id=old["scope_id"],
                         scope_revision=old["scope_revision"],member_id="engineering",trial_rule=None)
            preview=research.preview(db,h.now,payload)
            self.assertIsNone(preview["trial_rule"])
            revised=research.owner(db,h.now,dict(payload,action="research_scope",request_id="amend",
                        version=store.settings(db)["version"],reason="Exact historical terms",subjects=["A","B"]))
            self.assertEqual(revised["scope_revision"],2)
            event=db.execute("SELECT body,unread FROM org_events WHERE kind='review' ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual((event["body"],event["unread"]),(view["waiting"],0))
            with self.assertRaises(store.Conflict):
                research.preview(db,h.now,payload)
            closed=research.owner(db,h.now,dict(action="research_scope",request_id="close",version=store.settings(db)["version"],
                        member_id="engineering",scope_id=old["scope_id"],scope_revision=2,
                        decision="decline",reason="Close old record"))
            self.assertEqual(closed["scope_revision"],3)
            self.assertEqual(research.board(db,h.now),[])
            self.assertEqual(db.execute("SELECT count(*) FROM org_research_versions").fetchone()[0],3)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
