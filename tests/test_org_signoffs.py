"""Exact current project signoffs and reconfirmation in disposable workspaces."""
from unittest import TestCase

from studio import org_signoffs
from tests import historical_work_receipts
from tests import test_org_projects as projects


class Signoffs(TestCase):
    def setUp(self):
        self.case=case=projects.OrganizationProjects()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.db=case.db
        self.author,self.manager="auxpow","protocol"
        org_signoffs.install(self.db)

    def submit(self):
        self.key=self.case.decide(self.manager,title="Spanish onboarding",lead=self.author,status="active")
        self.creation=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]
        self.work=self.case.work(self.author,ok=True)
        self.case.decide(self.author,self.key,body="Review the exact guide.",work=self.work)
        self.submission=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]

    def seed_unpinned_pair(self):
        self.milestones={}
        for actor,kind in ((self.author,"accepted"),(self.manager,"review")):
            key=historical_work_receipts.record_milestone(self.db,self.case.now,actor,kind,self.work,"Synthetic invalid pin",
                                   "This claimed signoff lacks its original submission pin.",self.work)
            self.db.execute("""INSERT INTO org_project_signoffs(milestone,method,recorded_at,through_update,
                issue,project,submission,decision,work,root,version,author,reviewer)
                VALUES(%s,'turn',%s,%s,'',%s,%s,%s,%s,%s,1,%s,%s)""",
                (key,self.case.now,self.decision,self.key,self.submission,self.decision,
                 self.work,self.work,self.author,self.manager))
            self.milestones[actor]=key

    def sign(self):
        self.submit()
        self.case.decide(self.manager,self.key,status="done",body="Reviewed.")
        self.decision=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]
        historical_work_receipts.seed_project_signoff(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.milestones=dict(self.db.execute("SELECT member_id,id FROM org_milestones ORDER BY id"))
        self.assert_supported()

    def assert_supported(self):
        report=org_signoffs.report(self.db)
        self.assertEqual(report["counts"],{"supported":2,"held":0})
        self.assertEqual({r["member_id"] for r in report["milestones"]},{self.author,self.manager})
        self.assertTrue(all(r["usable"] for r in report["milestones"]))
        return report

    def assert_held(self):
        report=org_signoffs.report(self.db)
        self.assertEqual(report["counts"],{"supported":0,"held":2})
        self.assertEqual({r["member_id"] for r in report["milestones"]},{self.author,self.manager})
        self.assertTrue(all(not r["usable"] for r in report["milestones"]))
        return report

    def cold(self):
        self.case.checkpoint(cold=True)
        self.db=self.case.db

    def test_signed_off_exact_work_survives_unrelated_private_drafts(self):
        self.sign()
        before=self.assert_supported()
        unrelated=self.case.work(self.author,previous=self.work,ok=True)
        self.assertNotEqual(unrelated,self.work)
        self.cold()
        self.assertEqual(self.assert_supported(),before)
        for actor,key in self.milestones.items():
            receipt=org_signoffs.receipt(self.db,key)
            self.assertEqual((receipt["author"],receipt["reviewer"],receipt["work"],receipt["version"]),
                             (self.author,self.manager,self.work,1))
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_project_signoffs").fetchone()[0],2)

    def test_both_credits_revalidate_approval_work_and_revision(self):
        self.sign()
        changes=(
            ("UPDATE org_project_updates SET status='active' WHERE id=%s",(self.decision,)),
            ("UPDATE org_project_updates SET member_id='coordinator' WHERE id=%s",(self.decision,)),
            ("UPDATE org_project_updates SET member_id='coordinator' WHERE id=%s",(self.submission,)),
            ("UPDATE org_work SET ok=0 WHERE id=%s",(self.work,)),
            ("UPDATE org_work SET version=2 WHERE id=%s",(self.work,)),
            ("UPDATE org_attachment_pins SET version=2 WHERE ref=%s",(self.submission,)),
            ("UPDATE org_project_signoffs SET decision=%s",(self.submission,)),
            ("UPDATE org_project_signoffs SET submission=%s",(self.creation,)))
        for sql,params in changes:
            with self.subTest(change=sql),self.db.transaction(force_rollback=True):
                self.db.execute(sql,params)
                self.assert_held()
            self.assert_supported()

    def test_signoff_cannot_outlive_a_submission_pin(self):
        self.sign()
        before=tuple(self.db.execute("SELECT * FROM org_project_signoffs ORDER BY milestone"))
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        self.cold()
        self.assert_held()
        historical_work_receipts.seed_project_signoff(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.assertEqual(tuple(self.db.execute("SELECT * FROM org_project_signoffs ORDER BY milestone")),before)

    def test_missing_submission_pin_never_adopts_prose_or_an_unrelated_work(self):
        self.submit()
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        # Explicit old archive with a decision but no exact submission pin.
        self.case.now+=1
        self.decision=self.db.execute("""INSERT INTO org_project_updates(project_id,member_id,manager_id,lead_id,
            kind,title,body,status,created_at) VALUES(%s,%s,%s,%s,'update','Spanish onboarding',
            'Reviewed exact work #1.','done',%s) RETURNING id""",
            (self.key,self.manager,self.manager,self.author,self.case.now)).fetchone()[0]
        self.assertEqual(org_signoffs.report(self.db)["counts"],{"supported":0,"held":0})
        self.assertFalse(self.db.execute("SELECT 1 FROM org_milestones").fetchone())
        # An explicitly fabricated signoff also cannot infer a missing pin.
        historical_work_receipts.seed_project_signoff(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.assertFalse(self.db.execute("SELECT 1 FROM org_milestones").fetchone())
        self.seed_unpinned_pair()
        self.assert_held()

    def test_fresh_submission_and_independent_review_reconfirm_both_roles(self):
        self.sign()
        originals={key:org_signoffs.receipt(self.db,key) for key in self.milestones.values()}
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        self.assert_held()
        self.case.decide(self.manager,self.key,status="active",body="Request a new submission.")
        current=self.case.work(self.author,previous=self.work,ok=True)
        self.case.decide(self.author,self.key,work=current,body="Corrected evidence.")
        self.case.decide(self.manager,self.key,status="done",body="Independently reviewed the new revision.")
        historical_work_receipts.seed_project_signoff(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.cold()
        report=org_signoffs.report(self.db)
        self.assertEqual(report["counts"],{"supported":2,"held":2})
        supported=[r["receipt"] for r in report["milestones"] if r["usable"]]
        self.assertEqual({r["work"] for r in supported},{current})
        self.assertEqual({r["replaces"] for r in supported},set(originals))
        self.assertEqual({key:org_signoffs.receipt(self.db,key) for key in originals},originals)

    def assert_historical_discussion(self,stage,actor,work):
        from types import SimpleNamespace
        from studio import cloud_briefing,org_store
        def snapshot(db):
            return tuple(tuple(tuple(row) for row in db.execute(sql)) for sql in (
                "SELECT * FROM org_projects ORDER BY id",
                "SELECT * FROM org_project_updates ORDER BY id",
                "SELECT * FROM org_milestones ORDER BY id",
                "SELECT * FROM org_project_signoffs ORDER BY milestone",
                "SELECT * FROM org_attachment_pins ORDER BY kind,ref,work_id"))
        before=snapshot(self.db)
        self.case.checkpoint(write=False)
        detail=cloud_briefing.details(SimpleNamespace(db_path=self.case.path),f"project:{self.key}",now=self.case.now)
        request=detail["reconfirmation"]
        self.assertEqual((request["stage"],request["actor"]),(stage,actor))
        self.assertEqual(detail["work"]["id"],work)
        self.assertIn(f"Work #{work} (v{detail['work']['version']})",request["draft"])
        self.assertIn(f"Project #{self.key}",request["draft"])
        self.assertIn("current signed task",request["notice"])
        self.assertIn("current signed task",request["draft"])
        self.assertNotIn("project update",request["draft"])
        self.assertNotIn("Mark the project done",request["draft"])
        with org_store.database(self.case.path) as db:
            self.assertEqual(snapshot(db),before)

    def test_historical_owner_unconfirmed_detail_discusses_current_work_without_writing(self):
        self.sign()
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        self.assert_held()
        self.assert_historical_discussion("submit",self.author,self.work)

    def test_historical_owner_later_submission_discusses_review_without_writing(self):
        self.sign()
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        self.case.decide(self.manager,self.key,status="active",body="Request a historical revision.")
        current=self.case.work(self.author,previous=self.work,ok=True)
        self.case.decide(self.author,self.key,work=current,body="Corrected evidence.")
        self.assert_held()
        self.assert_historical_discussion("review",self.manager,current)
