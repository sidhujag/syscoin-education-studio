"""Portable primary routing. Only the HTTP fixtures emulate a model service."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_models as models, client_expenses
from tests import provider_fixtures as http


PROMPT = "Which build failed?\nBuild 1 passed.\nBuild 2 failed. Retry after cache warmup.\nBuild 3 passed."
FULL = "Build 2 failed. Retry after cache warmup."
FIRST, SECOND = models.LOCAL
SECRET = "synthetic-provider-receipt-only"
ANTHROPIC = "anthropic:claude-sonnet-5-5"
OPENAI = "openai:gpt-6.3-astra"


class Personal(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.open("one")
        self.enterContext(patch.dict(os.environ, {"TEST_MODEL": SECRET}))
        for actor in ("alice", "beth"):
            ai.grant(self.db, actor)
            ai.grant(self.db, actor, route=SECOND)
        self.db.commit()

    def open(self, name):
        db = self.enterContext(closing(sqlite3.connect(self.home/name)))
        db.row_factory = sqlite3.Row
        ai.install(db)
        return db

    def invoke(self, request_id="check", *, actor="alice", prompt=PROMPT, now=10, **kw):
        return ai.infer(self.db, actor, prompt, objective="build", request_id=request_id, now=now, **kw)

    def authorize(self, route=OPENAI, **kw):
        params = dict(route=route, key_env="TEST_MODEL", budget_micros=100000,
                      input_rate=1000, output_rate=2000)
        ai.grant(self.db, "alice", **dict(params, **kw))
        self.db.commit()

    def test_standalone_receipt_clock_survives_reinstall_and_rollback(self):
        from studio import agent_store
        db=self.open("independent")
        self.assertFalse(db.in_transaction)
        db.execute("INSERT INTO agent_model_runs(actor,request_id) VALUES('alice','first')")
        db.execute("UPDATE agent_model_runs SET proposed=? WHERE request_id='first'",
                   (json.dumps(dict(own_context={})),))
        db.commit()
        self.assertEqual(db.execute("SELECT position FROM agent_model_runs").fetchone()[0],1)
        self.assertEqual(agent_store.observation_position(db),2)
        db.rollback()
        reopened=self.open("independent")
        self.assertFalse(reopened.in_transaction)
        self.assertEqual(agent_store.observation_position(reopened),2)

    def test_peer_limits_follow_only_the_same_actors_current_route(self):
        def terms(actor="alice"):
            return next((g["peer_calls"], g["peer_budget_micros"]) for g in ai.discover(self.db, actor)
                        if g["route"] == OPENAI)
        self.authorize(private=True, calls=4, peer_calls=1, budget_micros=1000)
        self.authorize(private=True, calls=8, budget_micros=8000)
        self.assertEqual(terms(), (1, 250))
        ai.grant(self.db, "beth", route=OPENAI, private=True, key_env="TEST_MODEL", provider_managed=True,
                 input_rate=10, output_rate=10)
        self.assertEqual(terms("beth"), (None, None))
        self.authorize(private=True, provider_managed=True, calls=None, budget_micros=None)
        self.assertEqual(terms(), (1, 250))
        self.authorize(private=True, peer_calls=None)
        self.assertEqual(terms(), (None, None))
        self.authorize(private=True, calls=1, peer_calls=1)
        self.authorize(private=True, calls=4)
        self.assertEqual(terms(), (1, 0))
        ai.revoke(self.db, "alice", OPENAI)
        self.authorize(private=True)
        self.assertEqual(terms(), (None, None))

    def test_renewal_preserves_fixed_caps_and_only_tightens_calculated_shares(self):
        def update(total, **changes):
            self.authorize(private=True, calls=4, budget_micros=total, **changes)
            return next(g["peer_budget_micros"] for g in ai.discover(self.db, "alice")
                        if g["route"] == OPENAI)

        self.assertEqual(update(1000, peer_calls=1), 250)
        self.assertEqual(update(200), 50)
        self.assertEqual(update(1000), 50)
        self.assertEqual(update(1000, peer_budget_micros=None), 250)
        self.assertEqual(update(1000, peer_budget_micros=250), 250)
        with self.assertRaisesRegex(ValueError, "peer spend"):
            update(200)
        self.assertEqual(update(800), 250)
        self.assertEqual(update(200, peer_budget_micros=None), 50)

    def test_peer_call_pause_preserves_the_separate_spend_limit(self):
        def update(total, **changes):
            self.authorize(private=True, calls=4, budget_micros=total,
                           provider_managed=total is None, **changes)
            grant = next(g for g in ai.discover(self.db, "alice") if g["route"] == OPENAI)
            return grant["peer_calls"], grant["peer_budget_micros"], grant["peer_budget_fixed"]

        self.assertEqual(update(8000, peer_calls=1, peer_budget_micros=80), (1, 80, True))
        self.assertEqual(update(8000, peer_calls=0), (0, 80, True))
        self.assertEqual(update(8000, peer_calls=1), (1, 80, True))
        self.assertEqual(update(None, peer_calls=0), (0, 80, True))
        self.assertEqual(update(None), (0, 80, True))
        self.assertEqual(update(None, peer_calls=1), (1, 80, True))
        self.assertEqual(update(50, peer_calls=0), (0, 80, True))
        with self.assertRaisesRegex(ValueError, "peer spend"):
            update(50, peer_calls=1)
        self.assertEqual(update(50), (0, 80, True))
        self.assertEqual(update(50, peer_calls=1, peer_budget_micros=None), (1, 12, False))
        self.assertEqual(update(8000, peer_calls=0), (0, 12, False))
        self.assertEqual(update(8000, peer_calls=1), (1, 12, False))
        self.assertEqual(update(8000, peer_calls=None), (None, None, False))

    def test_two_agents_choose_before_first_call_and_change_after_reopen(self):
        ai.prefer(self.db, "beth", objective="build", route=SECOND, now=2)
        self.db.commit()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")):
            a = self.invoke()
            b = self.invoke(actor="beth", context="private")
            self.assertEqual((a["route"], a["text"]), (FIRST, "Build 2 failed."))
            self.assertEqual((b["route"], b["text"]), (SECOND, FULL))
            self.assertNotEqual(a["charge_ref"], b["charge_ref"])
            self.db = self.open("one")
            self.assertEqual(self.invoke(), a)
            self.assertEqual(self.invoke("next", actor="beth")["route"], SECOND)
            self.assertEqual(self.invoke("third", actor="beth", route=FIRST)["route"], FIRST)
            self.assertEqual(self.invoke("fourth", actor="beth")["route"], SECOND)
        self.assertEqual(client_expenses.summary(self.db, "build")["attempts"], 5)

    def test_blind_comparison_withdrawal_rollback_and_cold_replay(self):
        kwargs = dict(objective="build", prompt=PROMPT, expected=FULL, check_id="qa-2")
        with self.assertRaises(ValueError):
            ai.benchmark(self.db, "alice", reviewer="alice", **kwargs)
        ai.benchmark(self.db, "alice", reviewer="reviewer", **kwargs)
        ai.prefer(self.db, "alice", route=FIRST, policy="measured", now=1)
        self.db.commit()
        self.assertEqual(self.invoke(check_id="qa-2", prompt="Different")["state"], "held")
        self.invoke("baseline", route=FIRST, check_id="qa-2")
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], FIRST)
        self.invoke("repeat", route=SECOND, check_id="qa-2")
        self.db = self.open("one")
        result = self.invoke("learned")
        self.assertEqual(result["route"], SECOND)
        self.assertIn("1 paired", result["factors"])
        self.assertEqual(ai.choose(self.db, "alice", objective="separate")["route"], FIRST)
        ai.prefer(self.db, "alice", route=FIRST, now=20)
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], FIRST)
        self.assertTrue(ai.undo(self.db, "alice", now=21))
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], SECOND)
        ai.withdraw(self.db, "alice", "qa-2")
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], FIRST)

    def test_incompatible_data_tools_and_wrong_authority_block_before_charge(self):
        self.authorize()
        with patch.object(models, "complete", side_effect=AssertionError) as call:
            for kwargs in (dict(route=OPENAI, context="private"), dict(route=OPENAI, allow_external=False),
                           dict(route=ANTHROPIC), dict(route=SECOND, tools=["shell"]), dict(delegate=True),
                           dict(modality="audio"), dict(modality="video"), dict(route=FIRST, effort="xhigh"),
                           dict(before_send=lambda db: False)):
                self.assertEqual(self.invoke(**kwargs)["state"], "held")
            with patch.dict(os.environ, {"TEST_MODEL": SECRET+"changed"}):
                self.assertEqual(self.invoke(route=OPENAI)["state"], "held")
            call.assert_not_called()
        self.assertIsNone(ai.receipt(self.db, "alice", "check"))
        self.assertFalse(list(client_expenses.portable(self.db)))

    def test_no_advantage_from_retrying_a_failed_check_or_only_missing_answers(self):
        ai.benchmark(self.db, "alice", objective="build", check_id="both-miss", reviewer="owner",
                     prompt=PROMPT, expected="An answer neither model can extract.")
        ai.prefer(self.db, "alice", route=FIRST, policy="measured", now=1)
        self.db.commit()
        for route in (FIRST, SECOND):
            initial = self.invoke(route, route=route, check_id="both-miss")
            self.assertEqual(initial, self.invoke(route, route=route, check_id="both-miss"))
            self.assertEqual(self.invoke(route+"-2", route=route, check_id="both-miss")["state"], "held")
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], FIRST)
        self.assertEqual([(item["checked"], item["passed"], item["attempts"])
                          for item in ai.measurements(self.db, "alice", "build")], [(1, 0, 1), (1, 0, 1)])

    def test_rolling_shared_allowance_and_replay_id(self):
        for route in models.LOCAL:
            ai.grant(self.db, "alice", route=route, calls=1)
        self.db.commit()
        result = self.invoke()
        self.assertEqual(self.invoke(), result)
        with self.assertRaises(ValueError):
            self.invoke(prompt="Different")
        waiting=self.invoke("next", route=SECOND, now=86409)
        self.assertEqual((waiting["state"],waiting["retry_at"]),("held",86410))
        self.assertIsNone(waiting["usage_ref"])
        self.assertEqual(self.invoke("next", route=SECOND, now=86410)["state"], "completed")
        self.authorize(budget_micros=10)
        impossible=self.invoke("third", route=OPENAI)
        self.assertEqual(impossible["state"], "held")
        self.assertNotIn("retry_at",impossible)

    def test_pending_send_deduped_in_sibling_and_restored_copy(self):
        self.authorize()

        def lose_response(*args, **kwargs):
            sibling = self.open("one")
            self.assertEqual(ai.receipt(sibling, "alice", "check")["state"], "unknown")
            self.snapshot = ai.export_state(sibling, "alice")
            raise TimeoutError

        with patch.object(models, "complete", side_effect=lose_response) as transport:
            first = self.invoke(route=OPENAI)
            self.assertEqual(first["state"], "unknown")
            self.assertEqual(self.invoke(route=OPENAI), first)
            held=self.invoke("fresh", route=OPENAI)
            self.assertEqual(held["state"], "held")
            self.assertNotIn("retry_at",held)  # An unknown prior charge is not a clock expiry.
            self.db = self.open("copy")
            ai.restore_state(self.db, "alice", self.snapshot)
            self.db.commit()
            restored = self.invoke(route=OPENAI)
            self.assertEqual((restored["state"], restored["usage_ref"]), ("unknown", first["usage_ref"]))
            self.assertEqual(ai.discover(self.db, "alice"), [])
            transport.assert_called_once()
        with self.db:
            for _ in range(2):
                saved = ai.reconcile(self.db, "alice", "check", now=24, evidence="provider:23",
                                     spent_micros=23, text="The result.", inputs=4, outputs=3)
        self.assertEqual(self.invoke(route=OPENAI), saved)
        self.assertEqual(saved["cost_micros"], 23)
        self.assertEqual(len(list(client_expenses.portable(self.db))), 1)
        for field in (PROMPT, SECRET, "TEST_MODEL", "key_env"):
            self.assertNotIn(field, json.dumps(self.snapshot))

    def test_messages_wire_keeps_counted_cache_and_hides_reasoning(self):
        self.authorize(ANTHROPIC, private=True)
        data = dict(type="message", role="assistant", model="claude-sonnet-5-5", stop_reason="end_turn",
                    content=[dict(type="thinking", thinking="Internal scratch"),
                             dict(type="text", text=FULL)],
                    usage=dict(input_tokens=2, cache_read_input_tokens=8, output_tokens=11))
        with patch.object(models, "HTTPSConnection") as conn:
            client = conn.return_value
            client.getresponse.return_value = http.reply(data)
            result = self.invoke(route=ANTHROPIC, effort="high", context="private")
            self.assertEqual(result["state"], "completed", result)
            self.assertEqual(client.request.call_args.args, ("POST", "/v1/messages"))
            body = json.loads(client.request.call_args.kwargs["body"])
            self.assertEqual(body["output_config"]["effort"], "high")
            self.assertEqual(body["messages"], [{"role":"user", "content":PROMPT}])
            self.assertNotIn("Internal scratch", json.dumps(ai.export_state(self.db, "alice")))
        self.assertEqual(result["tokens"], dict(input_tokens=10, output_tokens=11))
        self.assertEqual(result["estimate_micros"], 32)
        self.assertIsNone(result["cost_micros"])

    def test_responses_proposes_only_an_approved_tool(self):
        self.authorize(tools=["parser"], delegate=True)
        def call(name,args,text=""):
            output=[]
            if text:
                output.append(dict(type="message",role="assistant",status="completed",content=[dict(type="output_text",text=text)]))
            output.append(dict(type="function_call",status="completed",call_id="actual-choice",name=name,arguments=json.dumps(args)))
            return http.reply(http.response(output=output))
        with patch("studio.client_provider.HTTPSConnection") as conn:
            client=conn.return_value
            client.getresponse.return_value=call("propose_tool",dict(name="parser",argument="build:42"),"Check the log.")
            result=self.invoke(route=OPENAI,tools=["parser"],delegate=True)
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(result["text"],"Check the log.")
            self.assertEqual(result["proposal"],dict(action="tool",name="parser",argument="build:42"))
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses"))
            data=json.loads(client.request.call_args.kwargs["body"])
            self.assertFalse(data["store"])
            self.assertNotIn("previous_response_id",data)
            self.assertNotIn("format",data.get("text",{}))
            self.assertEqual({f["name"] for f in data["tools"]},{"propose_tool","delegate_work"})
            client.getresponse.return_value=call("propose_tool",dict(name="different",argument="build:42"))
            denied=self.invoke("retry",route=OPENAI,tools=["parser"])
            self.assertEqual(denied["state"],"failed")
            self.assertIsNone(denied["proposal"])
            client.getresponse.return_value=call("delegate_work",dict(argument="Review the checked build."))
            selected=self.invoke("delegate",route=OPENAI,delegate=True)
            self.assertEqual(selected["state"],"completed",selected)
            self.assertEqual(selected["text"],"")
            self.assertEqual(selected["proposal"],dict(action="delegate",name="",argument="Review the checked build."))
            # Real final ordinary text—even if it resembles the old envelope—is
            # not an operation. Recover exactly once without extra inference.
            marker='{"action":"tool","name":"parser","argument":"build:42"}'
            client.getresponse.return_value=http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",content=[dict(type="output_text",text=marker)])]))
            plain=self.invoke("plain",route=OPENAI,tools=["parser"],delegate=True)
            self.assertEqual((plain["state"],plain["text"],plain["proposal"]),("completed",marker,None))
            self.assertEqual(self.invoke("plain",route=OPENAI,tools=["parser"],delegate=True),plain)
            self.assertEqual(client.request.call_count,4)

    def test_revocation_holds_result_and_retains_usage(self):
        self.authorize()
        def revoked(*args, **kwargs):
            with self.open("one") as sibling:
                ai.revoke(sibling, "alice", OPENAI)
            return "Do not use this.", (21, 2)
        with patch.object(models, "complete", side_effect=revoked):
            result = self.invoke(route=OPENAI)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["text"])
        self.assertEqual(result["tokens"]["input_tokens"], 21)
        self.assertIsNone(result["cost_micros"])

    def test_llama_constrains_small_choices_without_compiling_the_full_hosted_schema(self):
        small = dict(type="object", properties=dict(action=dict(type="string", enum=["ask", "continue"])),
                     required=["action"], additionalProperties=False)
        nested = dict(type="object", properties=dict(task=small))
        large = dict(small, description="x" * 4096)
        with patch.object(models, "HTTPConnection") as connection:
            client = connection.return_value
            for schema in (small, nested, large):
                client.getresponse.return_value = http.reply(dict(model="cpu", choices=[
                    dict(finish_reason="stop", message=dict(role="assistant", content='{"action":"ask"}'))],
                    usage=dict(prompt_tokens=14, completion_tokens=4)))
                models.complete("llama:cpu", PROMPT, effort="low", schema=schema, port=8080)
                wire = json.loads(client.request.call_args.kwargs["body"])
                self.assertEqual(wire["reasoning_format"], "deepseek")
                mode = wire["response_format"]
                self.assertEqual(mode["type"], "json_object")
                self.assertEqual(mode.get("schema"), small if schema == small else None)
            literal = json.dumps({"body": "The literal `<think>` and `</think>` tags are examples."})
            schema = dict(type="object", properties=dict(body=dict(type="string")),
                          required=["body"], additionalProperties=False)
            client.getresponse.return_value = http.reply(dict(model="cpu", choices=[dict(finish_reason="stop",
                message=dict(role="assistant", content=literal, reasoning_content="Fictional hidden reasoning"))],
                usage=dict(prompt_tokens=14, completion_tokens=4)))
            result, _ = models.complete("llama:cpu", PROMPT, effort="low", schema=schema, port=8080)
            self.assertEqual(result, literal)
            self.assertEqual(json.loads(client.request.call_args.kwargs["body"])["reasoning_format"], "deepseek")

    def test_llama_loopback_real_http_without_credentials_or_redirects(self):
        records = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                records.append((self.path, self.headers, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                raw = dict(model="cpu", choices=[dict(finish_reason="stop", message=dict(role="assistant",
                       content="verified", reasoning_content="not returned"))],
                       usage=dict(prompt_tokens=12, completion_tokens=4))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(raw).encode())

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.timeout = 2
            thread = Thread(target=server.handle_request)
            thread.start()
            ai.grant(self.db, "alice", route="llama:cpu", private=True, port=server.server_port)
            self.db.commit()
            result = self.invoke(route="llama:cpu", context="private")
            thread.join(4)
        self.assertEqual(result["text"], "verified", result)
        self.assertEqual(result["cost_micros"], 0)
        self.assertEqual(len(records), 1)
        path, headers, request = records[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertIsNone(headers.get("Authorization"))
        self.assertEqual(request["messages"][-1]["content"], PROMPT)
        self.assertEqual(request["reasoning_format"], "deepseek")

    def test_measured_latency_price_and_failures_cannot_move_a_different_payer(self):
        self.authorize(OPENAI, payer="research")
        self.authorize(ANTHROPIC, payer="research")
        with patch.object(models, "complete", return_value=("Result", (7, 4))), \
                patch("studio.agent_inference.time.monotonic_ns", side_effect=(0, 30000000, 0, 80000000)):
            self.invoke("a", route=OPENAI)
            self.invoke("b", route=ANTHROPIC)
        for key, price in (("a", 100), ("b", 40)):
            ai.reconcile(self.db, "alice", key, now=11, evidence="bill-"+key, spent_micros=price)
        ai.prefer(self.db, "alice", route=ANTHROPIC, policy="fast", now=12)
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], OPENAI)
        ai.prefer(self.db, "alice", route=OPENAI, policy="economy", now=13)
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], ANTHROPIC)
        self.db.commit()
        with patch.object(models, "complete", side_effect=TimeoutError):
            self.assertEqual(self.invoke("fail", route=ANTHROPIC)["state"], "unknown")
        self.assertEqual(ai.choose(self.db, "alice", objective="build")["route"], OPENAI)
        self.assertEqual(self.invoke("cost-pending")["state"], "held")
        ai.prefer(self.db, "alice", route=FIRST, policy="fast", now=14)
        self.assertIn(ai.choose(self.db, "alice", objective="build")["route"], models.LOCAL)

    def test_grant_removed_at_dispatch_boundary_does_not_send(self):
        self.authorize()
        with patch.object(models, "complete") as send:
            result = self.invoke(route=OPENAI, before_send=lambda db: ai.revoke(db, "alice", OPENAI))
            self.assertEqual(result["state"], "held")
            send.assert_not_called()
        self.assertIsNone(ai.receipt(self.db, "alice", "check"))

    def test_zero_token_receipt_alone_does_not_mean_no_bill(self):
        self.authorize()
        with patch.object(models, "complete", return_value=("Answer", (0, 0))):
            result = self.invoke(route=OPENAI)
        self.assertIsNone(result["cost_micros"])
        self.assertEqual(client_expenses.summary(self.db, "build")["unknown"], 1)

    def test_revoked_then_identically_reapproved_does_not_release_the_old_answer(self):
        self.authorize()
        def replace(*args, **kwargs):
            ai.revoke(self.db, "alice", OPENAI)
            self.authorize()
            return "Old response", (8, 2)
        with patch.object(models, "complete", side_effect=replace):
            result = self.invoke(route=OPENAI)
        self.assertEqual((result["state"], result["text"]), ("failed", ""))
        self.assertEqual(result["tokens"]["output_tokens"], 2)

    def test_conflicting_trusted_receipt_rolls_back_only_its_own_mutation(self):
        self.authorize()
        with patch.object(models,"complete",side_effect=TimeoutError) as send:
            first=self.invoke(route=OPENAI)
            self.assertEqual(first["state"],"unknown")
            send.assert_called_once()
        ref=first["usage_ref"]
        client_expenses.settle(self.db,11,ref,5)
        self.db.commit()
        def snapshot():
            return tuple(tuple(self.db.execute(sql,(key,)).fetchone()) for sql,key in (
                ("SELECT * FROM agent_model_runs WHERE request_id=?","check"),
                ("SELECT * FROM org_cost_usage WHERE usage_ref=?",ref),
                ("SELECT * FROM org_cost_receipts WHERE charge_ref=?",ref)))
        before=snapshot()
        with self.db:
            pref=ai.prefer(self.db,"beth",route=SECOND,now=12,objective="unrelated")
            for _ in range(2):  # A rejected receipt never becomes a valid replay.
                with self.assertRaises(ValueError):
                    ai.reconcile(self.db,"alice","check",now=12,evidence="wrong-price",spent_micros=7)
                self.assertEqual(snapshot(),before)
            later=ai.prefer(self.db,"beth",route=FIRST,now=13,objective="another")
        self.db=self.open("one")
        self.assertEqual(snapshot(),before)
        self.assertEqual(ai.preference_id(self.db,"beth","unrelated"),pref)
        self.assertEqual(ai.preference_id(self.db,"beth","another"),later)
        with self.db:
            receipt=ai.reconcile(self.db,"alice","check",now=14,evidence="actual-price",spent_micros=5)
            self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",5))
            self.assertEqual(ai.reconcile(self.db,"alice","check",now=14,evidence="actual-price",spent_micros=5),receipt)
        with self.assertRaises(ValueError):
            ai.reconcile(self.db,"alice","check",now=15,evidence="wrong-price",spent_micros=7)
        self.assertEqual(ai.receipt(self.db,"alice","check"),receipt)
        [usage]=client_expenses.portable(self.db)
        self.assertEqual((usage["state"],usage["cost_micros"]),("failed",5))

    def test_reconcile_preserves_outer_rollback_and_all_receipt_dependent_effects(self):
        self.authorize()
        with patch.object(models,"complete",side_effect=TimeoutError):
            first=self.invoke(route=OPENAI)
        self.assertEqual(first["state"],"unknown")
        def reconcile():
            return ai.reconcile(self.db,"alice","check",now=20,evidence="actual-price",spent_micros=5)
        def snapshot():
            return (tuple(self.db.execute("SELECT * FROM agent_model_runs").fetchone()),
                    list(client_expenses.portable(self.db)))
        before=snapshot()
        # The low-level API does not commit the caller's transaction even
        # when reconciliation is its first write on a default connection.
        self.assertFalse(self.db.in_transaction)
        with self.assertRaisesRegex(RuntimeError,"Outer interruption"):
            with self.db:
                self.assertEqual(reconcile()["cost_micros"],5)
                self.assertTrue(self.db.in_transaction)
                raise RuntimeError("Outer interruption")
        self.assertEqual(snapshot(),before)
        def interrupted(db,actor,usage_ref):
            self.assertEqual(ai.receipt(db,actor,"check")["cost_micros"],5)
            ai.prefer(db,"beth",route=SECOND,now=20,objective="interrupted")
            raise RuntimeError("Assignment receipt interruption")
        with self.db:
            old=ai.prefer(self.db,"beth",route=FIRST,now=20,objective="unrelated")
            with patch.object(ai,"_retire_settled_assignment",side_effect=interrupted):
                with self.assertRaisesRegex(RuntimeError,"Assignment receipt interruption"):
                    reconcile()
            self.assertEqual(snapshot(),before)
            self.assertEqual(ai.preference_id(self.db,"beth","unrelated"),old)
            self.assertFalse(ai.preference_id(self.db,"beth","interrupted"))
        with self.db:
            receipt=reconcile()
        self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",5))
        self.assertEqual(len(list(client_expenses.portable(self.db))),1)

    def test_one_final_receipt_cannot_price_two_attempts_or_clear_a_second_hold(self):
        self.authorize()
        with patch.object(models, "complete", return_value=("Answer", (4, 1))):
            for request in ("a", "b"):
                self.invoke(request, route=OPENAI)
        for request in ("a", "a"):
            ai.reconcile(self.db, "alice", request, now=12, evidence="ref1", spent_micros=22)
        with self.assertRaises(ValueError):
            ai.reconcile(self.db, "alice", "b", now=12, evidence="ref1", spent_micros=22)
        summary = client_expenses.summary(self.db, "build")
        self.assertEqual((summary["unknown"], summary["reported_micros"]), (1, 22))
