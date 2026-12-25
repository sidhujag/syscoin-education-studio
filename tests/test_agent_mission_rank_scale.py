"""Current local coordinator offers reuse independently checked cohort scores."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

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
        if self.postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "coordinator", os.urandom(32))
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
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresRank(RankChecks,TestCase):
    postgres=True
