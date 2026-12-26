"""Evidence contracts remain explicit across independent review, retry and restart."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_compute, org_evidence, org_research, org_store as store
from tests import test_org_trial_counts as trials
from types import SimpleNamespace
from studio import org_growth
scope=SimpleNamespace(count=lambda db:dict(org_growth._at_work(db,trials.q.AUTHOR)).get("verified",0))
from tests.test_org_trial_approval import decide, amend
from tests import seeded_roster


class Allocation(TestCase):
    def test_validate_dynamic_registry_and_stable_decision(self):
        with patch.dict(org_compute.MEASUREMENTS, {"new": ("height", "m"), "other": ("time", "s")}, clear=True):
            rule = dict(trials.FOUR, benchmark_minimums={"new": 2, "other": 2})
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
        for index,rule in enumerate((None,dict(trials.FOUR,benchmark_minimums={}))):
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

    def test_unknown_original_terms_require_confirmation_even_without_runs(self):
        q = trials.q
        for rule in (None, dict(trials.FOUR, benchmark_minimums={})):
            with self.subTest(rule=rule):
                case = q.Quality()
                self.addCleanup(case.doCleanups)
                case.setUp()
                with store.database(case.path, write=True) as db:
                    job = case.launch(db)
                    case.finish(db, job)
                    self.assertEqual(case.review(db,q.vote(job)), "met")
                    self.assertEqual(scope.count(db),1)
                    db.execute("DROP TRIGGER org_freeze_research_trial_v1")
                    db.execute("UPDATE org_research_versions SET trial_rule='{}'")
                with store.database(case.path) as db:
                    self.assertFalse(scope.count(db))
                seeded_roster.init(case.path,q.NOW+31)
                with store.database(case.path, write=True) as db:
                    item, = org_research.board(db)
                    self.assertEqual(item["decision"], "verify")
                    self.assertFalse(scope.count(db))
                    body = dict(action="research-scope", version=1, request_id="verify", decision="verify",
                                job=job, member_id=item["author"], scope_id=item["scope_id"],
                                scope_revision=item["scope_revision"], reason="Reviewed the original agreement.",
                                trial_rule=rule)
                    result=org_research.owner(db,q.NOW+32,body)
                    self.assertEqual(result["accepted"],rule is None)
                seeded_roster.init(case.path,q.NOW+33)
                with store.database(case.path) as db:
                    self.assertEqual(bool(scope.count(db)),rule is None)
                    self.assertEqual(org_research.board(db),[])
                    receipt = org_research.owner_check(db, job)
                    self.assertEqual(receipt["trial_rule"], trials.FOUR if rule else None)
                    self.assertEqual(receipt.get("benchmark_minimums"), {} if rule else None)
                    self.assertEqual(receipt["reason"], body["reason"])
                    self.assertNotIn("trial_rule", org_research.binding(db, job))
