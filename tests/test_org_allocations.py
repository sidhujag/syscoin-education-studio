"""Evidence contracts remain explicit across independent review, retry and restart."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_research, org_store as store
from tests.native_pg_fixture import reopen_workspace

FOUR=dict(minimum_executions=4,trial_check="meet_target")


class Allocation(TestCase):
    def test_validate_dynamic_registry_and_stable_decision(self):
        with patch.dict(org_compute.MEASUREMENTS, {"new": ("height", "m"), "other": ("time", "s")}, clear=True):
            rule = dict(FOUR, benchmark_minimums={"new": 2, "other": 2})
            for text in ("", "new", "other", "This claim supersedes any earlier figures."):
                self.assertEqual(org_research._requirement("Title", text or "Brief", "Test", rule), rule)
            for invalid in ({"new": True}, {"new": 0}, {"other": 5}, {"gone": 2}, {"other": 1.2}, ["new"]):
                with self.assertRaises(org_evidence.TrialRuleError):
                    org_evidence.trial_rule(dict(rule, benchmark_minimums=invalid))
            with self.assertRaises(org_evidence.TrialRuleError):
                org_evidence.trial_rule(dict(rule, trial_check="equal_output"))
            with self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Study", "new", "Results")
            self.assertEqual(org_research._requirement("Study", "new", "Results", None), {})


    def test_current_owner_cannot_verify_missing_prior_research_evidence(self):
        from studio import organization, org_arrival_mail
        from tests.test_peer_placement import Placement
        f=Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path) as db:
            self.assertIn("coordinator",org_arrival_mail.external(db))
            self.assertFalse(org_evidence.historical(db))
            self.assertEqual(org_research.board(db),[])
            before=tuple(db.execute("""SELECT
                (SELECT count(*) FROM org_grant_claims),
                (SELECT count(*) FROM org_turns),
                (SELECT count(*) FROM org_receipts)""").fetchone())
            version=store.settings(db)["version"]
        for index,rule in enumerate((None,dict(FOUR,benchmark_minimums={}))):
            data=dict(action="research_scope",version=version,request_id="missing-proof-"+str(index),
                      decision="verify",job=1,member_id="coordinator",scope_id=1,scope_revision=1,
                      reason="Reviewed the original agreement.",trial_rule=rule)
            with self.subTest(rule=rule), self.assertRaises(store.Conflict):
                organization.act(f.service.swarm,data,now=f.now)
        with store.database(f.path) as db:
            self.assertEqual(org_research.board(db),[])
            self.assertFalse(org_research.owner_check(db,1))
            self.assertFalse(org_research.binding(db,1))
            self.assertEqual(tuple(db.execute("""SELECT
                (SELECT count(*) FROM org_grant_claims),
                (SELECT count(*) FROM org_turns),
                (SELECT count(*) FROM org_receipts)""").fetchone()),before)
            self.assertFalse(org_evidence.historical(db))

        # Cold native reopen cannot turn an absent historical agreement into
        # current evidence or a new charge.
        f.path=f.service.swarm.db_path=reopen_workspace(self,f.path)
        with store.database(f.path) as db:
            current=store.settings(db)["version"]
            self.assertEqual(current,version)
            self.assertFalse(org_evidence.historical(db))
        retry=dict(action="research_scope",version=current,request_id="cold-missing-proof",
                   decision="verify",job=1,member_id="coordinator",scope_id=1,scope_revision=1,
                   reason="Review the exact agreement after restart.",trial_rule=None)
        with self.assertRaises(store.Conflict):
            organization.act(f.service.swarm,retry,now=f.now)
        with store.database(f.path) as db:
            self.assertEqual(org_research.board(db),[])
            self.assertFalse(org_research.owner_check(db,1))
            self.assertFalse(org_research.binding(db,1))
            self.assertEqual(tuple(db.execute("""SELECT
                (SELECT count(*) FROM org_grant_claims),
                (SELECT count(*) FROM org_turns),
                (SELECT count(*) FROM org_receipts)""").fetchone()),before)
