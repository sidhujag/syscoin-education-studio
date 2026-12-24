"""Old central engineering authority cannot follow an independent placement."""
from studio import org_coding, org_store as store
from tests.historical_engineering_fixture import PriorEngineering, REPO, BASE
from tests.test_peer_compute import prepare, Applicant


class HistoricalAssignment(PriorEngineering):
    def test_new_owner_coding_does_not_admit_even_with_signed_seat_and_old_registry(self):
        self.job()
        with store.database(self.path,write=True) as db:
            prepare(db,self.now,"rpc")
            Applicant(db,self.now,"engineering")
        for action in ("code_issue","review_code","cancel_coding"):
            with self.subTest(action=action),self.assertRaisesRegex(ValueError,"independent agents"):
                self.owner_action(action,repo=REPO,base=BASE,registration=self.repo["registration"],
                                  description="Old hosted assignment",job_id=1,approved=True)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_coding").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT * FROM org_turns").fetchone())

    def test_active_prior_assignment_stays_unavailable_after_signed_placement(self):
        self.job(state="queued",receipt=False,head="")
        with store.database(self.path,write=True) as db:
            prepare(db,self.now,"rpc")
            job=db.execute("SELECT * FROM org_coding WHERE id=1").fetchone()
            self.assertFalse(org_coding.applicable(db,job))
            org_coding.expire(db,self.now)
            self.assertEqual(db.execute("SELECT status FROM org_coding WHERE id=1").fetchone()[0],"stale")
            self.assertFalse(db.execute("SELECT * FROM org_turns").fetchone())
