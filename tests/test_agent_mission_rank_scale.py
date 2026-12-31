"""Current local coordinator offers reuse independently checked cohort scores."""
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_mission as missions
from studio.agent import Agent
from studio.agent_store import digest, encode


OBJECTIVE = "Synthetic release review"
NEEDS = [f"need-{i:02d}" for i in range(16)]


def offer(need, method, *, peak=1, **flags):
    return missions.Offer("worker", need, method, peak, "Review the synthetic result.", **flags)


class RankChecks:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        if self.hosted:
            from studio.agent_store import Slot
            path = Slot(operator_directory(self), "coordinator", os.urandom(32))
        else:
            path = self.root / "coordinator"
        self.agent = Agent.create(path, "Synthetic coordinator")

    def mission(self, key, goals, *, objective=OBJECTIVE, requires=None, limit=100):
        task = missions.Mission(self.agent, key)
        task.start(objective, goals=goals, participants={"worker": goals},
                   reviewers={"reviewer": goals}, requires=requires, limit=limit)
        return task

    def finish(self, task, choice, outcome="verified", *, withdraw=False):
        job = task.select([choice], version=task.inspect()["version"])
        self.assertIsNotNone(job)
        self.assertTrue(task.begin(job["operation"]))
        receipt = task.finish(job["operation"], reviewer="reviewer", outcome=outcome,
                              evidence=digest(job), note="Independent synthetic check.",
                              calls=1, peak=1, elapsed_ms=1)
        if withdraw:
            task.withdraw(job["operation"], "Synthetic finding corrected.")
        return receipt

    def test_only_the_first_mission_installs_the_objective_index(self):
        self.agent.pause()
        with self.assertRaisesRegex(ValueError, "Resume the coordinator"):
            self.mission("first", NEEDS)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_missions'").fetchone())
        self.agent.resume()
        self.mission("first", NEEDS)
        with self.agent.store(write=True) as db:
            db.execute("DROP INDEX agent_missions_objective")
        self.mission("first", NEEDS)
        self.mission("second", NEEDS)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_missions_objective'").fetchone())

    def test_objective_lookup_skips_unrelated_missions_after_reopen(self):
        task = self.mission("current", NEEDS)
        with self.agent.store(write=True) as db:
            template = task._load(db)

            def cohort(key, objective):
                jobs = []
                for i, need in enumerate(NEEDS[:8]):
                    choice = offer(need, "method-A" if (key+i)%3 else "method-a")
                    proof = dict(cohort=key, need=need)
                    jobs.append(dict(**choice.record(), inputs={}, state="verified",
                                     operation=digest(proof)[:32], prior_score=0, reviewer="reviewer",
                                     outcome="verified", evidence=digest(proof),
                                     note="Independent synthetic result.", calls=1, measured_peak=1,
                                     elapsed_ms=1, interventions=0, cost_micros=None))
                return dict(template, objective=objective, jobs=jobs)

            matching = [cohort(i, OBJECTIVE) for i in range(8)]
            # Ordinary completed missions with distinct objectives. They
            # remain valid local records, but cannot contribute to this rank.
            db.executemany("INSERT INTO agent_missions VALUES(?,?)",
                           ((f"archive-{i}", encode(matching[i] if i<8 else cohort(i, f"Other lesson objective {i}")))
                            for i in range(520)))

        choices = [offer(need, method) for need in NEEDS for method in ("method-A", "method-a")]

        def measure(agent, *, scan=False):
            with agent.store(write=scan) as db:
                if scan:
                    db.execute("DROP INDEX agent_missions_objective")
                steps = 0
                def tick():
                    nonlocal steps
                    steps += 1
                    return 0
                db.set_progress_handler(tick, 1)
                try:
                    scores = missions.Mission._scores(db, OBJECTIVE)
                finally:
                    db.set_progress_handler(None, 0)
                if scan:
                    db.rollback()  # Keep the original index for the ordinary reopen.
            return scores, [missions.Mission._rank(scores, choice) for choice in choices], steps

        before = measure(self.agent, scan=True)
        expected = Counter((job["member"], job["need"], job["method"])
                           for plan in matching for job in plan["jobs"])
        self.assertEqual(before[0], expected)
        # Reopening preserves the board, ranking and original indexed lookup.
        reopened = Agent(self.agent.path)
        current = missions.Mission(reopened, "current")
        self.assertEqual(current.start(OBJECTIVE, goals=NEEDS, participants={"worker": NEEDS},
                                       reviewers={"reviewer": NEEDS}, limit=100), task.inspect())
        after = measure(reopened)
        self.assertEqual(after[:2], before[:2])
        self.assertGreater(before[2], 1000)
        self.assertLessEqual(after[2], 100)

        # A subsequent ordinary update to a mission is reflected immediately,
        # including after another reopen, without scanning unrelated history.
        with reopened.store(write=True) as db:
            updated = current._load(db)
            updated["jobs"] = cohort(520, OBJECTIVE)["jobs"]
            current._save(db, updated)
        for job in updated["jobs"]:
            expected[job["member"], job["need"], job["method"]] += 1
        latest = measure(Agent(self.agent.path))
        self.assertEqual(latest[0], expected)
        self.assertEqual(latest[1], [missions.Mission._rank(expected, choice) for choice in choices])
        self.assertLessEqual(latest[2], 100)

    def test_current_offer_ranking_reads_each_prior_judgment_once(self):
        # Ordinary retained cohorts through the existing Mission lifecycle.
        # Several outcomes for the same literal method produce unequal
        # scores; withdrawn/inconclusive and ongoing records prove no result.
        for cohort in range(8):
            goals = [NEEDS[(cohort*3+i) % len(NEEDS)] for i in range(8)]
            task = self.mission(f"cohort-{cohort}", goals)
            for i, need in enumerate(goals):
                method = "method-A" if (i+cohort)%3 else "method-a"
                outcome = ("verified", "rejected", "inconclusive", "verified")[(i+cohort)%4]
                self.finish(task, offer(need, method), outcome, withdraw=(i+cohort)%7==0)
        waiting = self.mission("ongoing", NEEDS[:1])
        row = waiting.select([offer(NEEDS[0], "method-A")], version=waiting.inspect()["version"])
        self.assertTrue(waiting.begin(row["operation"]))
        other = self.mission("other-objective", NEEDS, objective="Unrelated synthetic review")
        for need in NEEDS[:5]:
            self.finish(other, offer(need, "method-a"))

        task = self.mission("current", [*NEEDS, "followup", "waiting"],
                            requires={"followup":[NEEDS[0]], "waiting":[NEEDS[2]]}, limit=10)
        first = self.finish(task, offer(NEEDS[0], "method-A"))
        repeated = offer(NEEDS[1], "method-A")
        self.finish(task, repeated, "rejected")
        before = task.inspect()
        with self.agent.store() as db:
            history = [row for data, in db.execute("""SELECT data FROM agent_missions
                WHERE json_extract(data,'$.objective')=?""", (OBJECTIVE,))
                for row in json.loads(data)["jobs"]]
        self.assertEqual(len(history), 67)
        self.assertEqual(before["available"], 8)
        choices = [offer(need, method) for need in NEEDS for method in ("method-A","method-a")]
        followup = offer("followup", "method-A", peak=0)
        waiting_offer = offer("waiting", "method-A")
        costly = offer(NEEDS[3], "costly", peak=99)
        declined = offer(NEEDS[4], "declined", decline=True)
        choices += [followup, waiting_offer, costly, declined]

        def reference(choice):
            score = sum({"verified":1, "rejected":-1}.get(row["state"],0) for row in history
                        if (row["member"], row["need"], row["method"]) ==
                        (choice.member, choice.need, choice.method) and row["state"]!="withdrawn")
            return (-score, choice.peak, choice.fallback, choice.need, choice.member, choice.method)

        # Force an exact-rank tie with different public reasons and a
        # fallback. The original literal rank and JSON tie-break still win.
        eligible = [c for c in choices if c.need != NEEDS[0] and c != repeated and
                    c not in (waiting_offer,costly,declined)]
        strongest = min(eligible,key=lambda c:(reference(c),encode(c.record())))
        tied = missions.Offer(strongest.member,strongest.need,strongest.method,strongest.peak,
                              "Earlier alphabetical reason.")
        fallback = missions.Offer(strongest.member,strongest.need,strongest.method,strongest.peak,
                                  "Earlier alphabetical reason.",fallback=True)
        choices += [fallback,tied]
        expected = min([*eligible,fallback,tied],key=lambda c:(reference(c),encode(c.record())))
        original = missions.Mission._rank
        inspected, ranked = [], []
        current_operations = {row["operation"] for row in before["jobs"]}

        class Job(dict):
            def __getitem__(self, key):
                if key=="member":
                    inspected.append(key)
                return super().__getitem__(key)

        def loads(data):
            value = json.loads(data)
            if isinstance(value,dict) and value.get("objective")==OBJECTIVE and "jobs" in value:
                # The current board independently checks existing jobs per
                # offer. Count only retained prior cohorts here, not that
                # unchanged eligibility work.
                value["jobs"] = [Job(j) if j["operation"] not in current_operations else j
                                 for j in value["jobs"]]
            return value

        def rank(scores, choice):
            result = original(scores, choice)
            self.assertEqual(result, reference(choice))
            ranked.append(choice)
            return result

        # An interrupted write leaves the original allowance and board
        # intact; the normal retry recomputes the same current selection.
        with patch.object(task,"_save",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                task.select(choices,version=before["version"])
        self.assertEqual(task.inspect(),before)
        with patch.object(missions,"json",SimpleNamespace(loads=loads)), \
             patch.object(missions.Mission,"_rank",staticmethod(rank)):
            selected = task.select(choices,version=before["version"])
        self.assertCountEqual(ranked,[*eligible,fallback,tied])
        self.assertLessEqual(len(inspected),len(history))
        self.assertEqual({k:selected[k] for k in expected.record()},expected.record())
        self.assertEqual(selected["prior_score"],-reference(expected)[0])
        self.assertEqual(selected["inputs"],{NEEDS[0]:first["operation"]} if expected.need=="followup" else {})
        after = task.inspect()
        self.assertEqual(after["available"],before["available"]-expected.peak)
        self.assertEqual([row["disposition"] for row in after["considered"]],
                         ["insufficient allowance","declined"])
        self.assertEqual(after["jobs"][:-1],before["jobs"])
        self.assertRaises(ValueError,task.select,choices,version=before["version"])


class SQLiteRank(RankChecks,TestCase):
    hosted=False


class HostedRank(RankChecks,TestCase):
    hosted=True
