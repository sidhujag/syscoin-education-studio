import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import personas
from studio.__main__ import Studio


FIRST = "core-watch"
SECOND = "tanenbaum-lab"
QUESTION = "Which receipts let readers verify the parent header commitment?"
BENEFIT = "Give Syscoin builders a repeatable way to trace an AuxPoW commitment."


def decision(action, *, subject=QUESTION, peer=None):
    return {
        "action": action,
        "subject": subject,
        "reason": "Checking a concrete detail is useful to readers.",
        "note": "Check the coinbase evidence in the public documentation." if action == "field_note" else "",
        "source_ids": [] if action == "idle" else ["auxpow-core"],
        "syscoin_value": "" if action == "idle" else BENEFIT,
        "peer": peer or {},
        "next_interest": "",
    }


def consult(to=SECOND, *, subject=QUESTION):
    return decision("consult", subject=subject, peer={"to": to})


def reply(message_id, disposition, action="idle", *, subject=QUESTION):
    return decision(action, subject=subject, peer={
        "message_id": message_id, "disposition": disposition,
        "contribution": "I can check this against the public technical reference."
    })


class PersonaCoordinationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.studio = Studio(Path(self.temp.name), 1)
        self.swarm = self.studio.swarm

    def check(self, persona, output, mode="demo"):
        with patch.object(personas, "_offline", return_value=output):
            return personas.check(self.swarm, persona, mode)

    def messages(self, persona):
        return next(profile["messages"] for profile in personas.state(self.swarm.db_path)["personas"] if profile["id"] == persona)

    def test_inbox_retains_mode_and_recipient_owns_reframing(self):
        sent = self.check(FIRST, consult())
        self.assertEqual(sent["action"], "consult")
        self.assertIsNone(sent["run_id"])
        ident = sent["message_id"]
        self.assertEqual(self.messages(FIRST), self.messages(SECOND))
        self.assertEqual(self.messages(SECOND)[0]["status"], "pending")
        self.assertEqual(self.messages(SECOND)[0]["from"], FIRST)
        self.assertEqual(self.messages(SECOND)[0]["to"], SECOND)

        plans = []
        def model(context, schema, instructions):
            plans.append(context)
            return decision("idle"), 0, 0

        with patch.dict(os.environ, {"OPENAI_API_KEY": "mocked"}):
            with patch.object(personas, "_public_json", side_effect=OSError("offline")):
                with patch.object(self.swarm, "persona_decision", side_effect=model):
                    result = personas.check(self.swarm, SECOND, "openai")
        self.assertEqual(result["action"], "idle")
        self.assertEqual(plans[0]["peer_inbox"], [])
        self.assertEqual(self.messages(SECOND)[0]["status"], "pending")

        revised = "How do testnet users reproduce the header commitment check?"
        handled = self.check(SECOND, reply(ident, "reframe", "research", subject=revised))
        self.assertEqual(handled["action"], "research")
        self.assertEqual(handled["subject"], revised)
        self.assertEqual(handled["message_id"], ident)
        self.assertEqual(self.messages(SECOND)[0]["status"], "reframed")
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual(run["id"], handled["run_id"])
        self.assertEqual(run["mode"], "demo")
        self.assertEqual(run["persona"]["id"], SECOND)
        self.assertIn(BENEFIT, run["persona"]["reason"])
        repeated = self.check(SECOND, reply(ident, "accept", "research"))
        self.assertEqual(repeated["action"], "error")
        self.assertEqual(len(self.swarm.snapshot()["runs"]), 1)

    def test_bidirectional_echo_cooldown_and_terminal_decline(self):
        sent = self.check(FIRST, consult())
        original = sent["message_id"]
        same = self.check(FIRST, consult(subject=QUESTION.upper().rstrip("?")))
        self.assertEqual(same["message_id"], original)
        self.assertEqual(same["action"], "idle")
        echo = self.check(SECOND, consult(FIRST))
        self.assertEqual(echo["message_id"], original)
        unrelated = self.check(FIRST, consult(subject="Which layer confirms a result?"))
        self.assertIsNone(unrelated["message_id"])
        outcome = self.check(SECOND, reply(original, "decline"))
        self.assertEqual(outcome["action"], "idle")
        self.assertEqual(self.messages(FIRST)[0]["status"], "declined")
        self.assertEqual(self.swarm.snapshot()["runs"], [])

    def test_accept_keeps_frozen_question_and_private_text_is_not_shared(self):
        secret = "My private notebook includes this confidential personal business account information."
        personas.add_note(self.swarm.db_path, FIRST, secret, mode="demo")
        unsafe = consult(subject=secret)
        refused = self.check(FIRST, unsafe)
        self.assertEqual(refused["action"], "error")
        self.assertEqual(self.messages(SECOND), [])
        good = self.check(FIRST, consult())
        accepted = self.check(SECOND, reply(good["message_id"], "accept", "research", subject="A different question"))
        self.assertEqual(accepted["subject"], QUESTION)
        self.assertEqual(self.messages(SECOND)[0]["status"], "accepted")
        self.assertNotIn(secret, json.dumps(self.messages(SECOND)))

    def test_deferral_is_bounded_and_cannot_trigger_research(self):
        with patch("studio.personas.time.time", return_value=100000):
            sent = self.check(FIRST, consult())
        ident = sent["message_id"]
        for index in range(3):
            with patch("studio.personas.time.time", return_value=100001 + index * personas.PEER_DELAY):
                self.check(SECOND, reply(ident, "defer"))
        self.assertEqual(self.messages(FIRST)[0]["status"], "declined")
        self.assertEqual(self.swarm.snapshot()["runs"], [])

    def test_ambiguous_interrupted_research_does_not_requeue(self):
        sent = self.check(FIRST, consult())
        ident = sent["message_id"]
        with patch.object(self.swarm, "create_run", side_effect=RuntimeError("busy")):
            result = self.check(SECOND, reply(ident, "accept", "research"))
        self.assertEqual(result["action"], "error")
        self.assertEqual(self.messages(FIRST)[0]["status"], "interrupted")
        self.assertEqual(self.swarm.snapshot()["runs"], [])

    def test_offline_fixture_can_consult_without_operator_note(self):
        first = personas.check(self.swarm, FIRST, "demo")
        second = personas.check(self.swarm, FIRST, "demo")
        third = personas.check(self.swarm, FIRST, "demo")
        self.assertEqual([first["action"], second["action"], third["action"]], ["field_note", "idle", "consult"])
        received = personas.check(self.swarm, SECOND, "demo")
        self.assertEqual(received["action"], "research")
        self.assertEqual(received["message_id"], third["message_id"])
        self.assertEqual(self.swarm.snapshot()["runs"][0]["mode"], "demo")

    def test_curiosity_is_kept_separate_between_demo_and_live(self):
        staged = decision("idle")
        staged["next_interest"] = "Demo-only curiosity"
        self.check(FIRST, staged)
        live_contexts = []

        def model(context, schema, instructions):
            live_contexts.append(context)
            answer = decision("idle")
            answer["next_interest"] = "Live-only curiosity"
            return answer, 2, 3

        with patch.dict(os.environ, {"OPENAI_API_KEY": "mocked"}):
            with patch.object(personas, "_public_json", side_effect=OSError("offline")):
                with patch.object(self.swarm, "persona_decision", side_effect=model):
                    personas.check(self.swarm, FIRST, "openai")
        self.assertEqual(live_contexts[0]["desk"]["interest"], "")
        with patch.object(personas, "_offline", wraps=personas._offline) as offline:
            personas.check(self.swarm, FIRST, "demo")
        self.assertEqual(offline.call_args.args[0]["interest"], "Demo-only curiosity")


if __name__ == "__main__":
    unittest.main()
