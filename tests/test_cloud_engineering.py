"""Read the exact retained owner engineering evidence after central execution retired."""
import json
from unittest.mock import patch
from studio import cloud_engineering, org_store as store
from tests.historical_engineering_fixture import PriorEngineering, REPO, HEAD, PATCH, BASE


class HistoricalEngineering(PriorEngineering):
    def test_no_inference_of_hosted_ownership_from_mutable_registry(self):
        self.job(marker=False)
        self.assertEqual(cloud_engineering.read(self.service)["jobs"],[])
        with self.assertRaises(store.Conflict):
            cloud_engineering.read(self.service,{"job":"1"})

    def test_lazy_patch_review_and_exact_receipt(self):
        self.job()
        listing=cloud_engineering.read(self.service)
        self.assertFalse(listing["state"] if "state" in listing else listing["ready"])
        first,=listing["jobs"]
        self.assertNotIn("patch",first)
        self.assertFalse(first["current"])
        self.assertFalse(first["reviewable"])
        detail,=cloud_engineering.read(self.service,{"job":"1"})["jobs"]
        self.assertEqual(detail["patch"],PATCH)
        self.assertEqual(detail["receipt"]["head"],HEAD)
        self.update("UPDATE org_coding SET patch='modified' WHERE id=1")
        detail,=cloud_engineering.read(self.service,{"job":"1"})["jobs"]
        self.assertEqual(detail["patch"],"")
        self.assertIsNone(detail["receipt"])

    def test_archived_draft_screening_preserved_without_hosted_generator(self):
        self.job()
        safe = [{"channel":"review", "text":"Tested report, local copy only."}]
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_coding SET drafts=%s WHERE id=1", (json.dumps(safe),))
        detail, = cloud_engineering.read(self.service, {"job":"1"})["jobs"]
        self.assertEqual(detail["drafts"], safe)
        self.assertFalse(detail["reviewable"])
        for text in ("private api_key = dummy-value-1234567890", "Bearer fake-test-token-1234567890",
                     "x" * 12001):
            with self.subTest(text=text[:20]), store.database(self.path, write=True) as db:
                db.execute("UPDATE org_coding SET drafts=%s WHERE id=1", (json.dumps([dict(channel="review",text=text)]),))
            detail, = cloud_engineering.read(self.service, {"job":"1"})["jobs"]
            self.assertNotIn("drafts", detail)
            self.assertEqual(detail["receipt"]["head"], HEAD)

    def test_replaced_and_removed_pins_keep_only_hosted_status_until_restored(self):
        self.job()
        with patch.dict("os.environ",CLOUD_REPOSITORIES=REPO+"@"+"d"*40):
            detail,=cloud_engineering.read(self.service,{"job":"1"})["jobs"]
            self.assertTrue(detail["historical"])
            self.assertFalse(detail["current"])
            self.assertNotIn(PATCH,repr(detail))
        restored,=cloud_engineering.read(self.service,{"job":"1"})["jobs"]
        self.assertEqual(restored["patch"],PATCH)
        self.assertFalse(restored["reviewable"])

    def test_automatic_archive_has_no_dismiss_action_and_keeps_recorded_closure(self):
        self.job(state="failed")
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_improve_jobs(job_id, case_id, grant_revision, issue, created_at)
                          VALUES(1,1,1,'prior improvement',%s)""", (self.now,))
            db.execute("UPDATE org_coding SET head='' WHERE id=1")
        with patch("studio.cloud_snapshot.REPO", REPO):
            active,=cloud_engineering.read(self.service)["jobs"]
            self.assertFalse(active["dismissible"])
            self.assertFalse(active["closed"])
            with store.database(self.path,write=True) as db:
                db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,
                              lead_id,status,request_id,details)
                              VALUES(1,1,'close_improvement','','{}',%s,'engineering','unanswered','closed','{}')""",
                           (self.now,))
            archive,=cloud_engineering.read(self.service)["jobs"]
            self.assertTrue(archive["closed"])
            self.assertFalse(archive["dismissible"])
            self.assertFalse(archive["current"])
            self.assertEqual(archive["detail"],"Closed without approving a change.")

    def test_cursor_remains_stable_after_new_jobs(self):
        for key in range(1,14): self.job(key)
        page=cloud_engineering.read(self.service)
        self.assertEqual([row["id"] for row in page["jobs"]],list(range(13,1,-1)))
        self.job(14)
        remaining=cloud_engineering.read(self.service,{"before":str(page["before"])})
        self.assertEqual([row["id"] for row in remaining["jobs"]],[1])
