"""Real independent stores with offline offers and deterministic measured results."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio.agent import Agent
from studio.agent_mission import Mission, Offer
from studio.agent_store import digest


def board(agent, key="cohort", **kw):
    task = Mission(agent, key)
    terms = dict(goals=["learn", "use", "check"], requires={"use": ["learn"]},
                 participants={"one": ["learn", "use"], "two": ["learn", "check"], "other": ["check"]},
                 reviewers={"peer": ["learn", "use", "check"], "one": ["learn"]}, limit=8)
    task.start("Evaluate the revised instructions.", **{**terms, **kw})
    return task


def select(task, *offers):
    return task.select(offers, version=task.inspect()["version"])


def finish(task, job, *, verdict="verified", cost=2, reviewer="peer", evidence=None):
    return task.finish(job["operation"], reviewer=reviewer, outcome=verdict, note="Observed independently",
                       calls=cost*2, peak=cost, elapsed_ms=100, evidence=evidence or digest(job))


FIRST = Offer("one", "learn", "first", 2, "Use today's cases")
SECOND = Offer("two", "learn", "second", 3, "Evaluate alternatives")
USE = Offer("one", "use", "trial", 4, "Try the winner")
CHECK = Offer("two", "check", "check", 1, "Independent check")


class Coordination(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.root / "aster", "Aster")
        self.m = board(self.a)

    def test_declines_quota_and_no_claim_for_missing_input(self):
        no = Offer("one", "learn", "fast", 0, "A reviewer is needed", decline=True)
        costly = Offer("one", "learn", "costly", 12, "Needs another grant")
        for _ in range(2):
            self.assertIsNone(select(self.m, no, costly, USE))
        self.assertEqual(len(self.m.inspect()["considered"]), 2)
        self.assertEqual(self.m.inspect()["available"], 8)
        with self.assertRaises(ValueError):
            select(self.m, Offer("other", "learn", "free", 0, "I have an idea"))
        with self.assertRaises(ValueError):
            board(self.a, limit=9)

    def test_fallback_can_run_when_the_preferred_work_is_ineligible(self):
        trial = Offer("two", "check", "alternate", 1, "No other method.", fallback=True)
        blocked = Offer("one", "learn", "costly", 9, "Over budget.")
        chosen = select(self.m, blocked, USE, trial)
        self.assertTrue(chosen["fallback"])
        self.assertEqual(chosen["method"], trial.method)
        self.assertEqual(self.m.inspect()["available"], 7)
        with self.assertRaises(ValueError):
            Offer("two", "check", "other", 1, "Maybe.", fallback="no")

    def test_duplicate_worker_handoff_and_uncertain_restart(self):
        saved = self.m.inspect()
        job = select(self.m, FIRST)
        with self.assertRaises(ValueError):
            self.m.select([FIRST], version=saved["version"])
        self.assertEqual(self.m.inspect()["available"], 6)
        def begin(_):
            return board(Agent(self.a.path)).begin(job["operation"])
        with ThreadPoolExecutor(3) as pool:
            self.assertEqual(sorted(pool.map(begin, range(3))), [False, False, True])
        self.m = board(Agent(self.a.path))
        self.assertEqual(self.m.inspect()["active"]["state"], "running")
        with self.assertRaises(ValueError):
            select(self.m, CHECK)
        for reviewer in ("one", "other"):
            with self.assertRaises(ValueError):
                finish(self.m, job, reviewer=reviewer)
        self.assertEqual(finish(self.m, job), finish(self.m, job))
        with self.assertRaises(ValueError):
            finish(self.m, job, cost=1)
        self.assertEqual(self.m.inspect()["available"], 6)

    def test_learn_from_failure_then_choose_the_measured_method_on_next_cohort(self):
        rejected = select(self.m, FIRST, SECOND)
        self.assertEqual(rejected["member"], "one")
        self.m.begin(rejected["operation"])
        finish(self.m, rejected, verdict="rejected", cost=1)
        winner = select(self.m, FIRST, SECOND, USE)
        self.assertEqual(winner["member"], "two")
        self.m.begin(winner["operation"])
        finish(self.m, winner)
        downstream = select(self.m, USE)
        self.assertEqual(downstream["inputs"], {"learn": winner["operation"]})
        again = board(Agent(self.a.path), "fresh")
        self.assertEqual(select(again, FIRST, SECOND)["member"], "two")
        self.m.withdraw(winner["operation"], "Observation retired")
        self.assertEqual(board(self.a).inspect()["available"], 5)
        self.assertEqual([j["state"] for j in self.m.inspect()["jobs"]],
                         ["rejected", "withdrawn", "withdrawn"])
        self.assertFalse(self.m.begin(downstream["operation"]))

    def test_withdrawal_while_running_does_not_restore_calls_or_erase_other_work(self):
        first = select(self.m, FIRST)
        self.m.begin(first["operation"])
        finish(self.m, first)
        extra = select(self.m, CHECK)
        self.m.begin(extra["operation"])
        finish(self.m, extra, cost=1)
        dependent = select(self.m, USE)
        self.m.begin(dependent["operation"])
        self.m.withdraw(first["operation"], "Correction")
        self.assertEqual(self.m.inspect()["available"], 1)
        self.assertEqual(finish(self.m, dependent)["state"], "withdrawn")
        self.assertEqual(self.m.inspect()["available"], 3)
        self.assertEqual(self.m.inspect()["missing"], ["learn", "use"])

    def test_overrun_and_reused_evidence_do_not_count_as_success(self):
        first = select(self.m, FIRST)
        self.m.begin(first["operation"])
        self.assertEqual(finish(self.m, first, cost=3)["state"], "inconclusive")
        new = select(self.m, SECOND)
        self.m.begin(new["operation"])
        with self.assertRaises(ValueError):
            finish(self.m, new, evidence=digest(first))
        self.assertEqual(self.m.inspect()["available"], 2)

    def test_paused_cancel_and_no_authority_export(self):
        first = select(self.m, FIRST)
        self.a.pause()
        with self.assertRaises(ValueError):
            self.m.begin(first["operation"])
        self.m.withdraw(first["operation"], "Stop")
        self.a.resume()
        self.assertFalse(self.m.begin(first["operation"]))
        self.a.export(self.root / "archive")
        archive = (self.root / "archive").read_text()
        self.assertNotIn(first["operation"], archive)
        self.assertNotIn("revised instructions", archive)

    def test_cyclic_unreviewable_or_unreachable_missions_are_refused(self):
        for kw in (dict(requires={"check": ["use"], "use": ["check"]}),
                   dict(requires={"check": ["unknown"]}), dict(reviewers={"one": ["learn"]})):
            with self.assertRaises(ValueError):
                board(self.a, "new", **kw)
