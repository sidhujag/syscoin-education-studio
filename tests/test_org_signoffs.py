"""Immutable historical signoffs checked by current native read paths."""
from unittest import TestCase

from studio import org_knowledge, org_reviews, org_signoffs, org_standing, org_store as store
from studio import org_review_links
from tests import historical_award_fixture as awards, historical_session_fixture as archive
from tests import test_org_projects as projects


class Signoffs(TestCase):
    def setUp(self):
        self.case=case=projects.OrganizationProjects()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.db=case.db
        self.author,self.manager="auxpow","protocol"
        org_signoffs.install(self.db)
        awards.reviews(self.db)

    def submit(self):
        self.key=self.case.decide(self.manager,title="Spanish onboarding",lead=self.author,status="active")
        self.creation=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]
        self.work=self.case.work(self.author,ok=True)
        self.case.decide(self.author,self.key,body="Review the exact guide.",work=self.work)
        self.submission=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]

    def archive_pair(self):
        self.milestones={}
        self.awards={}
        for actor,kind,reviewer in ((self.author,"accepted",self.manager),
                                   (self.manager,"review",self.case.person(self.manager)["parent_id"])):
            key=awards.milestone(self.db,actor,self.case.now,kind,self.work,work=self.work)
            self.db.execute("""INSERT INTO org_project_signoffs(milestone,method,recorded_at,through_update,
                issue,project,submission,decision,work,root,version,author,reviewer)
                VALUES(%s,'turn',%s,%s,'',%s,%s,%s,%s,%s,1,%s,%s)""",
                (key,self.case.now,self.decision,self.key,self.submission,self.decision,
                 self.work,self.work,self.author,self.manager))
            self.milestones[actor]=key
            self.awards[actor]=awards.award(self.db,actor,reviewer,self.case.now,key)

    def sign(self):
        self.submit()
        self.case.decide(self.manager,self.key,status="done",body="Reviewed.")
        self.decision=self.db.execute("SELECT last_update FROM org_projects WHERE id=%s",(self.key,)).fetchone()[0]
        self.archive_pair()
        self.assert_supported()

    def assert_supported(self):
        report=org_signoffs.report(self.db)
        self.assertEqual(report["counts"],{"supported":2,"held":0})
        for actor in (self.author,self.manager):
            self.assertEqual(org_reviews.level(self.db,actor),1)
            view=org_standing.view(self.db,actor,self.case.now)
            self.assertEqual((view["advances"],view["reassessment"]),(1,0))
        return report

    def assert_held(self):
        report=org_signoffs.report(self.db)
        self.assertEqual(report["counts"],{"supported":0,"held":2})
        self.assertCountEqual(report["reassessment"],list(self.awards.values()))
        for actor in (self.author,self.manager):
            self.assertEqual(org_reviews.level(self.db,actor),0)
            view=org_standing.view(self.db,actor,self.case.now)
            self.assertEqual((view["advances"],view["reassessment"]),(0,1))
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
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_advances").fetchone()[0],2)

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

    def test_review_packet_cannot_outlive_a_submission_pin(self):
        # The central review packet is retired. Current owner standing and
        # retained signed-off evidence must cease to support both awards.
        self.sign()
        before=tuple(self.db.execute("SELECT * FROM org_advances ORDER BY id"))
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",(self.submission,))
        self.cold()
        self.assert_held()
        self.assertEqual(tuple(self.db.execute("SELECT * FROM org_advances ORDER BY id")),before)
        self.assertFalse(self.db.execute("SELECT 1 FROM org_assessments").fetchone())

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
        self.assertEqual([org_reviews.level(self.db,a) for a in (self.author,self.manager)],[0,0])
        # A previously recorded legacy claim also cannot infer a missing pin.
        self.archive_pair()
        self.assert_held()

    def test_withdrawal_of_evidence_used_in_submitted_work_holds_both_awards(self):
        job,source=archive.seed_completed(self.db,self.case.now,self.author,
                                          "Original source evidence.",title="Exact source")
        self.sign()
        event=self.db.execute("SELECT id FROM org_events WHERE kind='work' AND work_id=%s",(self.work,)).fetchone()[0]
        org_review_links.bind(self.db,event,{job})
        self.assert_supported()
        receipts={key:org_signoffs.receipt(self.db,key) for key in self.milestones.values()}
        self.assertTrue(org_knowledge.withdraw(self.db,source,now=self.case.now+1))
        self.case.now+=2
        self.cold()
        self.assert_held()
        self.assertEqual({key:org_signoffs.receipt(self.db,key) for key in self.milestones.values()},receipts)
