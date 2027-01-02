"""Plain signed replies can reopen one confirmed short cutoff at full size."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival_mail as mail, agent_inference as ai, agent_local, agent_store, client_dialogue, model
from studio.agent import Agent
from tests import test_agent_signed_source_dispatch as signed
from tests.borrowed_fixture import setup_fixture


class PlainOutput(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self, signed.SourceDispatch())
        f.previews = []
        self.grant(16099)
        self.limits = []
        self.responses = []
        f.http.getresponse.side_effect = self.response

    def grant(self, amount, *, input_rate=1, **terms):
        with self.f.a.store(write=True) as db:
            ai.grant(db, self.f.a.actor, route=signed.ROUTE, key_env="SOURCE_FIXTURE_KEY",
                     private=True, calls=8, budget_micros=amount,
                     input_rate=input_rate, output_rate=100000, **terms)

    def response(self):
        limit = json.loads(self.f.http.request.call_args.kwargs["body"])["max_output_tokens"]
        self.limits.append(limit)
        kind = self.responses.pop(0)
        content = "Ready." if kind == "answer" else "Unfinished."
        doc = dict(status="completed", output=[dict(type="message", role="assistant", status="completed",
            content=[dict(type="output_text", text=content)])],
            usage=dict(input_tokens=10, output_tokens=2, cost_micros=1))
        if kind != "answer":
            doc.update(status="incomplete", incomplete_details=dict(reason="max_output_tokens"))
            if kind == "missing":
                doc.pop("usage")
        return signed.http.reply(doc)

    def wake(self):
        self.f.a = Agent(self.f.a.path)
        return mail.run_one(self.f.a, self.f.send, automatic=True)

    def message(self, body, **fields):
        f = self.f
        original = f.message
        def signed_message():
            msg = dict(original(), body=client_dialogue.mail_text(body, 1200), **fields)
            msg.pop("source")
            msg["source"] = agent_store.digest([f.reference, f.member, msg])
            return msg
        f.message = signed_message

    def test_full_length_multibyte_question_survives_cutoff_and_restart(self):
        body = "🟦🟨🟧" * 398 + " done."
        self.assertEqual(len(body), 1200)
        self.message(body)
        self.responses = ["cut", "answer"]
        self.start()
        self.grant(110000)
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual(self.limits, [160, 1024])
        for call in self.f.http.request.call_args_list:
            self.assertEqual(json.loads(call.kwargs["body"])["input"].partition("\n")[2], body)

    def test_whitespace_in_first_line_and_evidence_stays_literal(self):
        body = "Compare  two    spaces.\n   My  data."
        self.message(body)
        self.responses = ["answer"]
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertIn(body, json.loads(self.f.http.request.call_args.kwargs["body"])["input"])

    def test_first_quote_compares_full_private_request_on_each_route(self):
        self.message("Report status.")
        self.responses = ["answer"]
        f = self.f
        with f.a.store(write=True) as db:
            for route, rate in ((signed.ROUTE, 1000), ("openai:alternative", 1)):
                ai.grant(db, f.a.actor, route=route, key_env="SOURCE_FIXTURE_KEY", private=True, calls=8,
                         budget_micros=2300, input_rate=rate, output_rate=1000)
        # The preferred route can fund the bare question at 1024, but cannot
        # also cover the actual private activity and allowance instructions.
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual(self.limits, [1024])
        packet = json.loads(f.http.request.call_args.kwargs["body"])
        self.assertEqual(packet["model"], "alternative")
        self.assertEqual({tool["name"] for tool in packet["tools"]},{"local_file"})
        size = ai._bound(packet["input"], packet["instructions"], packet["tools"])
        with f.a.store() as db:
            row, = db.execute("SELECT * FROM agent_model_runs")
            self.assertEqual(row["reserve"], 1024 + (size + 999) // 1000)

    def test_peer_policy_sees_only_funded_routes_and_sends_once(self):
        self.message("Report status.", sender="peer")
        self.responses = ["answer"]
        f = self.f
        with f.a.store(write=True) as db:
            for route, changes in ((signed.ROUTE, {}), ("openai:alternate", {}),
                                   ("openai:reserved", dict(peer_budget_micros=1600)),
                                   ("openai:different", dict(payer="other")),
                                   ("openai:larger", dict(calls=9))):
                terms = dict(private=True, calls=8, budget_micros=120000, peer_calls=2,
                             peer_budget_micros=16099, input_rate=1000, output_rate=100000)
                ai.grant(db, f.a.actor, route=route, key_env="SOURCE_FIXTURE_KEY", **(terms | changes))
        policy = Mock(return_value=("openai:alternate", "low"))
        with (patch.object(agent_local, "now", return_value=1800000000),
              patch.object(ai, "_window", wraps=ai._window) as windows):
            self.assertEqual(mail.run_one(f.a, f.send, automatic=True, mail_policy=policy)["state"], "delivered")
        policy.assert_called_once()
        self.assertEqual({name for name, _ in policy.call_args.args[1]}, {signed.ROUTE, "openai:alternate"})
        self.assertEqual(json.loads(f.http.request.call_args.kwargs["body"])["model"], "alternate")
        self.assertEqual(len(self.limits), 1)
        self.assertTrue(16 <= self.limits[0] < 1024)
        # The automatic scan checks both payers. Dispatch checks only the selected payer.
        reads = [(call.args[0], call.args[1], call.kwargs["paid_peers"]) for call in windows.call_args_list]
        scan, dispatch = dict.fromkeys(db for db, _, _ in reads)
        self.assertCountEqual(reads, [(db, payer, peers)
            for db, payer in ((scan, "self"), (scan, "other"), (dispatch, "self"))
            for peers in (False, True)])

    def start(self):
        first = self.wake()
        self.assertEqual(first["state"], "failed")
        self.assertEqual(self.limits, [160])
        self.assertFalse(self.f.delivered)
        with self.f.a.store() as db:
            row, = db.execute("SELECT * FROM agent_model_runs")
            self.assertEqual((row["state"], row["reason"], row["cost"], row["text"]),
                             ("failed", model.OUTPUT_LIMIT_REACHED, 1, ""))
        return first["goal"]

    def test_explicit_retry_and_automatic_recovery_share_one_full_attempt(self):
        self.responses = ["cut", "answer"]
        goal = self.start()
        self.assertEqual(self.f.a.retry(goal)["state"], "ready")
        self.grant(50099)
        for _ in range(3):
            self.assertTrue(self.wake()["inactive"])
        self.assertEqual(self.limits, [160])
        self.grant(110000)
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual(self.wake()["state"], "idle")
        self.assertEqual(self.limits, [160, 1024])
        self.assertEqual([item["body"] for item in self.f.delivered], ["Ready."])
        with self.f.a.store() as db:
            failed, answer = db.execute("SELECT * FROM agent_model_runs ORDER BY rowid")
            self.assertNotEqual(failed["request_id"], answer["request_id"])
            self.assertEqual([row["cost"] for row in (failed, answer)], [1, 1])
            usage, = db.execute("SELECT json_extract(receipt,'$.usage_ref') FROM checkpoints WHERE phase='failed'").fetchone()
            self.assertEqual(usage, failed["usage_ref"])

    def test_known_short_retry_preserves_payer_and_never_retries_a_full_failure(self):
        self.responses = ["cut", "cut"]
        self.start()
        self.grant(110000, payer="other")
        self.assertTrue(self.wake()["inactive"])
        self.assertEqual(self.limits, [160])
        self.grant(110000, payer="self")
        self.assertEqual(self.wake()["state"], "failed")
        for _ in range(3):
            self.assertTrue(self.wake()["inactive"])
        self.assertEqual(self.limits, [160, 1024])
        self.assertFalse(self.f.delivered)

    def test_unknown_short_output_remains_on_its_first_receipt(self):
        self.responses = ["missing"]
        first = self.wake()
        self.assertEqual(first["state"], "unknown")
        with self.assertRaises(ValueError):
            self.f.a.retry(first["goal"])
        self.grant(110000)
        self.assertEqual(self.wake()["state"], "unknown")
        self.assertEqual(self.limits, [160])
        self.assertFalse(self.f.delivered)

    def test_manual_reply_keeps_the_fixed_limit(self):
        self.responses = ["answer"]
        f = self.f
        self.assertEqual(mail.run_one(f.a, f.send)["state"], "held")
        self.assertEqual(self.limits, [])
        self.grant(110000)
        self.assertEqual(mail.run_one(f.a, f.send)["state"], "delivered")
        self.assertEqual(self.limits, [1024])

    def test_peer_recovery_preserves_call_and_owner_reserve(self):
        f = self.f
        original = f.message

        def peer():
            msg = dict(original(), sender="peer")
            msg.pop("source")
            msg["source"] = agent_store.digest([f.reference, f.member, msg])
            return msg

        f.message = peer
        self.responses = ["cut", "answer"]
        self.grant(120000, peer_calls=1, peer_budget_micros=16099)
        self.start()
        self.grant(120000, peer_budget_micros=105000)
        self.assertTrue(self.wake()["inactive"])
        # A second call is allowed, but the owner's final share is reserved.
        self.grant(110000, peer_calls=2, peer_budget_micros=105000)
        self.assertTrue(self.wake()["inactive"])
        self.assertEqual(self.limits, [160])
        self.grant(120000)
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual(self.limits, [160, 1024])

    def test_retry_checks_the_same_signed_source_even_when_more_money_appears(self):
        self.responses = ["cut", "answer"]
        self.start()
        f = self.f
        original = f.message

        def changed():
            msg = dict(original(), body="A different request.")
            msg.pop("source")
            msg["source"] = agent_store.digest([f.reference, f.member, msg])
            return msg

        f.message = changed
        self.grant(110000)
        with self.assertRaisesRegex(ValueError, "original local message observation changed"):
            self.wake()
        self.assertEqual(self.limits, [160])
        self.assertFalse(f.delivered)

    def test_signed_correction_during_retry_connect_stops_the_old_dispatch(self):
        self.responses = ["cut", "answer"]
        self.start()
        self.grant(110000)
        f = self.f

        def correct():
            self.message("Check the revised report instead.", id=8, supersedes=7)
            mail.poll(Agent(f.a.path), f.send, observe=True)

        f.after_connection = correct
        self.assertEqual(self.wake()["state"], "failed")
        self.assertFalse(f.delivered)
        f.http.request.assert_called_once()
        with f.a.store() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT cost FROM agent_model_runs ORDER BY rowid")], [1, 0])
        f.after_connection = False
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual([item["event"] for item in f.delivered], [8])
        self.assertEqual(self.limits, [160, 1024])
        self.assertEqual(self.wake()["state"], "idle")

    def test_pending_full_attempt_leaves_later_mail_eligible(self):
        self.responses = ["cut", "answer"]
        self.start()
        f = self.f
        original = f.send
        second = dict(f.message(), id=8, body="Please check a later release.")
        second.pop("source")
        second["source"] = agent_store.digest([f.reference, f.member, second])

        def both(packet):
            action = signed.wire._verify(packet["public_key"], b"request", packet)["action"]
            if action == "poll":
                result = dict(enabled=True, messages=[f.message(), second], contacts=[])
            elif action == "deliver":
                self.assertEqual(packet["data"]["event"], 8)
                f.delivered.append(packet["data"])
                result = dict(state="delivered", event=9)
            else:
                return original(packet)
            return signed.wire._signed(f.signer, b"reply", dict(request=agent_store.digest(packet),
                id=1, state="placed", member=f.member, result=result))

        f.send = both
        self.assertEqual(self.wake()["event"], 8)
        self.assertEqual(self.limits, [160, 160])
        self.assertEqual([item["body"] for item in f.delivered], ["Ready."])
