"""Historical study receipts and current assignment, no hosted resume action."""
from unittest import TestCase

from studio import org_learning as studies, org_store as store, organization
from tests import historical_workspace_fixture as historical, test_org_experiments as agents, test_org_learning as learning


class ResumeStudy(TestCase):
    def setUp(self):
        self.host=h=historical.History()
        self.addCleanup(h.doCleanups)
        h.setUp()
        with store.database(h.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")  # archived state
            for table in ("org_study_offers","org_study_turns"):
                self.assertFalse(db.table_exists(table))
            proposal=learning.with_control(db,h.now,dict(agents.DESIGN,artifact="activity"))
            row=studies.act(db,h.now,"rpc",proposal)
            row=studies.act(db,h.now,"rpc",dict(action="start",id=row["id"],revision=row["revision"],
                                                reviewers=["operations"]))
            studies.act(db,h.now,"owner",dict(action="observe",id=row["id"],revision=row["revision"],
                        numerator=5,denominator=6,source_ref="Second report"))
            h.now=row["end"]
            studies.tick(db,h.now)
            self.card=studies.get(db,h.now,row["id"])
            self.assertEqual((self.card["status"],self.card["assigned_reviewers"],self.card["lead_id"]),("review",["operations"],"rpc"))
            self.assertFalse(self.card["review_complete"])

    def snapshot(self,actor="operations"):
        with store.database(self.host.path) as db:
            return studies.get(db,self.host.now,self.card["id"],actor)

    def test_old_resume_route_cannot_initiate_new_central_work(self):
        h=self.host
        self.assertFalse(h.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))
        version=h.one("SELECT version FROM org_control")[0]
        request=dict(action="resume_turn",request_id="old-resume",turn_id=1,version=version,confirm_spend=True)
        with self.assertRaises(ValueError):
            organization.act(h.swarm,request,now=h.now)
        self.assertFalse(h.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))
        self.assertFalse(h.rows("SELECT 1 FROM org_receipts WHERE request_id='old-resume'"))

    def test_exact_historical_review_is_current_after_restart_and_settles_once(self):
        h=self.host
        earlier=self.snapshot()
        h.restart()
        self.assertEqual(earlier,self.snapshot())
        with store.database(h.path,write=True) as db:
            review=dict(action="review",id=earlier["id"],revision=earlier["revision"],receipt=earlier["receipt"],
                        decision="verify",evidence_ref="historical-check",reason="Independent counts.")
            row=studies.act(db,h.now,"operations",review)
            with self.assertRaises(store.Conflict):
                studies.act(db,h.now,"operations",review)
            self.assertEqual([r["actor"] for r in row["reviewers"]],["operations"])
            self.assertEqual((row["status"],row["lead_id"],row["assigned_reviewers"]),("review","rpc",["operations"]))
            self.assertTrue(row["review_complete"])
            self.assertFalse(db.table_exists("org_turns"))

    def test_closed_study_never_accepts_old_revision(self):
        h=self.host
        before=self.snapshot()
        with store.database(h.path,write=True) as db:
            studies.act(db,h.now,"owner",dict(action="stop_study",id=self.card["id"],
                        revision=self.card["revision"],reason="Trial ended."))
            with self.assertRaises(store.Conflict):
                studies.act(db,h.now,"operations",dict(action="review",id=before["id"],revision=before["revision"],
                            receipt=before["receipt"],decision="verify",evidence_ref="late-check",reason="Late."))

    def test_reassigned_review_keeps_exact_new_revision_and_reviewer(self):
        h=self.host
        old=self.snapshot()
        with store.database(h.path,write=True) as db:
            row=studies.act(db,h.now,"coordinator",dict(action="resolve",id=self.card["id"],
                            revision=self.card["revision"],reviewers=["auxpow"],reason="Independent check."))
            self.assertNotEqual(row["revision"],old["revision"])
            self.assertEqual((row["status"],row["assigned_reviewers"]),("review",["auxpow"]))
            self.assertFalse(row["review_complete"])
            with self.assertRaises(PermissionError):
                studies.act(db,h.now,"operations",dict(action="review",id=row["id"],revision=row["revision"],
                            receipt=row["receipt"],decision="verify",evidence_ref="old-reviewer",reason="No longer assigned."))
        h.restart()
        self.assertEqual(self.snapshot("auxpow")["revision"],row["revision"])

    def test_reader_eligibility_invalidates_exact_review(self):
        h=self.host
        old=self.snapshot()
        with store.database(h.path,write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES('operations')")
            with self.assertRaises(PermissionError):
                studies.get(db,h.now,self.card["id"],"operations")
            with self.assertRaises(PermissionError):
                studies.act(db,h.now,"operations",dict(action="review",id=old["id"],revision=old["revision"],
                            receipt=old["receipt"],decision="verify",evidence_ref="reader-check",reason="No authority."))
