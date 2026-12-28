"""Current native reader of explicitly retained, unscored hosted result evidence."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_evidence, org_knowledge, org_sessions, org_store as store
from tests import historical_session_fixture, seeded_roster
from tests.native_pg_fixture import reopen_workspace


class Results(TestCase):
    def test_retained_result_withdrawal_hides_only_dependent_notes_and_keeps_audit(self):
        now=1_800_000_000
        workspace=seeded_roster.init(self,now=now)
        actor="rpc"
        answer="Retained independent source answer."
        with store.database(workspace,write=True) as db:
            job,note=historical_session_fixture.seed_completed(db,now,actor,answer,title="Archived result")
            turn=db.execute("SELECT turn FROM org_sessions WHERE id=%s",(job,)).fetchone()[0]
            who=store.member(db,actor)
            linked=store.remember(db,now,actor,"personal",who,"note","Derivative","Indigo workbook.","Retained result")
            unrelated=store.remember(db,now,actor,"personal",who,"note","Unrelated","Separate notebook.","Personal note")
            org_knowledge.depends_on(db,linked,[note])
        def visible(path,expected):
            with patch.object(org_evidence,"_resolve",side_effect=AssertionError("No replay on read")):
                rows=cloud_briefing.read(SimpleNamespace(db_path=path),now+1)["items"]
                cards={r["id"]:r for r in rows if r["category"]=="Task"}
                self.assertEqual(job in cards,expected)
                if expected:
                    self.assertEqual(cards[job]["quality"]["status"],"unscored")
                with store.database(path) as db:
                    who=store.member(db,actor)
                    owner=store.member(db,"coordinator")
                    other=store.member(db,"marketing")
                    for reader in (who,owner):
                        self.assertEqual(job in {r["id"] for r in org_sessions.for_call(db,reader,now+1,f"Task #{job}")},
                                         expected)
                    self.assertFalse(org_sessions.for_call(db,other,now+1,f"Task #{job}"))
                    self.assertEqual(bool(org_sessions.for_call(db,who,now+1,turns=[turn])),expected)
                    self.assertEqual(org_sessions.current(db,[(job,"completed")]),expected)
                    self.assertEqual(db.execute("SELECT answer FROM org_sessions WHERE id=%s",(job,)).fetchone()[0],answer)
                    self.assertFalse(db.table_exists("org_quality"))
                    self.assertFalse(db.table_exists("org_assessments"))
        visible(workspace,True)
        with store.database(workspace,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,note,now=now+1))
        cold=reopen_workspace(self,workspace)
        visible(cold,False)
        with store.database(cold) as db:
            who=store.member(db,actor)
            for key,query in ((note,"archived result"),(linked,"Indigo workbook")):
                self.assertNotIn(key,{m["id"] for m in org_knowledge.search(db,query,member_id=actor,sector=who["sector"])})
                self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=%s",(key,)).fetchone())
            self.assertIn(unrelated,{m["id"] for m in org_knowledge.search(db,"Separate notebook",member_id=actor,sector=who["sector"])})
