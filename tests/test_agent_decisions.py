"""Personal decisions on SQLite, real Wasm, synthetic Responses and llama transports."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_decisions as decisions, agent_inference as ai, agent_models, agent_relay, client_provider
from studio.agent import Agent
from studio.agent_connector import Studio
from tests import test_cloud_provider as http


LLAMA, OPENAI = "llama:local-test", "openai:test-chat"
OBJECTIVE = "Which package failed?"
CASES = [dict(input="a crate[zip] @1", output="zip"), dict(input="b crate[second]!2", output="second")]
LOG = "Build 1 passed.\nBuild failed on crate[stdio] source.rs"
ENGINE = skipUnless(find_spec("wasmtime"), "Install the local tools extra")


class Decisions(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.root / "builder", "Builder")
        self.llama = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        self.remote = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value
        self.grant()

    def grant(self, **changes):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, **dict(dict(route=LLAMA, private=True), **changes))

    def reply(self, action, body="Ready.", during=None, **fields):
        payload = dict(dict(action=action, text=body, next="keep"), **fields)
        def response():
            if during:
                during()
            return http.reply(dict(model="local-test", choices=[dict(finish_reason="stop",
                message=dict(role="assistant", content=json.dumps(payload)))],
                usage=dict(prompt_tokens=27, completion_tokens=12)))
        self.llama.getresponse.side_effect = response

    def decide(self, goal, **kw):
        return decisions.decide(self.a, goal, route=LLAMA, **kw)

    def test_openai_keeps_selected_scope_and_receipts(self):
        self.enterContext(patch.dict(os.environ, {"DECISION_MODEL": "synthetic-private-key-12345"}))
        self.grant(route=OPENAI, key_env="DECISION_MODEL", payer="separate-pool",
                   budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"])
        self.grant(route="llama:public", payer="separate-pool", private=False)
        self.a.remember("Personal notebook only.")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.remote.getresponse.return_value = http.reply(http.response(
            dict(action="answer", text="stdio", next="keep")))
        result = decisions.decide(self.a, goal, route=OPENAI)
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(result["receipt"]["tokens"], http.USAGE)
        self.assertIsNone(result["receipt"]["cost_micros"])
        packet = json.loads(self.remote.request.call_args.kwargs["body"])
        choices = packet["text"]["format"]["schema"]["properties"]
        self.assertEqual(choices["next"]["enum"], ["keep", OPENAI + "/low"])
        for hidden in ("synthetic-private", "DECISION_MODEL", "separate-pool", "Personal notebook", "llama:public"):
            self.assertNotIn(hidden, str(packet))
        self.assertEqual(Agent(self.a.path).run(goal=goal)["text"], "stdio")
        self.assertEqual(result, self.decide(goal))
        self.remote.request.assert_called_once()

    def test_proposals_declines_and_requests_are_not_finished_answers(self):
        for action in ("clarify", "decline", "propose"):
            self.reply(action, "I need a test log.")
            goal = self.a.goal(OBJECTIVE)
            result = self.decide(goal)
            self.assertEqual((result["action"], result["state"]), (action, "help"))
            self.assertEqual(self.a.run()["state"], "idle")
            self.a.provide(goal, LOG)
            self.assertIn("stdio", self.a.run(goal=goal)["text"])

    def test_cpu_and_unapproved_data_do_not_trigger_a_paid_fallback(self):
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(decisions.decide(self.a, goal)["state"], "held")
        self.grant(private=False)
        self.assertEqual(self.decide(goal)["state"], "held")
        self.assertIn("stdio", self.a.run(goal=goal)["text"])
        self.llama.request.assert_not_called()

    def test_preference_is_objective_scoped_and_reversible(self):
        self.reply("answer", "stdio", next="bm25:passages/medium")
        self.decide(self.a.goal(OBJECTIVE, text=LOG))
        b = Agent(self.a.path)
        def chosen(q):
            return b.run(goal=b.goal(q, text=LOG))["receipt"]
        saved = chosen(OBJECTIVE)
        self.assertEqual((saved["route"], saved["effort"]), ("bm25:passages", "medium"))
        self.assertEqual(chosen("Other question")["route"], "local:extractive")
        self.assertTrue(b.undo_preference(objective=OBJECTIVE))
        self.assertEqual(chosen(OBJECTIVE)["route"], "local:extractive")
        self.llama.request.assert_called_once()

    def test_unsupported_next_route_never_switches_or_resends(self):
        self.grant(route="llama:other", payer="someone-else")
        self.reply("answer", "stdio", next="llama:other/low")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        for _ in range(2):
            result = self.decide(goal)
            self.assertEqual((result["state"], result["text"]), ("completed", "stdio"))
            self.assertTrue(result["preference_held"])
            self.assertNotIn("next", result)
            self.a = Agent(self.a.path)
        self.llama.request.assert_called_once()
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 1)
        fresh = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.a.run(goal=fresh)["receipt"]["route"], "local:extractive")

    @ENGINE
    def test_build_check_consume_and_reuse_after_restart(self):
        self.reply("practice", next="bm25:passages/low", line=2)
        goal = self.a.goal(OBJECTIVE, text=LOG, examples=CASES)
        first = self.decide(goal)
        self.assertEqual(first["method"], "author", first)
        self.assertEqual(first["state"], "ready")
        self.assertNotIn("crate[zip]", str(self.llama.request.call_args))
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 2)
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal), first)
        self.a.export(self.root / "archive")
        clone = Agent.restore(self.root / "copy", self.root / "archive")
        self.assertEqual(decisions.decide(clone, goal), first)
        for person in (clone, self.a):
            final = person.run(goal=goal, steps=2)
            self.assertEqual(final["text"], "stdio", final)
            self.assertEqual(final["receipt"]["route"], "bm25:passages")
        self.reply("use:1")
        another = self.a.goal(OBJECTIVE, text="Read the supplied log.", args="test crate[encoding]!")
        selected = self.decide(another)
        self.assertEqual(selected["tool"], first["tool"])
        self.assertEqual(self.a.run(goal=another, steps=2)["text"], "encoding")
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_pin_changed_before_tool(self):
        tool = self.a.synthesize("crate", CASES, objective=OBJECTIVE)
        self.reply("use:1")
        goal = self.a.goal(OBJECTIVE, text=LOG.splitlines()[1])
        self.assertEqual(self.decide(goal)["state"], "ready")
        self.a.rollback_tool(tool["id"], 1, reason="Retest first.")
        self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "help")

    @ENGINE
    def test_pin_changed_mid_decision(self):
        tool = self.a.synthesize("crate", CASES, objective=OBJECTIVE)
        self.reply("use:1", during=lambda: self.a.rollback_tool(tool["id"], 1, reason="Retest."))
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG.splitlines()[1]))
        self.assertEqual(result["state"], "interrupted")
        self.assertFalse(self.a.inspect()["checkpoints"])

    def test_competing_claim_then_pause_and_receipt_recovery(self):
        goal = self.a.goal(OBJECTIVE, text=LOG)
        nested = []
        def overlap():
            nested.append(self.decide(goal)["state"])
            self.a.pause()
        self.reply("answer", "stdio", during=overlap)
        self.assertEqual(self.decide(goal)["state"], "interrupted")
        self.assertEqual(nested, ["busy"])
        self.assertEqual(self.decide(goal)["state"], "paused")
        self.a.resume()
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal)["text"], "stdio")
        self.llama.request.assert_called_once()

    def test_grant_renewal_invalidates_answer_and_preserves_usage(self):
        self.reply("answer", "stdio", during=self.grant)
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG))
        self.assertEqual(result["state"], "failed")
        with self.a.store() as db:
            receipt = ai.receipt(db, self.a.actor, result["request_id"])
            self.assertEqual(receipt["tokens"]["input_tokens"], 27)
        self.assertFalse(self.a.inspect()["checkpoints"])

    def test_unknown_receipt_no_blind_retry_even_after_reopen(self):
        self.llama.getresponse.side_effect = TimeoutError("late")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "unknown")
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal)["state"], "unknown")
        self.llama.request.assert_called_once()

    def test_call_cap_and_inherited_goal(self):
        self.grant(calls=1)
        self.reply("answer", "stdio")
        self.assertEqual(self.decide(self.a.goal(OBJECTIVE, text=LOG))["state"], "completed")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "held")
        self.a.export(self.root / "saved")
        self.a = Agent.restore(self.root / "other", self.root / "saved")
        self.grant()
        self.assertEqual(self.decide(goal)["state"], "held")
        self.assertIn("stdio", self.a.run(goal=goal)["text"])
        self.llama.request.assert_called_once()

    def connect(self, *, delegate=True):
        from studio import org_store
        self.grant(delegate=delegate)
        self.workspace = self.root / "local-studio"
        org_store.init(self.workspace, 1800000000)
        self.studio = Studio(self.workspace, "engineering", clock=lambda: 1800000000)
        self.studio.authorize(self.a, kinds=["relay"], hosted_peers=["coordinator"], expires=1800000060)
        self.a.connect(self.studio, reconcile=False)
        return {"coordinator": "Which example may I share?", "marketing": "Alternate contact."}

    def test_exact_approved_question_only_no_sync_and_lost_checkpoint(self):
        from studio import org_store
        contacts = self.connect()
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.reply("ask:coordinator", "I also attached the private log.")
        with patch.object(agent_relay, "send", side_effect=AssertionError("No automatic send.")):
            real = agent_relay._queue
            def interrupted(*args, **kwargs):
                real(*args, **kwargs)
                raise OSError("Interrupted before local commit")
            with patch.object(agent_relay, "_queue", side_effect=interrupted):
                with self.assertRaises(OSError):
                    self.decide(goal, contacts=contacts)
            self.assertFalse(self.a.outbox())
            result = self.decide(goal, contacts=contacts)
            self.assertEqual(result["state"], "queued", result)
            self.assertEqual(decisions.decide(Agent(self.a.path), goal), result)
        entry, = self.a.outbox()
        self.assertEqual((entry["text"], entry["state"]), (contacts["coordinator"], "queued"))
        self.assertNotIn("marketing", str(self.llama.request.call_args))
        self.assertNotIn("Which example", str(self.llama.request.call_args))
        with org_store.database(self.workspace) as db:
            self.assertFalse(db.execute("SELECT * FROM org_portable_relay").fetchall())
        self.llama.request.assert_called_once()

    def test_contact_no_longer_permitted(self):
        contacts = self.connect()
        self.reply("ask:coordinator", during=lambda: self.studio.revoke(self.a))
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal, contacts=contacts)["state"], "interrupted")
        self.assertFalse(self.a.outbox())

    def test_no_delegation_and_absent_contact(self):
        contacts = self.connect(delegate=False)
        self.reply("ask:coordinator")
        result = self.decide(self.a.goal(OBJECTIVE), contacts=contacts)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("ask:coordinator", str(self.llama.request.call_args))
        self.grant(delegate=True)
        self.reply("ask:marketing")
        result = self.decide(self.a.goal(OBJECTIVE), contacts=contacts)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(self.a.outbox())

    def test_lost_receipt_cannot_be_rebound_to_another_question(self):
        contacts = self.connect()
        self.reply("ask:coordinator")
        goal = self.a.goal(OBJECTIVE)
        with patch.object(decisions, "_save", side_effect=OSError("Synthetic power loss")):
            with self.assertRaises(OSError):
                self.decide(goal, contacts=contacts)
        denied = self.decide(goal, contacts={"coordinator": "What about the next release?"})
        self.assertEqual(denied["state"], "help")
        self.assertFalse(self.a.outbox())
        self.assertEqual(self.decide(goal, contacts=contacts)["state"], "queued")
        self.llama.request.assert_called_once()

    def test_underdetermined_examples_do_not_install_a_preference(self):
        self.reply("practice", next="bm25:passages/low")
        cases = [dict(input="x", output="abc"), dict(input="y", output="abc")]
        goal = self.a.goal(OBJECTIVE, text="unknown", examples=cases)
        failure = self.decide(goal)
        self.assertEqual(failure["state"], "help")
        self.assertNotIn("next", failure)
        self.assertFalse(self.a.inspect()["tools"])
        self.assertEqual(self.decide(goal), failure)
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT * FROM agent_model_preferences").fetchall())

    def test_no_preference_minimal_action(self):
        payload = dict(action="answer", text="stdio")
        self.llama.getresponse.return_value = http.reply(dict(model="local-test",
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content=json.dumps(payload)))],
            usage=dict(prompt_tokens=21, completion_tokens=11)))
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG), allow_preference=False)
        self.assertEqual(result["state"], "completed")
        self.assertNotIn("next", result)
        self.assertEqual(result["receipt"]["tokens"]["output_tokens"], 11)

    def test_preference_change_during_call_wins(self):
        self.reply("answer", "stdio", next="bm25:passages/high",
                   during=lambda: self.a.prefer("local:extractive", objective=OBJECTIVE))
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "interrupted")
        self.assertEqual(self.a.run(goal=goal)["receipt"]["route"], "local:extractive")
