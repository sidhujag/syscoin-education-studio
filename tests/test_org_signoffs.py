"""Historical explicit work signoff receipts and current read validation."""
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import org_growth, org_knowledge, org_projects, org_reviews, org_signoffs, org_store as store
from studio import org_review_links
from tests import test_org_projects as projects, test_org_reviews as reviews, test_org_review_memory as memories


class Signoffs(TestCase):
    def setUp(self):
        self.case=case=projects.OrganizationProjects()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.db=case.db
        self.author,self.manager="auxpow","protocol"
        org_reviews.install(self.db)

    def submit(self):
        self.key=self.case.decide(self.manager,title="Spanish onboarding",lead=self.author,status="active")
        self.work=self.case.work(self.author,ok=True)
        self.case.decide(self.author,self.key,body="Review the exact guide.",work=self.work)

    def sign(self):
        self.submit()
        self.case.decide(self.manager,self.key,status="done",body="Reviewed.")
        org_signoffs.capture(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.assertEqual(org_signoffs.report(self.db)["counts"]["supported"],2)

    def promote(self,actor):
        member=self.case.person(actor)
        proof=org_reviews._proof(self.db,actor)
        self.assertIsNotNone(proof)
        self.assertTrue(org_reviews._advance(self.db,member,member["parent_id"],self.case.now,
                                            proof,"Historical independent review."))
        return proof

    def test_signed_off_exact_work_survives_unrelated_private_drafts(self):
        self.sign()
        proofs={a: self.promote(a) for a in (self.author,self.manager)}
        unrelated=self.case.work(self.author,previous=self.work,ok=True)
        self.assertNotEqual(unrelated,self.work)
        for actor,proof in proofs.items():
            receipt=org_signoffs.receipt(self.db,proof)
            self.assertEqual((receipt["author"],receipt["reviewer"],receipt["work"],receipt["version"]),
                             (self.author,self.manager,self.work,1))
            self.assertGreater(org_reviews.level(self.db,actor),0)
        self.assertFalse(org_reviews._proof(self.db,self.author))

    def test_both_credits_revalidate_approval_work_and_revision(self):
        self.sign()
        for actor in (self.author,self.manager):
            self.promote(actor)
        for change in ("UPDATE org_project_updates SET status='active' WHERE id=3",
                       "UPDATE org_project_updates SET member_id='coordinator' WHERE id=3",
                       "UPDATE org_project_updates SET member_id='coordinator' WHERE id=2",
                       "UPDATE org_work SET ok=0 WHERE id=1",
                       "UPDATE org_work SET version=2 WHERE id=1",
                       "UPDATE org_attachment_pins SET version=2 WHERE ref=2",
                       "UPDATE org_project_signoffs SET decision=2",
                       "UPDATE org_project_signoffs SET submission=1"):
            with self.subTest(change=change):
                self.db.execute("SAVEPOINT change")
                self.db.execute(change)
                for actor in (self.author,self.manager):
                    person=store.member(self.db,actor)
                    self.assertEqual(org_reviews.level(self.db,actor),0)
                    self.assertTrue(org_reviews._evidence(self.db,actor)["reassessment"])
                    self.assertFalse(org_growth.history(self.db,person)["milestones"])
                    self.assertFalse(org_brain.prepare(self.db,person,{},self.case.now)[0]["practice"])
                self.db.execute("ROLLBACK TO change")
                self.db.execute("RELEASE change")

    def test_review_packet_cannot_outlive_a_submission_pin(self):
        self.sign()
        self.db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(self.case.now,self.manager))
        packet=reviews.packet(self.db,self.manager,self.case.now)
        item=next(r for r in packet["review_cycle"]["reports"] if r["id"]==self.author)
        self.assertIn("signoff",item["proof"])
        self.db.execute("DELETE FROM org_attachment_pins")
        reviews.submit(self.db,self.manager,self.case.now,packet,[reviews.assess(item,"advance")])
        self.assertEqual(org_reviews.level(self.db,self.author),0)
        self.assertFalse(self.db.execute("SELECT 1 FROM org_assessments").fetchone())

    def test_missing_submission_pin_never_adopts_prose_or_an_unrelated_work(self):
        self.submit()
        self.db.execute("DELETE FROM org_attachment_pins")
        # Legacy snapshot can contain a done update without a valid proof.
        self.db.execute("""INSERT INTO org_project_updates(project_id,member_id,manager_id,lead_id,
            kind,title,body,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (self.key,self.manager,self.manager,self.author,"update","Spanish onboarding",
             "Reviewed exact work #1.","done",self.case.now))
        org_signoffs.capture(self.db,self.case.person(self.manager),self.case.now,self.key)
        self.assertFalse(self.db.execute("SELECT 1 FROM org_milestones").fetchone())
        self.assertFalse(org_reviews._proof(self.db,self.author))
        self.assertFalse(org_reviews._proof(self.db,self.manager))

    def test_withdrawal_of_evidence_used_in_submitted_work_holds_both_awards(self):
        from tests import test_org_project_sources as sources
        c=sources.ProjectSources()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.review(sources.create(body=sources.QUOTE))
        c.project(sources.update("Ready."),actor=sources.LEAD,context=c.context,
                  deliverable=sources.work(sources.QUOTE))
        c.project(sources.update("Reviewed.",status="done"))
        with store.database(c.f.path,write=True) as db:
            org_signoffs.capture(db,store.member(db,c.boss),c.f.now,1)
            self.assertEqual(org_signoffs.report(db)["counts"]["supported"],2)
            for actor in (sources.LEAD,c.boss):
                who=store.member(db,actor)
                proof=org_reviews._proof(db,actor)
                self.assertTrue(org_reviews._advance(db,who,who["parent_id"],c.f.now,proof,"Historical proof."))
        c.t.withdraw(c.source)
        with store.database(c.f.path) as db:
            report=org_signoffs.report(db)
            self.assertEqual(report["counts"]["held"],2)
            self.assertEqual(len(report["reassessment"]),2)
            for actor in (sources.LEAD,c.boss):
                self.assertEqual(org_reviews.level(db,actor),0)
