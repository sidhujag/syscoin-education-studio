"""Coding failures on disposable repositories with simulated inference, CI and PRs."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_coding as jobs, org_store as store
from tests import test_org_coding as coding


class CodingFailureNotices(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline fixture")))
        self.f = coding.Assignments()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def fail_job(self):
        self.f.broken = True
        self.f.send(**self.f.request)
        self.f.tick()
        self.f.broken = False
        with store.database(self.f.path) as db:
            job = jobs._latest(db,1)
            self.assertEqual(job["status"],"failed")
            return dict(db.execute("SELECT * FROM org_events WHERE id=?",(job["failure_event_id"],)).fetchone())

    def retry(self, *, submit=False):
        self.f.send(**dict(self.f.request,submit_pr=submit),case_id=1,revision=1,previous_job_id=1)
        self.f.tick()

    def test_same_case_ready_resolves_only_the_linked_failure_and_keeps_review_pending(self):
        event = self.fail_job()
        with store.database(self.f.path,write=True) as db:
            # A duplicate title, even with the same date and body, is not the linked event.
            duplicate = store.event(db,event["created_at"],event["member_id"],"case",event["title"],
                                    event["body"],peer=event["peer_id"],attention=True)
            approval = store.event(db,self.f.clock,"engineering","case","Case #1 · approve",
                                   "May we publish?",peer="coordinator",attention=True)
        self.retry()
        self.f.restart()
        self.assertEqual(self.f.card()["coding"]["status"],"ready")
        self.assertEqual(self.f.card()["engineering"]["patch_review"],"pending")
        with store.database(self.f.path,write=True) as db:
            saved = db.execute("SELECT * FROM org_events WHERE id=?",(event["id"],)).fetchone()
            self.assertEqual(dict(saved),dict(event,resolved_at=self.f.clock))
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM org_events WHERE attention AND resolved_at IS NULL")},
                             {duplicate,approval})
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+20),0)
            self.assertIsNone(db.execute("SELECT 1 FROM org_code_reviews").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM org_events WHERE kind='decision'").fetchone())

    def test_legacy_recovery_after_verified_pr_is_precise_repeatable_and_transactional(self):
        event = self.fail_job()
        def confirmed(work, **options):
            proof = self.f.fake_pr(work, **options)
            return dict(proof,number=4,url=f"https://github.com/{coding.REPO}/pull/4")
        self.f.submit.side_effect = confirmed
        with patch.object(jobs,"reconcile_failures",return_value=0):
            self.retry(submit=True)
        self.assertEqual(self.f.card()["coding"]["status"],"opened")
        with store.database(self.f.path,write=True) as db:
            db.execute("ALTER TABLE org_coding DROP COLUMN failure_event_id")
            db.execute("UPDATE org_events SET id=2185 WHERE id=?",(event["id"],))
            jobs.upgrade(db)
            for change in (dict(title="Case #11 · failed"),dict(title="Case #1 · uncertain"),
                           dict(member_id="marketing"),dict(peer_id="coordinator"),dict(body="Please approve"),
                           dict(created_at=event["created_at"]+1),dict(kind="blocked")):
                item = dict(event,**change)
                store.event(db,item["created_at"],item["member_id"],item["kind"],item["title"],
                            item["body"],peer=item["peer_id"],attention=True)
            before = db.execute("SELECT * FROM org_events WHERE id!=2185 ORDER BY id").fetchall()
            db.execute("SAVEPOINT legacy")
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+20),1)
            db.execute("ROLLBACK TO legacy")
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+21),1)
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+22),0)
            self.assertEqual(db.execute("SELECT resolved_at FROM org_events WHERE id=2185").fetchone()[0],
                             self.f.clock+21)
            self.assertEqual(before,db.execute("SELECT * FROM org_events WHERE id!=2185 ORDER BY id").fetchall())
            self.assertIsNone(db.execute("SELECT 1 FROM org_code_reviews").fetchone())

    def test_different_case_and_unconfirmed_pr_are_insufficient(self):
        event = self.fail_job()
        self.f.send(**dict(self.f.request,description="Independent request"))
        self.f.tick()
        self.f.submit.side_effect = TimeoutError
        self.retry(submit=True)
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(jobs._latest(db,2)["status"],"ready")
            self.assertEqual(jobs._latest(db,1)["status"],"uncertain")
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+1),0)
            self.assertIsNone(db.execute("SELECT resolved_at FROM org_events WHERE id=?",(event["id"],)).fetchone()[0])

    def test_ambiguous_legacy_receipts_and_mismatched_pr_evidence_are_left_for_review(self):
        event = self.fail_job()
        with patch.object(jobs,"reconcile_failures",return_value=0):
            self.retry(submit=True)
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_coding SET failure_event_id=NULL")
            db.execute("SAVEPOINT changed")
            for change in ("pr_url=replace(pr_url,'/17','/18')", "receipt_id=NULL", "status='failed'",
                           "head=base", "status='cancelled'"):
                db.execute("UPDATE org_coding SET "+change+" WHERE id=2")
                self.assertEqual(jobs.reconcile_failures(db,self.f.clock+1),0,change)
                db.execute("ROLLBACK TO changed")
            store.event(db,event["created_at"],event["member_id"],"case",event["title"],
                        event["body"],peer=event["peer_id"],attention=True)
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+1),0)
            db.execute("UPDATE org_events SET resolved_at=? WHERE id=?",(self.f.clock+2,event["id"]))
            self.assertEqual(jobs.reconcile_failures(db,self.f.clock+3),0)
