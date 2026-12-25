"""Historical reviewer eligibility and direct study actions, not a hosted scheduler."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import org_experiments as history, org_learning as studies, org_store as store
from tests import seeded_roster, test_org_learning

NOW=test_org_learning.NOW
DESIGN=dict(action="propose",source="owner",title="Label the network",
    hypothesis="The new network label reduces setup failures.",subject="Spanish zkSYS manual trial",
    method="Compare confirmed completions using the same network and a changed label.",
    metric="onboarding_completion",direction="up",minimum=5,threshold=10,stop_rule="Stop on an outage.",
    stop_loss=None,artifact="guide-v2",consequential=False,prior_id=0,budget_micros=None,
    baseline=dict(numerator=2,denominator=6),baseline_ref="onboarding record 1")
GOOD=dict(action="review",finding="met",change_bp=5000,reason="2/6 to 5/6. Same eligibility and window.")
ADOPT=dict(action="decide",decision="adopt",share=True,reason="The within-cohort gain cleared the threshold.",
           lesson="Keep the explicit network label in this guide. Check other audiences separately.")



def historical_offers(db):
    """Seed the existing historical reader's schema; never execute a hosted turn."""
    studies.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_study_offers(
        actor TEXT NOT NULL REFERENCES org_members(id), study INTEGER NOT NULL,
        revision INTEGER NOT NULL, offered INTEGER NOT NULL, declined INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(actor,study,revision))""")


class AgentStudies(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"db"
        seeded_roster.init(self.path,NOW)
        self.now=NOW
        self.db=self.enterContext(store.database(self.path,write=True))
        self.db.execute("UPDATE org_control SET enabled=1,budget=96")
        studies.install(self.db)

    def propose(self,actor="rpc",**extra):
        return studies.act(self.db,self.now,actor,dict(DESIGN,**extra))

    def action(self,row,actor,operation,**fields):
        return studies.act(self.db,self.now,actor,dict(action=operation,id=row["id"],revision=row["revision"],**fields))

    def paired(self,**extra):
        design=test_org_learning.with_control(self.db,self.now,dict(DESIGN,artifact="activity",**extra))
        row=self.propose(**design)
        reviews=["community","developers"] if row["consequential"] else []
        return self.action(row,"coordinator" if row["consequential"] else "rpc","start",reviewers=reviews)

    def close_window(self,row,numerator=5):
        self.action(row,"owner","observe",numerator=numerator,denominator=6,source_ref="owner-report")
        self.now=row["end"]
        return studies.get(self.db,self.now,row["id"])

    def review(self,row,who,decision="verify",ref="independent-check"):
        return self.action(row,who,"review",decision=decision,receipt=row["receipt"],
                           evidence_ref=ref,reason="Independent comparison of the counts.")

    def test_explicit_study_action_never_starts_central_work(self):
        self.assertFalse(history._active(self.db))
        row=self.propose()
        self.assertEqual(row["status"],"proposed")
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())
        for table in ("org_study_offers","org_study_turns"):
            self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone())

    def test_exact_scoped_revision_and_authority_do_not_change_other_study(self):
        first=self.action(self.propose(subject="CLI"),"rpc","start")
        second=self.action(self.propose("protocol",subject="SDK"),"protocol","start")
        with self.assertRaises(PermissionError):
            self.action(second,"rpc","stop_study",reason="The wrong fixture.")
        with self.assertRaises(ValueError):
            studies.act(self.db,self.now,"rpc",dict(action="stop_study",reason="No ID."))
        refreshed=self.action(first,"owner","observe",numerator=1,denominator=6,source_ref="Updated count")
        with self.assertRaises(store.Conflict):
            self.action(first,"rpc","stop_study",reason="Stale revision.")
        self.action(refreshed,"rpc","stop_study",reason="No more test devices.")
        self.assertEqual(studies.get(self.db,self.now,second["id"])["status"],"running")

    def test_historical_unassigned_review_is_readable_only_by_current_invited_actor(self):
        row=self.close_window(self.paired())
        historical_offers(self.db)
        people=history._people(self.db)
        reviewer,step=history._route(self.db,row,people)
        self.assertEqual(step,"review")
        self.assertNotEqual(reviewer,"rpc")
        # The exact old decline row remains part of the read-only routing rule.
        self.db.execute("INSERT INTO org_study_offers VALUES(?,?,?,?,1)",
                        (reviewer,row["id"],row["revision"],self.now))
        selected,step=history._route(self.db,row,history._people(self.db))
        self.assertEqual(step,"review")
        self.assertNotEqual(selected,reviewer)
        reviewed=self.review(row,selected)
        self.assertTrue(reviewed["verified"])
        self.assertEqual(history._route(self.db,reviewed,history._people(self.db)),("rpc","decide"))
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_negative_verification_can_share_but_never_adopt(self):
        row=self.close_window(self.paired(),1)
        self.assertFalse(row["meets_threshold"])
        with self.assertRaises(PermissionError):
            self.review(row,"rpc")
        checked=self.review(row,"developers")
        self.assertTrue(checked["verified"])
        with self.assertRaises(store.Conflict):
            self.action(checked,"rpc","decide",decision="adopt",reason="Unsupported",lesson="Wrong.",share=True)
        rejected=self.action(checked,"rpc","decide",decision="reject",reason="Trial fell short.",
                             lesson="Label confused readers.",share=True)
        self.assertEqual(studies.lessons(self.db,self.now)[0]["id"],rejected["id"])
        disputed=self.action(rejected,"engineering","challenge",reason="Recheck the wording.")
        self.assertFalse(studies.lessons(self.db,self.now))
        resolved=self.action(disputed,"coordinator","resolve",reason="Independent recheck.")
        self.assertFalse(resolved["verified"])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_milestones").fetchone())

    def test_stale_review_replaced_and_stopped_study_cannot_be_verified(self):
        row=self.close_window(self.paired(consequential=True))
        first,second=row["assigned_reviewers"]
        self.db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(self.now,first))
        fresh=self.action(row,"coordinator","resolve",reviewers=["marketing",second],reason="New current reviewer.")
        with self.assertRaises(store.Conflict):
            self.review(row,second)
        stopped=self.action(fresh,"owner","stop_study",reason="Source unavailable.")
        with self.assertRaises(store.Conflict):
            self.review(stopped,second)
        self.assertFalse(stopped["verified"])

    def test_explicit_share_uses_actual_authority_and_existing_review(self):
        row=self.review(self.close_window(self.paired()),"developers")
        private=self.action(row,"rpc","decide",decision="adopt",reason="Threshold met.",lesson="Use exact label.",share=False)
        self.assertFalse(studies.lessons(self.db,self.now))
        with self.assertRaises(PermissionError):
            self.action(private,"marketing","share")
        shared=self.action(private,"rpc","share")
        self.assertEqual(studies.lessons(self.db,self.now)[0]["lesson"],shared["lesson"])
