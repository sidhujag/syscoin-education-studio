"""Evidence contracts remain explicit across independent review, retry and restart."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_compute, org_evidence, org_research, org_store as store
from tests import test_org_research_scope as scope, test_org_trial_counts as trials
from tests.test_org_trial_approval import decide, amend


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

    def test_omission_never_infers_reading_and_edits_keep_explicit_null(self):
        case = trials.Counts()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with case.lab.write() as db:
            for text in ("An ordinary title", *org_compute.MEASUREMENTS):
                for extra in ({}, {"trial_rule":trials.FOUR}):
                    with self.assertRaises(org_evidence.TrialRuleError):
                        decide(db, title=text, **extra)
            decide(db, title=next(iter(org_compute.MEASUREMENTS)), trial_rule=None)
            amend(db, 1, brief="Include publication dates.")
            saved, = org_research.board(db)
            self.assertIsNone(saved["trial_rule"])
            self.assertNotIn("trial_rule_error",saved)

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
                store.init(case.path,q.NOW+31)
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
                store.init(case.path,q.NOW+33)
                with store.database(case.path) as db:
                    self.assertEqual(bool(scope.count(db)),rule is None)
                    self.assertEqual(org_research.board(db),[])
                    receipt = org_research.owner_check(db, job)
                    self.assertEqual(receipt["trial_rule"], trials.FOUR if rule else None)
                    self.assertEqual(receipt.get("benchmark_minimums"), {} if rule else None)
                    self.assertEqual(receipt["reason"], body["reason"])
                    self.assertNotIn("trial_rule", org_research.binding(db, job))

    def test_measure_actual_distinct_executions_and_reopen(self):
        case = trials.Counts()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.exercise(dict(trials.FOUR, benchmark_minimums=trials.COUNTS))

    def test_assignment_cannot_lose_an_allocation_on_an_unrelated_edit(self):
        case = trials.Counts()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with case.lab.write() as db:
            decide(db, trial_rule=dict(trials.FOUR, benchmark_minimums=trials.COUNTS))
            for counts in ({}, {next(iter(trials.COUNTS)): 4}):
                with self.assertRaises(org_evidence.TrialRuleError):
                    amend(db, 1, trial_rule=dict(trials.FOUR, benchmark_minimums=counts))
            amend(db, 1, brief="Different public context.")
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"], trials.COUNTS)
            amend(db, 2, criterion="Use existing evidence only.", trial_rule=None)
            self.assertIsNone(org_research.board(db)[0]["trial_rule"])

    def test_an_amendment_cannot_move_required_runs_to_new_subjects(self):
        case = trials.Counts()
        self.addCleanup(case.doCleanups)
        case.setUp()
        first, second = trials.COUNTS
        with case.lab.write() as db:
            decide(db, trial_rule=dict(trials.FOUR, benchmark_minimums={first:4}))
            amend(db, 1, trial_rule=dict(trials.FOUR, benchmark_minimums={first:1}))
            for count in (1, 2, 3):
                with self.assertRaises(org_evidence.TrialRuleError):
                    amend(db, 2, trial_rule=dict(trials.FOUR, benchmark_minimums={first:count, second:1}))
            amend(db, 2, trial_rule=dict(trials.FOUR, minimum_executions=5,
                                        benchmark_minimums={first:4, second:1}))
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"], {first:4, second:1})

    def test_partial_historical_approval_uses_original_receipts_and_one_owner_decision(self):
        for counts, accepted in ((trials.COUNTS, True), (dict(zip(trials.COUNTS, (1, 3))), False)):
            with self.subTest(counts=counts):
                case = trials.Counts()
                self.addCleanup(case.doCleanups)
                case.setUp()
                case.exercise(dict(trials.FOUR, benchmark_minimums=trials.COUNTS))
                path = case.lab.db
                standing = case.c.f.f.standing
                def audit(db):
                    return tuple(db.execute("""SELECT s.answer,s.spent,q.status,q.reason,q.reviewed,p.credit
                        FROM org_sessions s JOIN org_quality q ON q.job=s.id
                        JOIN org_task_provenance p ON p.job=s.id""").fetchone())
                with store.database(path, write=True) as db:
                    original = audit(db)
                    # Simulate an older workspace that persisted only the total.
                    db.execute("DROP TRIGGER org_freeze_research_trial_v1")
                    db.execute("DROP TRIGGER org_freeze_trial_rule_v5")
                    db.execute("UPDATE org_task_provenance SET trial_rule=?", (store.compact(trials.FOUR),))
                    db.execute("UPDATE org_research_versions SET trial_rule=?", (store.compact(trials.FOUR),))
                with store.database(path) as db:
                    self.assertFalse(standing(db)[0])
                store.init(path, trials.q.NOW+31)
                with store.database(path, write=True) as db:
                    item, = org_research.board(db)
                    self.assertEqual(item["decision"], "verify")
                    body = dict(action="research-scope", version=1, request_id="restore", decision="verify",
                                job=item["job"], member_id=item["author"], scope_id=item["scope_id"],
                                scope_revision=item["scope_revision"], reason="Original approved counts.",
                                trial_rule=dict(trials.FOUR, benchmark_minimums=counts))
                    for update, error in ((dict(job=item["job"]+1), store.Conflict),
                                          (dict(trial_rule=trials.FOUR), org_evidence.TrialRuleError)):
                        with self.assertRaises(error):
                            org_research.owner(db, trials.q.NOW+32, dict(body, **update))
                    self.assertEqual(org_research.owner(db, trials.q.NOW+32, body)["accepted"], accepted)
                    with self.assertRaises(store.Conflict):
                        org_research.owner(db, trials.q.NOW+32, body)
                store.init(path, trials.q.NOW+33)
                with store.database(path) as db:
                    self.assertEqual(bool(standing(db)[0]), accepted)
                    self.assertEqual(audit(db), original)
                    check=org_research.owner_check(db,body["job"])
                    self.assertEqual(check["accepted"],accepted)
                    self.assertEqual(check["reason"],body["reason"])
                    self.assertEqual(check["benchmark_minimums"],counts)
                    self.assertNotIn("reason",org_research.binding(db,body["job"]))
                    self.assertEqual(org_research.board(db), [])

    def test_independent_manager_sets_terms_before_compute(self):
        case = scope.IndependentReview()
        self.addCleanup(case.doCleanups)
        case.setUp()
        worker = case.f
        task = dict(scope.RED, brief="Compare " + " and ".join(trials.COUNTS))
        self.assertTrue(worker.tick(task=task))
        item, = cloud_briefing.read(worker.swarm, worker.now)["research"]
        self.assertEqual(item["decision"], "propose")
        worker.restart()
        case.host()
        vote = dict(scope_id=item["scope_id"], scope_revision=item["scope_revision"], decision="confirm",
                    subjects=scope.NAMES, reason="Independent replication.", **trials.FOUR,
                    benchmark_minimums=trials.COUNTS)
        with store.database(worker.path, write=True) as db:
            context = {"you": {"id": case.boss}, "research_review": next(org_research._reviews(db, case.boss))}
            manager = store.member(db, case.boss)
            postpone = dict(scope_id=0, scope_revision=0, decision="", subjects=[], reason="",
                            trial_check="", minimum_executions=0, benchmark_minimums=dict.fromkeys(trials.COUNTS, 0))
            self.assertIsNone(org_research.review(db, manager, worker.now, context, postpone))
            with self.assertRaises(ValueError):
                org_research.review(db, manager, worker.now, context, dict(postpone, benchmark_minimums=trials.COUNTS))
            for update in ({"benchmark_minimums": {}}, {"minimum_executions": 3},
                           {"benchmark_minimums": dict.fromkeys(trials.COUNTS, True)}):
                with self.assertRaises(org_evidence.TrialRuleError):
                    org_research.review(db, manager, worker.now, context, dict(vote, **update))
            del vote["benchmark_minimums"]
            with self.assertRaises(org_evidence.TrialRuleError):
                org_research.review(db, manager, worker.now, context, vote)
            self.assertFalse(db.execute("SELECT id FROM org_sessions").fetchone())
        vote["benchmark_minimums"] = trials.COUNTS
        self.assertTrue(worker.tick(after=5, task=scope.IDLE, research_review=vote))
        item, = cloud_briefing.read(worker.swarm, worker.now)["research"]
        self.assertEqual((item["scope_revision"], item["reviewer"]), (2, case.boss))
        self.assertEqual(item["benchmark_minimums"], trials.COUNTS)
        self.assertEqual(item["trial_rule"], trials.FOUR)
        self.assertFalse(item["trial_approved"])
