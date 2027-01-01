"""Independent project grants on the real encrypted-slot and provider paths, with no network."""
import base64
import errno
from io import BytesIO, TextIOWrapper
import json
import os
from pathlib import Path
import ssl
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_account_file as files, agent_models, agent_parallel, agent_model_pool as pools
from studio import agent_inference as ai, agent_cloud as cloud, client_provider, client_expenses
from studio.agent import Agent
from tests import test_agent_model_pool as fixture
from tests.provider_fixtures import reply, response


NAMES = fixture.NAMES + ["PERSONAL_FIXTURE_3"]
KEYS = fixture.VALUES + ["simulated-provider-value-3"]
MODEL, OTHER = fixture.MODEL, fixture.OTHER
NOW = 1800000000
USAGE = dict(input_tokens=21, output_tokens=5, cost_micros=7)
BUSY = dict(error=dict(code="server_is_overloaded", type="service_unavailable_error"))


def success():
    result = response(usage=USAGE)
    result["output"][-1]["content"][0]["text"] = "Linking"
    return reply(result)


def config(**settings):
    return json.dumps({fixture.LABEL: dict(provider="openai", **settings)})


class Accounts(TestCase):
    def setUp(self):
        self.f = fixture.ModelPool()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.a, self.b, self.c = self.f.a, self.f.b, self.f.c
        self.enterContext(patch.dict(os.environ, dict(zip(NAMES, KEYS)),
                                     AGENT_MODEL_POOLS=config(accounts=NAMES)))
        self.client = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value
        self.choose = self.enterContext(patch.object(pools.secrets, "choice", side_effect=lambda items: items[0]))

    def send(self, ident="dispatch", actor=None, **kw):
        return self.f.invoke(actor or self.a, ident, **kw)

    def clean(self, data):
        self.f.clean(data)
        self.assertNotIn(KEYS[3], str(data))
        self.assertNotIn(NAMES[3], str(data))

    def auth(self):
        return [c.kwargs["headers"]["Authorization"] for c in self.client.request.call_args_list]

    def test_random_per_logical_request_different_slots_and_models(self):
        for a in self.a, self.b:
            self.f.grant(a)
            self.f.grant(a, OTHER)
        self.choose.side_effect = KEYS[::-1]
        self.client.getresponse.side_effect = [success() for _ in KEYS]
        for a in self.a, self.b:
            for route in MODEL, OTHER:
                result = self.send(route, a, route=route)
                self.assertEqual(result["state"], "completed")
                self.assertEqual(self.send(route, Agent(a.path), route=route), result)
                self.clean(result)
        self.assertEqual(self.auth(), ["Bearer "+k for k in KEYS[::-1]])
        self.assertEqual(self.send(actor=self.c)["state"], "held")
        for call in self.choose.call_args_list:
            self.assertEqual(tuple(call.args[0]), tuple(KEYS))
        self.assertEqual(self.choose.call_count, 4)

    def test_refusal_rechecks_then_one_charge_two_attempts_no_replay(self):
        self.f.grant(self.a, calls=2)
        self.f.grant(self.a, OTHER, calls=2)
        self.client.getresponse.side_effect = [reply(BUSY, 503), success()]
        guard = Mock(return_value=True)
        answer = self.send(before_send=guard)
        self.assertEqual((answer["state"], answer["cost_micros"], answer["dispatches"]), ("completed", 7, 2))
        self.assertEqual(guard.call_count, 4)  # Each reservation and each connected POST.
        self.assertEqual(self.auth(), ["Bearer "+k for k in KEYS[:2]])
        one, two = self.client.request.call_args_list
        self.assertEqual(one.kwargs["body"], two.kwargs["body"])
        self.clean(one.kwargs["body"])
        self.assertEqual(self.send(actor=Agent(self.a.path)), answer)
        self.assertEqual(self.send("fresh", route=OTHER)["state"], "held")
        with self.a.store() as db:
            self.assertEqual(tuple(ai._window(db, "builds", NOW)), (2, 7, 0))
            stat, = ai.request_measurements(db, self.a.actor, "build")
            self.assertEqual((stat["attempts"], stat["completed"], stat["failed"]), (2, 1, 1))
            self.assertEqual(client_expenses.summary(db, "build")["reported_micros"], 7)
            self.clean(db.serialize())
        with TemporaryDirectory() as tmp:
            export = Path(tmp) / "archive"
            self.a.export(export)
            self.clean(export.read_bytes())
            self.assertNotIn(b"agent_account_sends", export.read_bytes())
            copy = Agent.restore(self.f.fleet.slot("copy"), export)
            self.f.grant(copy, calls=2)
            self.assertEqual(self.send("restored", copy)["state"], "held")
        self.assertEqual(self.client.request.call_count, 2)

    def test_explicit_grant_is_required_when_upgrading_a_same_account_pool(self):
        os.environ["AGENT_MODEL_POOLS"] = config(keys=NAMES)
        self.f.grant(self.a)
        self.f.grant(self.b)
        self.client.getresponse.side_effect = [reply(BUSY, 503), success()]
        self.assertEqual(self.send()["state"], "unknown")
        os.environ["AGENT_MODEL_POOLS"] = config(accounts=NAMES)
        self.assertEqual(self.send(actor=self.b)["state"], "held")
        self.f.grant(self.b)
        self.assertEqual(self.send(actor=self.b)["state"], "completed")
        self.assertEqual(self.client.request.call_count, 2)
        self.assertEqual(self.choose.call_count, 1)

    def test_repeated_refusal_or_one_project_never_walks_the_pool(self):
        self.f.grant(self.a)
        self.client.getresponse.side_effect = [reply(BUSY, 503) for _ in range(3)]
        result = self.send()
        self.assertEqual((result["state"], result["dispatches"], result["cost_micros"]), ("failed", 2, 0))
        os.environ["AGENT_MODEL_POOLS"] = config(accounts=NAMES[:1])
        self.f.grant(self.b)
        result = self.send(actor=self.b)
        self.assertEqual((result["state"], result["dispatches"], result["cost_micros"]), ("failed", 1, 0))
        self.assertEqual(self.client.request.call_count, 3)

    def test_last_call_is_an_attempt_limit(self):
        self.f.grant(self.a, calls=1)
        self.client.getresponse.side_effect = [reply(BUSY, 503)]
        self.assertEqual(self.send()["state"], "failed")
        self.assertEqual(self.send("next")["state"], "held")
        self.client.request.assert_called_once()

    def test_another_payer_can_cool_the_whole_pool_during_retry_after(self):
        self.f.grant(self.a)
        self.f.grant(self.a, OTHER, payer="review")
        self.client.getresponse.side_effect = [
            reply(BUSY, 503, **{"Retry-After":"2"}),
            reply(dict(error=dict(code="rate_limit_exceeded")), 429, **{"Retry-After":"45"}), success()]
        with patch.object(ai.time, "sleep", side_effect=lambda _: self.send("throttled", route=OTHER)):
            result = self.send()
        self.assertEqual((result["state"], result["dispatches"], result["cost_micros"]), ("failed", 1, 0))
        self.assertEqual(self.send("fresh")["state"], "held")
        self.assertEqual(self.client.request.call_count, 2)

    def test_no_network_route_before_post_leaves_no_unknown_charge(self):
        self.f.grant(self.a)
        self.client.connect.side_effect = [OSError(errno.EHOSTUNREACH, "down"),
                                           OSError(errno.ENETUNREACH, "down"), None]
        self.client.getresponse.return_value = success()
        result = self.send()
        self.assertEqual((result["state"], result["dispatches"], result["cost_micros"]), ("failed", 2, 0))
        self.client.request.assert_not_called()
        self.assertEqual(self.send("fresh", Agent(self.a.path))["state"], "completed")

    def test_connect_failure_before_request_can_switch_but_tls_verification_cannot(self):
        self.f.grant(self.a)
        self.client.connect.side_effect = [ConnectionRefusedError(), None, ssl.SSLCertVerificationError()]
        self.client.getresponse.side_effect = [success()]
        first, second = self.send(), self.send("tls")
        self.assertEqual((first["dispatches"], first["state"]), (2, "completed"))
        self.assertEqual((second["dispatches"], second["state"]), (1, "failed"))
        self.assertEqual(self.auth(), ["Bearer "+KEYS[1]])

    def test_unknown_second_response_cannot_be_dispatched_again(self):
        self.f.grant(self.a)
        self.client.getresponse.side_effect = [reply(BUSY, 503), TimeoutError(KEYS[2])]
        first = self.send()
        self.assertEqual((first["state"], first["dispatches"], first["cost_micros"]), ("unknown", 2, None))
        self.assertEqual(self.send(actor=Agent(self.a.path)), first)
        self.assertEqual(self.send("other")["state"], "held")
        self.clean(first)
        with self.a.store(write=True) as db:
            self.assertEqual(tuple(ai._window(db, "builds", NOW))[::2], (2, 1))
            ai.reconcile(db, self.a.actor, "dispatch", now=NOW+1, evidence="statement", spent_micros=11)
        self.assertEqual(self.send()["cost_micros"], 11)
        self.assertEqual(self.client.request.call_count, 2)

    def test_manual_settlement_wins_during_either_transport(self):
        def settle(agent):
            with agent.store(write=True) as db:
                ai.reconcile(db, agent.actor, "dispatch", now=NOW+1, evidence="final", spent_micros=0)
            return reply(BUSY, 503) if agent == self.a else success()
        self.f.grant(self.a)
        self.client.getresponse.side_effect = lambda: settle(self.a)
        self.assertEqual(self.send()["state"], "failed")
        self.client.request.assert_called_once()
        self.f.grant(self.b)
        self.client.getresponse.side_effect = lambda: (reply(BUSY, 503) if self.client.request.call_count == 2
                                                       else settle(self.b))
        result = self.send(actor=self.b)
        self.assertEqual((result["state"], result["cost_micros"], result["dispatches"]), ("failed", 0, 2))
        self.assertEqual(self.client.request.call_count, 3)

    def test_revoke_regrant_pause_resume_or_swap_in_flight(self):
        for action in ("revoke", "renew", "pause", "rotate"):
            with self.subTest(action=action):
                self.f.grant(self.a)
                def withdraw():
                    if action == "pause":
                        self.a.pause()
                        self.a.resume()
                    elif action == "rotate":
                        os.environ[NAMES[-1]] += "-different"
                    elif action == "renew":
                        self.f.grant(self.a)
                    else:
                        cloud.forget_pool(self.a, fixture.LABEL)
                    return reply(BUSY, 503)
                self.client.getresponse.side_effect = withdraw
                before = self.client.request.call_count
                result = self.send(action)
                self.assertEqual((result["state"], result["cost_micros"]), ("failed", 0))
                self.assertEqual(self.client.request.call_count, before+1)

    def test_retired_grant_after_connect_never_posts_or_selects_another_account(self):
        self.f.grant(self.a)
        def withdrawn():
            with self.a.store(write=True) as db:
                ai.revoke(db,self.a.actor,MODEL)
        self.client.connect.side_effect=withdrawn
        result=self.send("retired-connected")
        self.assertEqual((result["state"],result["cost_micros"],result["dispatches"]),("failed",0,1))
        self.assertEqual(result["reason"],"Authorization changed before dispatch.")
        self.client.request.assert_not_called()
        self.client.getresponse.assert_not_called()
        self.client.connect.assert_called_once()
        self.assertEqual(self.send("retired-connected"),result)

    def test_retired_grant_during_alternate_connect_never_posts_second_request(self):
        self.f.grant(self.a)
        def connected():
            if self.client.connect.call_count==2:
                with self.a.store(write=True) as db:
                    ai.revoke(db,self.a.actor,MODEL)
        self.client.connect.side_effect=connected
        self.client.getresponse.side_effect=[reply(BUSY,503),success()]
        result=self.send("retired-alternate")
        self.assertEqual((result["state"],result["cost_micros"],result["dispatches"]),("failed",0,2))
        self.assertEqual(result["reason"],"Authorization changed before dispatch.")
        self.client.request.assert_called_once()
        self.client.getresponse.assert_called_once()
        self.assertEqual(self.client.connect.call_count,2)
        self.assertEqual(self.send("retired-alternate"),result)

    def test_caller_cancels_before_alternate(self):
        self.f.grant(self.a)
        self.client.getresponse.side_effect = [reply(BUSY, 503), reply(BUSY, 503)]
        for i, cancel in enumerate((False, ValueError("cancelled"))):
            result = self.send("cancel-"+str(i), before_send=Mock(side_effect=[True, True, cancel]))
            self.assertEqual((result["state"], result["dispatches"]), ("failed", 1))
        self.assertEqual(self.client.request.call_count, 2)

    def test_same_and_unrelated_requests_during_both_transports(self):
        self.f.grant(self.a)
        states = []
        def observe():
            other = Agent(self.a.path)
            same = self.send(actor=other)
            states.append((same["state"], same["dispatches"], self.send("other", other)["state"]))
            return reply(BUSY, 503) if len(states) == 1 else success()
        self.client.getresponse.side_effect = observe
        self.assertEqual(self.send()["state"], "completed")
        self.assertEqual(states, [("unknown", 1, "held"), ("unknown", 2, "held")])
        self.assertEqual(self.client.request.call_count, 2)

    def test_reported_cost_does_not_remove_cooldown(self):
        self.f.grant(self.a)
        self.f.grant(self.a, OTHER, payer="other")
        self.client.getresponse.return_value = reply(dict(usage=USAGE, error=dict(
            code="rate_limit_exceeded", type="requests")), 429, **{"Retry-After":"35"})
        first = self.send()
        self.assertEqual((first["cost_micros"],first["dispatches"]), (7,1))
        self.assertEqual(self.send("different", route=OTHER)["state"], "held")
        self.client.request.assert_called_once()

    def test_pool_cooldown_is_visible_in_peer_status_across_payers(self):
        self.f.grant(self.a, private=True)
        self.f.grant(self.a, OTHER, private=True, payer="review", peer_calls=2)
        self.client.getresponse.return_value = reply(dict(usage=USAGE, error=dict(
            code="rate_limit_exceeded", type="requests")), 429, **{"Retry-After":"35"})
        self.send()
        with self.a.store() as db:
            def status(now):
                return [g["peer_replies"] for g in ai.inspect_grants(db, self.a.actor, now)
                        if "peer_replies" in g]
            with patch.object(pools, "cooling", wraps=pools.cooling) as check:
                waiting = status(NOW)
                check.assert_called_once()
            self.assertEqual(len(waiting), 2)
            self.assertTrue(all("cooldown" in reason for reason in waiting))
            self.assertTrue(all("cooldown" not in reason for reason in status(NOW + 60)))
        self.client.request.assert_called_once()

    def test_headers_block_a_sibling_before_the_lost_body_settles(self):
        self.f.grant(self.a)
        self.f.grant(self.a, OTHER, payer="review")
        seen = []
        def read(_):
            seen.append(self.send("sibling", Agent(self.a.path), route=OTHER)["state"])
            raise TimeoutError()
        incoming = reply({}, 429, **{"Retry-After":"55"})
        incoming.read = read
        self.client.getresponse.side_effect = [incoming, success()]
        self.assertEqual(self.send()["state"], "unknown")
        self.assertEqual(seen, ["held"])
        self.assertEqual(self.send("still", route=OTHER)["state"], "held")
        self.client.request.assert_called_once()

    def test_messages_throttle_also_applies_across_payers(self):
        os.environ["AGENT_MODEL_POOLS"] = json.dumps({
            fixture.LABEL: dict(provider="anthropic", accounts=NAMES)})
        one, two = "anthropic:claude-sonnet-4-6", "anthropic:claude-sonnet-5-5"
        self.f.grant(self.a, one)
        self.f.grant(self.a, two, payer="other")
        with patch.object(agent_models, "HTTPSConnection") as wire:
            client = wire.return_value
            client.getresponse.return_value = reply(dict(type="error", error=dict(
                type="rate_limit_error")), 429, **{"Retry-After":"35"})
            self.assertEqual(self.send(route=one)["cost_micros"], 0)
            self.assertEqual(self.send("different", route=two)["state"], "held")
            client.request.assert_called_once()

    def test_short_retry_after_observed_and_rate_limits_hold_all_models(self):
        self.f.grant(self.a)
        self.f.grant(self.a, OTHER)
        rate = reply(dict(error=dict(code="rate_limit_exceeded", type="tokens")), 429, **{"Retry-After": "55"})
        self.client.getresponse.side_effect = [reply(BUSY, 503, **{"Retry-After": "2"}), success(), rate, success()]
        with patch.object(ai.time, "sleep") as delay:
            self.assertEqual(self.send()["state"], "completed")
            delay.assert_called_once_with(2)
        limited = self.send("rate")
        self.assertEqual((limited["state"], limited["dispatches"], limited["cost_micros"]), ("failed", 1, 0))
        self.assertEqual(self.send("early", Agent(self.a.path), route=OTHER)["state"], "held")
        resumed = ai.infer(self.a.path, self.a.actor, fixture.PROMPT, request_id="later",
                           objective="build", route=OTHER, now=NOW+65)
        self.assertEqual(resumed["state"], "completed")
        self.assertEqual(self.client.request.call_count, 4)

    def test_ambiguous_billed_or_disallowed_never_switches(self):
        refusals = [TimeoutError(), reply(BUSY, 502), reply(BUSY, 503, **{"Retry-After":"12"}),
                    reply(BUSY, 503, **{"Retry-After":"bad"}),
                    reply(BUSY, 503, **{"x-ratelimit-remaining-requests":"0"}),
                    reply(dict(BUSY, usage=USAGE), 503), reply(dict(BUSY, usage={}), 503),
                    reply(dict(BUSY, output=[]), 503), reply({}, 503),
                    reply({"error":{"code":"insufficient_quota"}}, 429),
                    reply({"error":{"code":"invalid_api_key"}}, 401), reply({}, 403)]
        for i, error in enumerate(refusals):
            with self.subTest(number=i):
                actor = "member"+str(i)
                a = Agent.create(self.f.fleet.slot(actor), "Member", actor=actor)
                self.f.grant(a)
                self.client.getresponse.side_effect = [error, success()]
                result = self.send(actor=a)
                self.assertIn(result["state"], ("failed", "unknown"))
                self.assertEqual(result["dispatches"], 1)
                self.assertEqual(self.send(actor=Agent(a.path)), result)
                self.assertEqual(self.client.request.call_count, i+1)

    def test_known_refusal_on_parallel_answer_keeps_same_lease(self):
        self.f.grant(self.a, private=True)
        self.a.prefer(MODEL)
        self.a.goal(fixture.PROMPT, text="Linking failed.")
        self.client.getresponse.side_effect = [reply(BUSY, 503), success()]
        answer, = agent_parallel.choose(self.a, 2)
        self.assertEqual(answer.run(), "completed")
        self.assertEqual(self.auth(), ["Bearer "+k for k in KEYS[:2]])

    def test_parallel_recheck_retains_affordable_alternative(self):
        self.f.grant(self.a, private=True, output_rate=150, budget_micros=20)
        self.f.grant(self.a, OTHER, private=True, budget_micros=20)
        self.a.prefer(MODEL)
        self.a.goal(fixture.PROMPT, text="Linking failed.")
        self.client.getresponse.side_effect = [reply(BUSY, 503), success()]
        answer, = agent_parallel.choose(self.a, 2)
        self.assertEqual(answer.run(), "completed")
        self.assertEqual([json.loads(c.kwargs["body"])["model"] for c in self.client.request.call_args_list],
                         ["other","other"])

    def test_parallel_economy_does_not_penalize_its_own_pending_receipt(self):
        for index, a in enumerate((self.a, self.b)):
            self.f.grant(a, private=True)
            self.f.grant(a, OTHER, private=True, output_rate=8)
            a.prefer(MODEL, policy="economy")
            a.goal(fixture.PROMPT, text="Linking failed.")
            def initial():
                if index:
                    a.prefer(OTHER)
                self.client.getresponse.side_effect = [success()]
                return reply(BUSY, 503)
            self.client.getresponse.side_effect = initial
            answer, = agent_parallel.choose(a, 2)
            self.assertEqual(answer.run(), "failed" if index else "completed")
        self.assertEqual(self.client.request.call_count, 3)

    def test_decision_sees_relative_cost_not_credentials_and_keeps_model(self):
        self.f.grant(self.a, private=True)
        self.f.grant(self.a, OTHER, private=True, output_rate=10)
        self.a.prefer(MODEL)
        self.a.goal(fixture.PROMPT, text="Linking failed.")
        choice = response(usage=USAGE)
        choice["output"][-1]["content"][0]["text"] = "Linking"
        choice["output"].append(dict(type="function_call", name="prefer_next_model", call_id="change",
            arguments=json.dumps(dict(route_effort=OTHER+"/low")), status="completed"))
        self.client.getresponse.side_effect = [reply(BUSY, 503), reply(choice), success()]
        self.assertEqual(self.f.fleet.tick(["alpha"], decide=True), {"alpha":"completed"})
        first, alternate = [c.kwargs["body"] for c in self.client.request.call_args_list]
        self.assertEqual(first, alternate)
        self.clean(first)
        self.assertEqual(json.loads(json.loads(first)["input"])["price_rank"], {MODEL:1, OTHER:2})
        cold = Agent(self.a.path)
        self.assertEqual(cold.run(goal=cold.goal(fixture.PROMPT, text="Another build"))["receipt"]["route"], OTHER)
        self.assertEqual(self.client.request.call_count, 3)

    def test_sealed_list_roundtrip_wrong_root_tampering_and_rotation(self):
        root = base64.urlsafe_b64encode(b"x"*32).decode("ascii")
        os.environ["AGENT_KEY"] = root
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "accounts"
            raw = BytesIO()
            with patch("sys.stdin", TextIOWrapper(BytesIO("\n".join(KEYS).encode()))), patch(
                    "sys.stdout", Mock(buffer=raw, isatty=lambda: False)):
                self.assertEqual(files.seal(["openai"]), 0)
            self.clean(raw.getvalue())
            path.write_bytes(raw.getvalue())
            os.environ["AGENT_MODEL_POOLS"] = config(sealed=str(path))
            self.f.grant(self.a)
            self.client.getresponse.side_effect = [success()]
            self.assertEqual(self.send()["state"], "completed")
            with self.assertRaises(ValueError):
                files.load("anthropic", str(path))
            os.environ["AGENT_KEY"] = base64.urlsafe_b64encode(b"y"*32).decode()
            self.assertEqual(self.send("rotated")["state"], "held")
            os.environ["AGENT_KEY"] = root
            path.write_bytes(b"broken")
            self.assertEqual(self.send("tampered")["state"], "held")
            self.client.request.assert_called_once()

    def test_missing_duplicate_and_mixed_declarations_fail_closed(self):
        for settings in (dict(accounts=[]), dict(accounts=[NAMES[0]]*2),
                         dict(accounts=NAMES, keys=NAMES), dict(accounts=NAMES, sealed="missing"),
                         dict(accounts=["AGENT_KEY"]), dict(accounts=NAMES+["MISSING"]), dict(sealed="relative")):
            os.environ["AGENT_MODEL_POOLS"] = config(**settings)
            with self.assertRaises(ValueError):
                self.f.grant(self.a)
        self.client.request.assert_not_called()

    def test_first_receipt_counts_once_after_switching_to_a_group(self):
        os.environ["AGENT_MODEL_POOLS"] = config(keys=NAMES)
        self.f.grant(self.a, calls=3)
        self.client.getresponse.side_effect = [success(), reply(BUSY, 503), success()]
        first = self.send("first")
        self.assertEqual(first["dispatches"], 1)
        os.environ["AGENT_MODEL_POOLS"] = config(accounts=NAMES)
        self.f.grant(self.a, calls=3)
        self.assertEqual(self.send()["dispatches"], 2)
        self.assertEqual(self.send("extra")["state"], "held")
        self.assertEqual(self.send("first"), first)
