"""Private operator slots, synthetic operator credentials and no network."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from studio import agent_arrival_mail, agent_cli, agent_cloud as cloud, agent_inference as ai
from studio import agent_models, agent_store, client_provider, cloud_usage, client_expenses, org_store, organization
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.native_mail_fixture import native_mail_fixture
from tests import provider_fixtures as http


LABEL = "build-operators"
NAMES = ["PERSONAL_FIXTURE_" + str(i) for i in range(3)]
VALUES = ["simulated-provider-value-" + str(i) for i in range(3)]
MODEL, OTHER = "openai:test-chat", "openai:other"
LIMITS = dict(payer="builds", input_rate=2, output_rate=4, budget_micros=5000, calls=8, efforts=["low"])
PROMPT = "Which step failed?"
USAGE = cloud_usage.Usage((21, 5), {}, cost_micros=7)


def answer(*args, **kwargs):
    return native_mail_fixture(("Linking", USAGE), kwargs)


def config(provider="openai", names=NAMES):
    return json.dumps({LABEL: dict(provider=provider, keys=names)})


class ModelPool(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.dict(os.environ, dict(zip(NAMES, VALUES)), AGENT_MODEL_POOLS=config()))
        directory = operator_directory(self)
        self.fleet = cloud.Fleet(directory, b"a"*32)
        # Fixed identities and request IDs make the distribution check reproducible.
        with patch.object(agent_store, "uuid4", side_effect=[UUID(int=i) for i in (1, 2, 3)]):
            self.a, self.b, self.c = (Agent.create(self.fleet.slot(s), s.title(), actor=s)
                                      for s in ("alpha", "bravo", "charlie"))

    def grant(self, agent, route=MODEL, **changes):
        return cloud.grant_pool(agent, LABEL, route, **dict(LIMITS, **changes))

    def invoke(self, agent, request="test", route=MODEL, **options):
        return ai.infer(agent.path, agent.actor, PROMPT, request_id=request, objective="build",
                        route=route, now=1800000000, **options)

    def clean(self, data):
        for word in (LABEL, "AGENT_MODEL_POOLS", *NAMES, *VALUES):
            self.assertNotIn(word, str(data))

    def test_sealed_key_replacement_retires_all_old_route_grants_not_receipts(self):
        a=self.a
        first,second="synthetic-personal-key-A","synthetic-personal-key-B"
        unrelated="openai:unrelated"
        for route in (MODEL,OTHER):
            cloud.grant_model(a,"sealed",route,value=first,private=True,**LIMITS)
        cloud.grant_model(a,"independent",unrelated,value=first+"-separate",private=True,**LIMITS)
        # The exact same bytes are a no-op. The second route remains granted.
        cloud.put_secret(a,"sealed","openai",first,replace=True)
        def rotate(*args,**kwargs):
            cloud.grant_model(a,"sealed",MODEL,value=second,replace=True,private=True,**LIMITS)
            return "Linking",USAGE
        with patch.object(agent_models,"complete",side_effect=rotate) as sent:
            receipt=self.invoke(a,"original",route=OTHER)
        self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",7))
        sent.assert_called_once()
        cloud.grant_model(a,"sealed",MODEL,value=first,replace=True,private=True,**LIMITS)
        cold=Agent(a.path)
        with patch.object(agent_models,"complete",return_value=("Linking",USAGE)) as sent:
            self.assertEqual(self.invoke(cold,"original",route=OTHER),receipt)
            self.assertEqual(self.invoke(cold,"unapproved",route=OTHER)["state"],"held")
            sent.assert_not_called()
            self.assertEqual(self.invoke(cold,"approved",route=MODEL)["state"],"completed")
            self.assertEqual(self.invoke(cold,"unrelated",route=unrelated)["state"],"completed")
            cloud.grant_model(cold,"sealed",OTHER,private=True,**LIMITS)
            self.assertEqual(self.invoke(cold,"reapproved",route=OTHER)["state"],"completed")
            self.assertEqual(sent.call_count,3)

    def test_three_keys_shared_by_two_slots_with_separate_limits_and_cold_replay(self):
        for worker in (self.a, self.b):
            self.clean(self.grant(worker))
        with patch.object(agent_models, "complete", side_effect=answer) as call:
            self.assertEqual(self.invoke(self.c)["state"], "held")
            for worker in (self.a, self.b):
                cold = Agent(worker.path)
                sent = call.call_count
                for i in range(LIMITS["calls"]):
                    receipt = self.invoke(worker, f"run-{i}")
                    self.assertEqual(receipt["state"], "completed")
                    self.assertEqual(self.invoke(cold, f"run-{i}"), receipt)
                    self.clean(receipt)
                self.assertEqual(call.call_count - sent, 8)
                self.assertEqual({c.kwargs["key"] for c in call.call_args_list[sent:]}, set(VALUES))
                self.grant(worker, OTHER)
                self.assertEqual(self.invoke(cold, "extra", OTHER)["state"], "held")
                with cold.store() as db:
                    totals = client_expenses.summary(db, "build")
                    self.assertEqual((totals["attempts"], totals["reported_micros"]), (8, 56))
                    self.clean(db.serialize())
                self.clean(cold.inspect())
            self.assertEqual(call.call_count, 16)
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive"
            self.a.export(archive)
            self.clean(archive.read_bytes())
            copy = Agent.restore(self.fleet.slot("copy"), archive)
            self.assertEqual(len(copy.inspect()["models"]), 2)

    def test_real_decision_selects_another_granted_model_without_credential_options(self):
        for route in (MODEL, OTHER):
            self.grant(self.a, route, private=True)
        self.a.prefer(MODEL)
        goal=self.a.goal(PROMPT, text="Linking failed.")
        with patch.object(client_provider, "HTTPSConnection") as wire:
            client = wire.return_value
            client.getresponse.return_value = http.reply(http.response(output=[
                dict(type="message",role="assistant",status="completed",
                     content=[dict(type="output_text",text="Linking")]),
                dict(type="function_call",status="completed",call_id="choose-model",name="prefer_next_model",
                     arguments=json.dumps(dict(route_effort=OTHER+"/low")))]))
            self.assertEqual(self.fleet.tick(["alpha"], decide=True), {"alpha": "completed"})
            wire.assert_called_once_with("api.openai.com", timeout=90)
            client.request.assert_called_once()
            sent = client.request.call_args.kwargs
            self.clean(sent["body"])
            self.assertIn(sent["headers"]["Authorization"], ["Bearer " + k for k in VALUES])
            body=json.loads(sent["body"])
            self.assertNotIn("text",body)  # Normal text plus an actual optional preference operation.
            offer,=[tool for tool in body["tools"] if tool["name"]=="prefer_next_model"]
            self.assertEqual(offer["parameters"],dict(type="object",properties={"route_effort":dict(type="string")},
                             required=["route_effort"],additionalProperties=False))
            options=offer["description"].partition("future inference on this objective: ")[2].partition(". Your ordinary text")[0]
            self.assertEqual(set(options.split(", ")),{MODEL+"/low",OTHER+"/low"})
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT result FROM goals WHERE id=?",(goal,)).fetchone()[0],"Linking")
        cold = Agent(self.a.path)
        with patch.object(agent_models, "complete", side_effect=answer):
            result = cold.run(goal=cold.goal(PROMPT, text="Linking failed again."))
        self.assertEqual(result["receipt"]["route"], OTHER)
        self.assertFalse(cold.contacts())
        self.clean(cold.inspect())

    def test_rate_limit_and_lost_reply_never_try_another_key(self):
        for worker in (self.a, self.b):
            self.grant(worker)
        for worker, failure in ((self.a, http.reply({"error": {"code": "rate_limit_exceeded"}}, 429)),
                                (self.b, TimeoutError(VALUES[1]))):
            with patch.object(client_provider, "HTTPSConnection") as wire:
                client = wire.return_value
                client.getresponse.side_effect = [failure]
                original = self.invoke(worker)
                self.assertEqual(original["state"], "unknown")
                self.clean(original)
                self.grant(worker, OTHER)
                self.assertEqual(self.invoke(Agent(worker.path)), original)
                self.assertEqual(self.invoke(worker, "fresh", OTHER)["state"], "held")
                client.request.assert_called_once()
                with worker.store() as db:
                    self.assertEqual(client_expenses.summary(db, "build")["attempts"], 1)

    def test_no_new_privileges_no_leak_on_reply_and_no_budget_reset(self):
        self.grant(self.a, budget_micros=8)
        with patch.object(agent_models, "complete", return_value=("No", USAGE)) as send:
            for opts in (dict(context="private"), dict(tools=["parser"]), dict(delegate=True),
                         dict(effort="high"), dict(allow_external=False)):
                self.assertEqual(self.invoke(self.a, **opts)["state"], "held")
            send.assert_not_called()
            # Deliberately return a different pool member in the synthetic answer.
            send.side_effect = lambda *a, key, **kw: (VALUES[(VALUES.index(key)+1) % 3], USAGE)
            failed = self.invoke(self.a)
            self.assertEqual((failed["state"], failed["text"], failed["cost_micros"]), ("failed", "", 7))
            self.assertTrue(cloud.forget_pool(self.a, LABEL))
            self.grant(self.a, budget_micros=8)
            self.assertEqual(self.invoke(self.a, "after")["state"], "held")
            send.assert_called_once()
            with self.a.store() as db:
                self.clean(db.serialize())

    def test_sibling_worker_sees_one_reservation_before_dispatch_finishes(self):
        self.grant(self.a)
        waiting, finish = Event(), Event()

        def wait_for_receipt(*args, **kwargs):
            waiting.set()
            if not finish.wait(5):
                raise TimeoutError
            return "Linking", USAGE

        with patch.object(agent_models, "complete", side_effect=wait_for_receipt) as send, ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.invoke, self.a)
            try:
                self.assertTrue(waiting.wait(5))
                sibling = Agent(self.a.path)
                prior = self.invoke(sibling)
                self.assertEqual(prior["state"], "unknown")
                self.assertEqual(self.invoke(sibling, "other")["state"], "held")
            finally:
                finish.set()
            final = pending.result()
            self.assertEqual((final["state"], final["usage_ref"]), ("completed", prior["usage_ref"]))
            self.assertEqual(self.invoke(sibling), final)
            send.assert_called_once()

    def test_provider_and_model_remain_bound_to_the_grant(self):
        route = "anthropic:claude-sonnet-5-5"
        with patch.dict(os.environ, AGENT_MODEL_POOLS=config("anthropic")):
            with self.assertRaises(ValueError):
                self.grant(self.a, MODEL)
            self.grant(self.a, route)
            with patch.object(agent_models, "HTTPSConnection") as wire:
                client = wire.return_value
                client.getresponse.return_value = http.reply(dict(type="message", role="assistant",
                    model="claude-sonnet-5-5", stop_reason="end_turn", content=[dict(type="text", text="Linking")],
                    usage=dict(input_tokens=18, output_tokens=2)))
                self.assertEqual(self.invoke(self.a, route=route)["text"], "Linking")
                self.assertEqual(wire.call_args.args, ("api.anthropic.com",))
                self.assertEqual(client.request.call_args.args, ("POST", "/v1/messages"))
                self.clean(client.request.call_args.kwargs["body"])
        with patch.object(agent_models, "complete") as send:
            self.assertEqual(self.invoke(self.a, "fresh", route)["state"], "held")
            send.assert_not_called()

    def test_change_before_or_during_call_retains_one_charged_receipt(self):
        self.grant(self.a)
        def rotate(db):
            os.environ[NAMES[0]] += "-changed"
        with patch.object(agent_models, "complete") as send:
            self.assertEqual(self.invoke(self.a, before_send=rotate)["state"], "held")
            self.assertEqual(self.invoke(self.a)["state"], "held")
            send.assert_not_called()
        self.grant(self.a)
        def unlink(*args, **kw):
            cloud.forget_pool(Agent(self.a.path), LABEL)
            return "Discarded output", USAGE
        with patch.object(agent_models, "complete", side_effect=unlink) as send:
            receipt = self.invoke(self.a)
            self.assertEqual((receipt["state"], receipt["text"], receipt["cost_micros"]), ("failed", "", 7))
            self.assertEqual(self.invoke(Agent(self.a.path)), receipt)
            send.assert_called_once()

    def test_incomplete_or_rebound_pool_fails_closed(self):
        self.grant(self.a)
        for changed in ({NAMES[0]: ""}, {NAMES[1]: VALUES[0]}, {NAMES[2]: "bad value"},
                        {"AGENT_MODEL_POOLS": "not JSON"}, {"AGENT_MODEL_POOLS": config("anthropic")},
                        {"AGENT_MODEL_POOLS": config(names=NAMES[:2])},
                        {"AGENT_MODEL_POOLS": config(names=[*NAMES, "AGENT_KEY"])}):
            with patch.dict(os.environ, changed), patch.object(agent_models, "complete") as send:
                self.assertEqual(self.invoke(self.a)["state"], "held")
                send.assert_not_called()
        for route in ("local:extractive", "llama:local", "anthropic:claude-sonnet-5-5"):
            with self.assertRaises(ValueError):
                self.grant(self.a, route)
        with TemporaryDirectory() as tmp:
            local = Agent.create(Path(tmp) / "local", "Local")
            with self.assertRaises(ValueError):
                self.grant(local)

    def cli(self, *args, status=0):
        stream = StringIO()
        with patch.object(cloud, "deployment", return_value=nullcontext(self.fleet)), \
                redirect_stdout(stream), redirect_stderr(stream):
            code = agent_cli.main(Agent, ["--cloud", "alpha", *args])
        self.clean(stream.getvalue())
        self.assertEqual(code, status, stream.getvalue())
        return json.loads(stream.getvalue())

    def test_cli_repricing_preserves_disabled_peer_replies_until_explicit_reset(self):
        cloud.grant_model(self.a, "mail", MODEL, value=VALUES[0], private=True, **LIMITS)
        args = ("grant-model", MODEL, "--private", "--calls", "2", "--budget-micros", "10000")
        with patch.object(agent_models, "complete", return_value=("Checked.", USAGE)) as send:
            for rate, flags in (("5", ("--peer-calls", "0")), ("6", ("--peer-calls", "0")), ("7", ())):
                result = self.cli(*args, "--label", "mail", "--input-rate", rate, "--output-rate", rate, *flags)
                cold = Agent(self.a.path)
                grant = next(g for g in cold.inspect()["models"] if g["route"] == MODEL)
                self.assertEqual(grant["peer_calls"], 0)
                self.assertEqual(self.invoke(cold, "pending", context="private", peer_reply=True)["state"], "held")
            self.assertEqual(result["peer_calls"], 0)
            send.assert_not_called()
            result = self.cli(*args, "--label", "mail", "--input-rate", "7", "--output-rate", "7",
                              "--peer-calls", "ordinary")
            self.assertIsNone(result["peer_calls"])
            self.assertEqual(self.invoke(cold, "pending", context="private", peer_reply=True)["state"], "completed")
            send.assert_called_once()

    def test_cli_repricing_keeps_the_payer_window_until_an_explicit_switch(self):
        args = ("grant-model", MODEL, "--pool", LABEL, "--private", "--calls", "2",
                "--budget-micros", "10000", "--output-rate", "5")
        def reply(request):
            return self.invoke(Agent(self.a.path), request, context="private", peer_reply=True)["state"]

        with patch.object(agent_models, "complete", return_value=("Checked.", USAGE)) as send:
            self.cli(*args, "--payer", "build", "--peer-calls", "1", "--input-rate", "5")
            self.assertEqual(reply("one"), "completed")
            renewal = self.cli(*args, "--input-rate", "7")
            self.assertEqual(renewal["payer"], "build")
            self.assertFalse(renewal["peer_budget_fixed"])
            self.assertEqual(reply("two"), "held")
            self.cli(*args, "--payer", "self", "--input-rate", "7")
            self.assertEqual(reply("two"), "completed")
            self.cli(*args, "--payer", "build", "--input-rate", "7")
            self.assertEqual(reply("three"), "held")
            self.assertEqual(send.call_count, 2)

    def test_peer_status_follows_pause_renewal_and_the_shared_payer_window(self):
        now = 1800000000
        self.enterContext(patch("studio.agent_local.now", return_value=now))
        self.grant(self.a, private=True, calls=2)
        self.grant(self.a, OTHER, private=True, calls=2, peer_calls=1)
        self.grant(self.a, "openai:off", private=True, peer_calls=0)
        self.grant(self.a, "openai:public")

        def status():
            models = Agent(self.a.path).inspect()["models"]
            self.clean(models)
            return {g["route"]: g["peer_replies"] for g in models if "peer_replies" in g}

        with patch.object(agent_models, "complete", return_value=("Checked.", USAGE)) as send:
            ready = status()
            self.assertEqual(set(ready), {MODEL, OTHER, "openai:off"})
            self.assertIn("ordinary", ready[MODEL])
            self.assertIn("approved", ready[OTHER])
            self.assertIn("off", ready["openai:off"])
            self.cli("pause")
            paused = status()
            self.assertIn("paused", paused[MODEL])
            self.assertEqual(paused[MODEL], paused[OTHER])
            self.assertEqual(paused["openai:off"], ready["openai:off"])
            self.cli("resume")
            self.assertEqual(status(), ready)
            with patch.dict(os.environ, AGENT_MODEL_POOLS=""):
                unavailable = status()
                self.assertIn("Check", unavailable[MODEL])
                self.assertEqual(unavailable[MODEL], unavailable[OTHER])
            send.assert_not_called()
            self.assertEqual(self.invoke(self.a, "peer", context="private", peer_reply=True)["state"], "completed")
            self.grant(self.a, OTHER, private=True, calls=2, input_rate=5)
            with patch.object(ai, "_window", wraps=ai._window) as windows:
                first = status()
                self.assertEqual(windows.call_count, 2)
            self.assertEqual(first[MODEL], ready[MODEL])
            self.assertIn("reserved", first[OTHER])
            self.assertEqual(self.invoke(self.a, "peer2", OTHER, context="private", peer_reply=True)["state"], "held")
            send.assert_called_once()
            self.assertEqual(self.invoke(self.a, "owner", context="private")["state"], "completed")
            self.assertIn("exhausted", status()[MODEL])
            with patch("studio.agent_local.now", return_value=now + 86401):
                self.assertEqual(status(), ready)
            self.assertEqual(send.call_count, 2)

    def test_peer_status_prioritizes_unsettled_usage_then_reports_spend_exhaustion(self):
        now = 1800000000
        self.enterContext(patch("studio.agent_local.now", return_value=now))
        self.grant(self.a, private=True, budget_micros=20)
        self.grant(self.a, OTHER, private=True, calls=2, peer_calls=1)
        self.grant(self.a, "openai:separate", private=True, payer="other", provider_managed=True,
                   calls=None, budget_micros=None)

        def status():
            return {g["route"]: g["peer_replies"] for g in Agent(self.a.path).inspect()["models"]
                    if "peer_replies" in g}

        with patch.object(agent_models, "complete", side_effect=TimeoutError("lost")) as send:
            self.assertEqual(self.invoke(self.a, "lost", context="private", peer_reply=True)["state"], "unknown")
            self.assertEqual(self.invoke(self.a, "waiting", context="private", peer_reply=True)["state"], "held")
            waiting = status()
            self.assertIn("Reconcile", waiting[MODEL])
            self.assertEqual(waiting[MODEL], waiting[OTHER])
            self.assertIn("ordinary", waiting["openai:separate"])
            with self.a.store(write=True) as db:
                ai.reconcile(db, self.a.actor, "lost", now=now, evidence="bill", spent_micros=20)
            settled = status()
            self.assertIn("exhausted", settled[MODEL])
            self.assertIn("reserved", settled[OTHER])
            self.assertEqual(self.invoke(self.a, "waiting", context="private", peer_reply=True)["state"], "held")
            self.grant(self.a, private=True, budget_micros=100)
            self.assertIn("ordinary", status()[MODEL])
            send.assert_called_once()

    def test_pool_cli_updates_peer_terms_independently(self):
        args = ("grant-model", MODEL, "--pool", LABEL, "--private", "--calls", "4",
                "--input-rate", "5", "--output-rate", "5", "--budget-micros", "10000")
        def terms(*flags):
            result = self.cli(*args, *flags)
            return result["peer_calls"], result["peer_budget_micros"]
        self.assertEqual(terms(), (None, None))
        self.assertEqual(terms("--peer-calls", "2", "--peer-budget-micros", "400"), (2, 400))
        self.assertEqual(terms("--peer-calls", "1"), (1, 400))
        inspected = next(g for g in Agent(self.a.path).inspect()["models"] if g["route"] == MODEL)
        self.assertTrue(inspected["peer_budget_fixed"])
        self.assertEqual(terms("--peer-budget-micros", "200"), (1, 200))
        self.assertEqual(terms(), (1, 200))
        self.assertEqual(terms("--peer-budget-micros", "auto"), (1, 2500))
        self.assertEqual(terms("--peer-calls", "0"), (0, 2500))
        self.assertEqual(terms("--peer-calls", "2"), (2, 2500))
        self.assertEqual(terms("--peer-calls", "ordinary"), (None, None))

    def test_sealed_rotation_keeps_peer_policy_only_on_the_renewed_route(self):
        for route in (MODEL, OTHER):
            cloud.grant_model(self.a, "mail", route, value=VALUES[0], private=True, peer_calls=1,
                              peer_budget_micros=500, **LIMITS)
        def rotate(budget):
            return cloud.grant_model(self.a, "mail", MODEL, value=VALUES[1], replace=True, private=True,
                                     **dict(LIMITS, budget_micros=budget))
        with self.assertRaisesRegex(ValueError, "peer spend"):
            rotate(500)
        with self.a.store() as db:
            self.assertEqual({g["route"] for g in ai.discover(db, self.a.actor)
                              if g["available"] and g["input_rate"]}, {MODEL, OTHER})
        self.assertEqual(rotate(2000)["peer_budget_micros"], 500)
        with self.a.store() as db:
            self.assertEqual([(g["route"], g["peer_calls"]) for g in ai.discover(db, self.a.actor)
                              if g["input_rate"]], [(MODEL, 1)])

    def test_cli_pause_and_unlink_keep_other_slot_and_single_connection(self):
        args = ("grant-model", MODEL, "--pool", LABEL, "--private", "--calls", "8",
                "--budget-micros", "5000", "--input-rate", "2", "--output-rate", "4")
        self.assertTrue(self.cli(*args)["pooled"])
        self.cli(*args, "--stdin", status=2)
        self.cli(*args, "--replace", status=2)
        self.grant(self.b)
        single = "a-simulated-single-credential"
        cloud.grant_model(self.a, LABEL, OTHER, value=single, **LIMITS)
        self.cli("prefer", MODEL)
        self.a.goal(PROMPT)
        with patch.object(agent_models, "complete", side_effect=answer) as send:
            self.cli("pause")
            self.assertEqual(self.fleet.tick(["alpha"]), {"alpha": "paused"})
            send.assert_not_called()
            self.cli("resume")
            self.assertEqual(self.fleet.tick(["alpha"]), {"alpha": "completed"})
            self.assertIn(send.call_args.kwargs["key"], VALUES)
            with patch.dict(os.environ, AGENT_MODEL_POOLS=""):
                self.assertTrue(self.cli("forget-pool", LABEL)["removed"])
                self.assertFalse(self.cli("forget-pool", LABEL)["removed"])
            self.assertEqual(self.invoke(self.a)["state"], "held")
            self.assertEqual(self.invoke(self.b)["state"], "completed")
            self.assertEqual(self.invoke(self.a, route=OTHER)["state"], "completed")
            self.assertEqual(send.call_args.kwargs["key"], single)

    def test_signed_studio_reply_contains_only_the_selected_answer(self):
        from tests.peer_workspace import peer_workspace
        with peer_workspace() as w:
            self.grant(w.reopen(0), private=True)
            with w.db() as db:
                version = org_store.settings(db)["version"]
            organization.act(w.service.swarm, dict(action="message", request_id="ask", version=version,
                             member_id=w.members[0], body=PROMPT), now=w.now)
            packets = []
            def transport(packet):
                packets.append(packet)
                return w.transport(packet)
            with patch.object(agent_models, "complete", side_effect=answer):
                result = agent_arrival_mail.run_one(w.reopen(0), transport, route=MODEL)
            self.assertEqual(result["state"], "delivered")
            self.clean(packets)
            self.assertEqual(packets[-1]["data"]["body"], "Linking")
            self.assertEqual(set(packets[-1]["data"]), {"source", "event", "body"})
