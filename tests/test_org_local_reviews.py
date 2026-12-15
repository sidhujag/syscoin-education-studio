"""Aster's signed-off private drafts remain distinct from owner acceptance."""

from unittest import TestCase

from studio import organization, org_coordination as briefs, org_editions, org_store as store
from tests import test_org_coordination as fixtures


DRAFT = dict(kind="brief", title="Private release notes", body="Two checks, each with its own target.")


class LocalReviews(TestCase):
    def setUp(self):
        c = self.c = fixtures.Coordination()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.r = c.r

    def board(self, **query):
        return organization.read(self.r.swarm,"studio",query,now=self.r.now)

    def pending(self, work=DRAFT, **kw):
        self.c.create("marketing",**kw)
        self.c.turn("coordinator",lead="marketing",status="active")
        self.c.turn("marketing",deliverable=work)

    def blocked(self, revision):
        with store.database(self.r.path) as db:
            with self.assertRaises(store.Conflict):
                briefs.handoff(db,self.r.now,1,revision)
        with self.assertRaises(store.Conflict):
            org_editions.preview(self.r.swarm,dict(project_id=1,revision=revision),now=self.r.now)

    def test_legacy_opt_in_does_not_rewrite_the_review_or_resolve_owner_mail(self):
        self.pending()
        self.c.turn("coordinator",status="done",signal="owner",report="Keep these drafts private.")
        item = self.c.item()
        self.assertFalse(item["local_accepted"])
        question = self.r.one("SELECT id FROM org_events WHERE attention=1")[0]
        self.r.stop()
        with store.database(self.r.path,write=True) as db:
            self.assertEqual(briefs.delegate_local(db,self.r.now),0)
        self.c.call("delegate_decisions",enabled=True)
        self.r.restart()
        with store.database(self.r.path,write=True) as db:
            self.assertEqual(briefs.delegate_local(db,self.r.now),0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_brief_local_reviews").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_project_updates WHERE member_id IS NULL").fetchone())
            self.assertIsNone(db.execute("SELECT resolved_at FROM org_events WHERE id=?",(question,)).fetchone()[0])
        local = self.c.item()
        self.assertTrue(local["local_accepted"])
        self.assertEqual((local["phase"],local["revision"],local["last_author"]),("owner",item["revision"],"coordinator"))
        self.assertEqual(local["local_review"],dict(revision=item["revision"],engineering_work=None,
                         marketing_work=1,accepted_at=self.r.now))
        self.assertEqual(self.board()["counts"],dict(owner=0,local=1))
        self.assertEqual(self.board(reviews="1")["items"],[])
        self.assertEqual(self.board(history="1")["items"],[])
        self.blocked(item["revision"])
        self.assertEqual(self.r.usage()["calls"],3)

    def test_exact_final_review_and_later_separate_owner_acceptance(self):
        self.c.call("delegate_decisions",enabled=True)
        self.c.create("joint",**self.c.source())
        self.c.turn("coordinator",lead="engineering",status="active")
        self.c.turn("engineering",deliverable=DRAFT)
        self.c.turn("coordinator",lead="marketing",status="active")
        self.c.turn("marketing",deliverable=dict(DRAFT,kind="design"))
        self.assertFalse(self.c.item()["local_accepted"])
        self.c.turn("coordinator",status="done")
        mark = self.c.item()["local_review"]
        self.assertEqual((mark["engineering_work"],mark["marketing_work"]),(1,2))
        self.blocked(mark["revision"])
        self.c.decide("accept")
        accepted = self.c.item()
        self.assertEqual(accepted["phase"],"accepted")
        self.assertIsNone(accepted["local_review"])
        self.assertEqual(accepted["local_history"],[mark])
        with store.database(self.r.path) as db:
            with self.assertRaises(store.Conflict):
                briefs.handoff(db,self.r.now,1,mark["revision"])
            packet = briefs.handoff(db,self.r.now,1,accepted["revision"])
            self.assertEqual(packet["review"]["id"],mark["revision"])
        self.assertNotEqual(mark["revision"],accepted["revision"])

    def test_hold_or_new_work_invalidates_local_use_and_preserves_history(self):
        self.c.call("delegate_decisions",enabled=True)
        self.pending(**self.c.source())
        self.c.turn("coordinator",status="done")
        mark = self.c.item()["local_review"]
        self.r.update("UPDATE runs SET status='failed'")
        self.assertEqual(self.c.item()["issue"],"source")
        self.assertFalse(self.c.item()["local_accepted"])
        self.assertEqual(self.board(reviews="1")["items"][0]["local_history"],[mark])
        self.r.update("UPDATE runs SET status='answered'")
        self.assertEqual(self.c.item()["local_review"],mark)
        self.r.ask("marketing")
        self.assertTrue(self.r.tick(after=6,deliverable=dict(DRAFT,revision_of=1)))
        self.assertEqual(self.c.item()["issue"],"revision")
        self.assertFalse(self.c.item()["local_accepted"])
        self.c.decide("return",body="Clarify the second target.")
        self.assertEqual(self.c.item()["phase"],"plan")
        self.assertEqual(self.c.item()["local_history"],[mark])

    def test_no_automatic_acceptance_of_code_or_an_owner_decision(self):
        self.c.call("delegate_decisions",enabled=True)
        self.pending(dict(DRAFT,code="A separate code attachment"))
        self.c.turn("coordinator",status="done")
        self.assertFalse(self.c.item()["local_accepted"])
        self.assertEqual(self.board()["counts"],{"owner":1})
        self.c.decide("archive")
        self.assertEqual(self.c.item()["phase"],"archived")
        self.assertEqual(self.c.item()["local_history"],[])

    def test_ineligible_or_substituted_historical_work_never_inherits_a_receipt(self):
        self.pending()
        self.c.turn("coordinator",status="done")
        with store.database(self.r.path,write=True) as db:
            db.execute("INSERT INTO org_decision_policy VALUES(1,1,1)")
            for kind in ("program","chart","funding","proposal"):
                db.execute("UPDATE org_work SET kind=?",(kind,))
                self.assertEqual(briefs.delegate_local(db,self.r.now),0)
            db.execute("UPDATE org_work SET kind='brief'")
            db.execute("UPDATE org_project_updates SET work_id=NULL WHERE member_id='marketing'")
            self.assertEqual(briefs.delegate_local(db,self.r.now),0)
