"""Prior CI follow-up evidence is read without scheduling another repair."""
from studio import org_ci_followup as followup, org_initiative, org_store as store
from tests.test_org_initiative import PriorProposal
from tests.historical_engineering_fixture import HEAD


class HistoricalFollowup(PriorProposal):
    def seed(self, *, proposal=None, checked=True, draft="draft", proof=True):
        self.job()
        self.draft(state=draft,number=25,report=dict(head=HEAD,number=25,status=draft,ci="failed",failed=["build"]))
        if proposal:
            self.proposal(decision=proposal)
        with store.database(self.path,write=True) as db:
            db.execute("""CREATE TABLE org_ci_followups(job BIGINT PRIMARY KEY,authority BIGINT,proof TEXT DEFAULT '',
                checked BIGINT DEFAULT 0,proposal BIGINT)""")
            db.execute("INSERT INTO org_ci_followups VALUES(1,1,%s,%s,%s)", (
                store.compact(dict(job=1,pull=25,head=HEAD,failed=["build"])) if proof else "",
                self.now if checked else 0,1 if proposal else None))

    def test_prior_decline_keeps_one_receipt_without_dispatch(self):
        self.seed(proposal="decline")
        self.restart()
        with store.database(self.path) as db:
            self.assertEqual(followup.receipt(db,1,self.now),"Private proposal #1 · declined")
            self.assertFalse(org_initiative.targets(db,self.now))
            self.assertIsNone(followup.receipt(db,25,self.now))
            self.assertEqual(db.execute("SELECT count(*) FROM org_coding").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT * FROM org_grant_claims").fetchone())

    def test_withheld_or_missing_evidence_not_a_verified_followup(self):
        self.seed(checked=False)
        with store.database(self.path) as db:
            self.assertIn("CI evidence changed",followup.receipt(db,1,self.now))
            self.assertFalse(org_initiative.targets(db,self.now))
        self.update("UPDATE org_ci_followups SET proof='' WHERE job=1")
        with store.database(self.path) as db:
            self.assertIsNone(followup.receipt(db,1,self.now))
