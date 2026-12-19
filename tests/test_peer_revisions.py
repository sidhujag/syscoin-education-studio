"""Typed decisions keep earlier checks when the lineage spans sandbox batches."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (agent_authoring, agent_decisions, agent_inference, agent_models,
                    agent_outcomes, agent_peer_tools as peers, agent_tools as tools,
                    agent_wasm as wasm, org_expenses)
from studio.agent import Agent
from tests.test_agent_authoring import LOCAL
from tests.test_agent_tools import NOW, copy_tool
from tests.test_cloud_provider import reply


GOAL = "Keep the build label intact."
NAME = "Build label"
ECHO = copy_tool()["source"]
# Only a case in the second history batch starts with Z.
NARROW = ECHO.replace("(memory.copy", """(if
    (i32.eq (i32.load8_u (i32.const 0)) (i32.const 90)) (then unreachable)) (memory.copy""")
SIX = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Zebra"]


def labels(*values):
    return [dict(input=v, output=v) for v in values]


def program(cases, source=ECHO):
    return dict(name=NAME, purpose=GOAL, output_type="string", tests=cases, source=source)


class PeerRevisions(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "personal"
        self.agent = Agent.create(self.path, "Builder")
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")))
        self.http = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=LOCAL, private=True, calls=24)

    def decide(self, cases, source=ECHO, *, action="revise:1"):
        message = dict(action=action, text=program(cases, source), next="keep")
        self.http.getresponse.side_effect = lambda: reply(dict(model=LOCAL.split(":")[1],
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content=json.dumps(message)))],
            usage=dict(prompt_tokens=164, completion_tokens=90)))
        person = Agent(self.path)
        goal = person.goal(GOAL, tool="auto", args="Zulu", exact=True)
        response = person.run(goal=goal, route=LOCAL, decide=True)
        prompt = self.http.request.call_args.kwargs["body"]
        self.assertNotIn("Zebra", str(prompt))
        self.assertNotIn("Zulu", str(prompt))
        self.assertNotIn("memory.copy", str(prompt))
        return goal, response

    def start(self):
        _, original = self.decide(labels(*SIX), action="author")
        self.assertEqual((original["state"], original["tested"]), ("ready", 6), original)
        return original["tool"]

    def current(self):
        with Agent(self.path).store() as db:
            card, = tools.discover(db, self.agent.actor)
            return card

    def check_batches(self, goal, decision, sizes):
        with Agent(self.path).store() as db:
            rows = list(db.execute("""SELECT r.phase,r.result,r.ref,u.objective,p.cost_micros
                FROM agent_tool_runs r JOIN org_cost_usage u ON u.usage_ref=r.ref
                JOIN agent_model_steps s ON s.actor=u.actor AND s.usage_ref=u.usage_ref
                LEFT JOIN org_cost_receipts p ON p.charge_ref=u.charge_ref
                WHERE s.goal=? ORDER BY r.rowid""", (goal,)))
            delivery, = agent_outcomes.deliveries(db, self.agent.actor, goal)
        self.assertEqual(sorted(json.loads(r["result"])["total"] for r in rows), sorted(sizes))
        self.assertTrue(all(0 < size <= wasm.LIMITS["cases"] for size in sizes))
        self.assertEqual([r["phase"] for r in rows], ["regression"]*(len(sizes)-1)+["author"])
        self.assertEqual(rows[-1]["ref"], decision["usage_ref"])
        self.assertTrue(all(r["objective"] == org_expenses.objective_id(GOAL) for r in rows))
        self.assertTrue(all(r["cost_micros"] is None for r in rows))
        self.assertEqual(delivery["charges"], 1+len(sizes))
        self.assertGreaterEqual(delivery["missing_prices"], len(sizes))
        self.assertEqual(set(delivery["usage_refs"]), {decision["receipt"]["usage_ref"], *(r["ref"] for r in rows)})

    def seven(self):
        original = self.start()
        # Two supplied tests with one repeat. Seven distinct inputs, two real batches.
        goal, decision = self.decide(labels("Alpha", "Golf"))
        self.assertEqual((decision["state"], decision["passed"], decision["tested"]), ("ready", 7, 7), decision)
        self.assertEqual((decision["tool"]["id"], decision["tool"]["version"]), (original["id"], 2))
        self.check_batches(goal, decision, [2, 6])
        return decision["tool"]

    def test_failed_seventh_history_case_stays_private_and_recovers(self):
        good = self.seven()
        with patch.object(wasm, "run", wraps=wasm.run) as sandbox:
            goal, failed = self.decide(labels("Hotel", "India"), NARROW)
        self.assertEqual([list(call.args[2]) for call in sandbox.call_args_list],
                         [["Hotel", "India"], ["Alpha", "Golf", "Bravo", "Charlie", "Delta", "Echo"], ["Zebra"]])
        self.assertEqual((failed["state"], failed["failed_version"]), ("help", 3))
        self.assertEqual((failed["passed"], failed["tested"]), (8, 9))
        self.assertIn("6/7 previous cases", failed["text"])
        self.assertEqual(self.current()["digest"], good["digest"])
        self.assertEqual(len(self.agent.inspect()["memories"]), 2)
        self.check_batches(goal, failed, [2, 6, 1])
        with patch.object(wasm, "run", side_effect=AssertionError("Replayed the guest")):
            self.assertEqual(agent_decisions.decide(Agent(self.path), goal), failed)
        self.check_batches(goal, failed, [2, 6, 1])
        self.assertEqual(self.http.request.call_count, 3)
        goal, fixed = self.decide(labels("Hotel", "India"))
        self.assertEqual((fixed["state"], fixed["passed"], fixed["tested"]), ("ready", 9, 9))
        self.assertEqual((fixed["tool"]["id"], fixed["tool"]["version"]), (good["id"], 4))
        self.check_batches(goal, fixed, [2, 6, 1])
        self.assertEqual(Agent(self.path).run(goal=goal, steps=2)["text"], "Zulu")

    def test_failed_new_seventh_case_only_bills_the_submission(self):
        good = self.start()
        goal, failed = self.decide(labels("Alpha", "Zero"), NARROW)
        self.assertEqual((failed["state"], failed["passed"], failed["tested"]), ("help", 1, 2))
        self.assertEqual(self.current()["digest"], good["digest"])
        self.check_batches(goal, failed, [2])
        _, fixed = self.decide(labels("Alpha", "Zero"))
        self.assertEqual((fixed["tool"]["version"], fixed["passed"], fixed["tested"]), (3, 7, 7))

    def test_prior_labels_and_batch_limits_checked_before_dispatch(self):
        current = self.seven()
        with patch.object(wasm, "run", side_effect=AssertionError("Issued a sandbox call")):
            _, changed = self.decide([dict(input="Zebra", output="Z"), dict(input="G", output="G")])
            self.assertIn("cannot silently change", changed["reason"])
            for cases in (labels(*SIX, "Golf"), labels("same", "same"), labels("single")):
                self.assertEqual(self.decide(cases)[1]["state"], "help")
            self.assertEqual(self.current()["digest"], current["digest"])
            self.assertEqual(len(self.agent.inspect()["tools"]), 2)

    def test_all_overlapping_inputs_do_not_inflate_the_decision(self):
        self.seven()
        goal, revision = self.decide(labels("Golf", "Zebra"))
        self.assertEqual((revision["passed"], revision["tested"]), (7, 7))
        self.check_batches(goal, revision, [2, 6, 1])
        self.assertIn("passed 7 local cases", self.agent.inspect()["memories"][-1]["text"])

    def test_full_submissions_do_not_recursively_copy_the_lineage(self):
        self.start()
        for version in (2, 3, 4):
            cases = labels(*(f"V{version}-{n}" for n in range(6)))
            goal, decision = self.decide(cases)
            self.assertEqual((decision["passed"], decision["tested"]), (6*version, 6*version))
            self.check_batches(goal, decision, [6]*version)
            with Agent(self.path).store() as db:
                current = tools.publish(db, self.agent.actor, decision["tool"]["id"], version, now=NOW)
                self.assertEqual(current["manifest"]["tests"], cases)

    def test_fork_and_generic_revisions_preserve_identity_and_history(self):
        actor = self.agent.actor
        shared = dict(name="Outside", purpose="Keep a label", source=ECHO,
                      contract=dict(input="string", output="string"), abi=wasm.ABI, runtime="wasmtime=="+wasm.ENGINE)
        with self.agent.store(write=True) as db:
            peers.evaluate(db, actor, shared, labels("Peer", "Blind"), objective=GOAL, request_id="check", now=NOW)
            fork = peers.fork(db, actor, shared, labels(*SIX), name=NAME, purpose=GOAL,
                              objective=GOAL, request_id="fork", now=NOW)
        stale = self.current()
        _, decision = self.decide(labels("Golf", "Hotel"))
        self.assertEqual((decision["tool"]["id"], decision["tested"]), (fork["id"], 8))
        with self.agent.store(write=True) as db:
            revision = tools.author(db, actor, dict(copy_tool(), name=NAME, tests=labels("India", "Juliet")),
                                    objective=GOAL, request_id="native", now=NOW)
            self.assertTrue(revision["ok"])
            self.assertEqual((revision["regression"]["passed"], len(revision["regression"]["usage_refs"])), (8, 2))
        card = self.current()
        self.assertEqual((card["id"], card["version"]), (fork["id"], 3))
        with self.agent.store(write=True) as db, patch.object(wasm, "run", side_effect=AssertionError("Stale method")):
            body = program(labels("Kilo", "Lima"))
            for selected, proposal in ((stale, body), (dict(card, digest="0"*64), body),
                                       (card, dict(body, name="Another")),
                                       (dict(card, name="Alias"), dict(body, name="Alias"))):
                choices = SimpleNamespace(authoring="string", methods={"use:1": selected})
                with self.assertRaises(ValueError):
                    agent_authoring.build(db, actor, choices, "revise:1", proposal,
                                          objective=GOAL, key="stale", now=NOW)
        goal, final = self.decide(labels("Kilo", "Lima"))
        self.assertEqual((final["tool"]["version"], final["tested"]), (4, 12))
        self.check_batches(goal, final, [2, 6, 4])
