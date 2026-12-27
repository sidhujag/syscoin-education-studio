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

    def test_reservation_is_only_a_hold_until_prior_assignment_expires(self):
        from studio import org_capacity
        self.job(state="queued",receipt=False,head="")
        self.job(2,state="queued",marker=False,receipt=False,head="")
        self.update("UPDATE org_coding SET calls=1 WHERE id=1")
        self.update("UPDATE org_cloud_jobs SET prior_turn=3 WHERE job_id=1")
        with store.database(self.path) as db:
            self.assertEqual(org_capacity.reserved_calls(db,now=self.now),org_coding.MAX_CALLS-1)
            self.assertEqual(org_capacity.reserved_calls(db,now=self.now,before=1),0)
            self.assertEqual(org_capacity.reserved_calls(db,now=self.now,turn=3),0)
        with store.database(self.path,write=True) as db:
            org_coding.expire(db,self.now)
        with store.database(self.path) as db:
            self.assertEqual(org_capacity.reserved_calls(db,now=self.now),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
