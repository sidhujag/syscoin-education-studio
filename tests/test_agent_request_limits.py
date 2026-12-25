"""Provider-managed billing on personal workers, with synthetic accounts and no network."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio import agent_cloud, agent_inference as ai, agent_models
from studio.agent import Agent
from tests import test_agent_operator_accounts as accounts
from tests.test_agent_inference import ANTHROPIC, PROMPT
from tests.test_agent_model_pool import LABEL, MODEL, OTHER
from tests.test_agent_operator_accounts import BUSY, NOW, reply, success


class RequestLimits(TestCase):
    def setUp(self):
        self.f = accounts.Accounts()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.agent, self.client = self.f.a, self.f.client

    def grant(self, route=MODEL, **changes):
        terms = dict(payer="builds", input_rate=4, output_rate=8, provider_managed=True)
        agent_cloud.grant_pool(self.agent, LABEL, route, **dict(terms, **changes))

    def choose(self, route=""):
        with self.agent.store() as db:
            return ai.choose(db, self.agent.actor, route=route, objective="build", input_bound=1000, now=NOW)

    def test_only_provider_managed_billing_can_omit_the_local_call_ceiling(self):
        local = agent_models.LOCAL[0]
        with self.agent.store(write=True) as db:
            actor = self.agent.actor
            ai.grant(db, actor, route=local)
            self.assertRaises(ValueError, ai.grant, db, actor, route=local, calls=None)
            self.assertRaises(ValueError, ai.grant, db, actor, route=local, provider_managed=True)
            ai.grant(db, actor, route=ANTHROPIC, provider_managed=True, key_env=accounts.NAMES[0],
                     input_rate=2, output_rate=5)
        self.grant(provider_managed=False, budget_micros=5000)
        self.grant(OTHER, calls=None)
        for invalid in (dict(provider_managed=False, budget_micros=5000, calls=None),
                        dict(provider_managed=1), dict(budget_micros=5000), dict(calls=False),
                        dict(calls=0), dict(calls=-1), dict(calls=10**12+1), dict(calls=1.5)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.grant(**invalid)
        with Agent(self.agent.path).store() as db:
            limits = {r["route"]:r["calls"] for r in ai.discover(db, actor)}
        self.assertEqual([limits[k] for k in (local, MODEL, OTHER, ANTHROPIC)], [1000,1000,None,None])
        self.client.request.assert_not_called()

    def test_recorded_limit_survives_reopen_and_regrant_keeps_all_attempts(self):
        self.grant(calls=1)
        self.client.getresponse.side_effect = [success(), success()]
        original = self.f.send()
        self.assertEqual(original["state"], "completed")
        self.agent = Agent(self.agent.path)
        self.assertEqual(self.f.send("fresh", self.agent)["state"], "held")
        self.grant()
        self.assertIsNone(self.choose(MODEL)["remaining_calls"])
        self.assertEqual(self.f.send(actor=self.agent), original)
        self.assertEqual(self.f.send("fresh", self.agent)["state"], "completed")
        self.grant(calls=2)
        self.assertFalse(self.choose(MODEL)["available"])
        self.assertEqual(self.client.request.call_count, 2)

    def test_decision_forecast_keeps_only_the_finite_last_call(self):
        self.grant(calls=1)
        self.grant(OTHER)
        choices = SimpleNamespace(preferences={r+"/low":(r,"low") for r in (MODEL,OTHER)})
        with self.agent.store() as db:
            prompt, _ = ai._forecast(db, self.agent.actor, "{}", "", {}, choices, "build", NOW, 1024)
        self.f.clean(prompt)
        packet = json.loads(prompt)
        self.assertEqual(packet["last_call_now"], [MODEL])
        self.assertEqual(packet["affordable_now"], {MODEL:1,OTHER:1})

    def test_uncapped_alternate_still_requires_a_definitive_unspent_refusal_and_authority(self):
        self.grant()
        self.client.getresponse.side_effect = [reply(BUSY,503), success(), reply(BUSY,503)]
        result = self.f.send()
        self.assertEqual((result["dispatches"],result["cost_micros"]), (2,7))
        self.assertEqual(self.f.send(actor=Agent(self.agent.path)), result)
        guard = Mock(side_effect=[True, True, False])  # First claim, connected POST, alternate claim.
        denied = self.f.send("new", before_send=guard)
        self.assertEqual((denied["state"],denied["dispatches"]), ("failed",1))
        self.assertEqual(guard.call_count, 3)
        self.assertEqual(self.client.request.call_count, 3)

    def test_mixed_routes_apply_the_tighter_ceiling_in_both_directions(self):
        self.client.getresponse.side_effect = [reply(BUSY,503), reply(BUSY,503)]
        for agent, first, second in ((self.f.a,1,None),(self.f.b,None,1)):
            self.agent = agent
            self.grant(calls=first)
            self.grant(OTHER,calls=second,input_rate=1,output_rate=1)
            self.agent.prefer(MODEL, policy="economy")
            selected = self.choose()
            self.assertEqual((selected["route"],selected["remaining_calls"]), (OTHER,1))
            result = self.f.send(actor=agent, route="")
            self.assertEqual((result["route"],result["dispatches"]), (OTHER,1))
            if first:
                self.assertFalse(self.choose()["available"])
        self.assertEqual(self.client.request.call_count, 2)

    def test_pinning_a_cheaper_model_cannot_remove_a_dollar_limit(self):
        self.grant(calls=3, provider_managed=False, budget_micros=500)
        self.grant(OTHER, calls=3, input_rate=1, output_rate=1)
        self.agent.prefer(MODEL, policy="economy")
        with self.agent.store() as db:
            for options in ({}, dict(input_bound=1000, for_decision=True)):
                choice = ai.choose(db, self.agent.actor, objective="build", now=NOW, **options)
                self.assertEqual(choice["route"], MODEL)
        # A single pre-priced dispatch can enforce both grants under lock.
        self.client.getresponse.return_value = success()
        self.assertEqual(self.f.send(route="")["route"], OTHER)
        self.client.request.assert_called_once()

    def test_last_finite_attempt_consumed_by_another_dispatch_during_fallback(self):
        self.grant(calls=2)
        self.grant(OTHER,input_rate=1,output_rate=1)
        self.agent.prefer(MODEL, policy="economy")
        sent = []
        def overlap():
            local = agent_models.LOCAL[0]
            with self.agent.store(write=True) as db:
                ai.grant(db, self.agent.actor, route=local, payer="builds")
            sent.append(ai.infer(self.agent.path, self.agent.actor, PROMPT, request_id="local",
                                 route=local, objective="build", now=NOW)["state"])
            return reply(BUSY,503)
        self.client.getresponse.side_effect = overlap
        result = self.f.send(route="")
        self.assertEqual(sent, ["completed"])
        self.assertEqual((result["state"],result["route"],result["dispatches"]), ("failed",OTHER,1))
        self.client.request.assert_called_once()

    def test_unresolved_spend_does_not_expire_with_an_uncapped_window(self):
        self.grant()
        self.client.getresponse.side_effect = [TimeoutError(), success()]
        lost = self.f.send()
        self.assertEqual((lost["state"],lost["dispatches"]), ("unknown",1))
        self.grant(OTHER)
        with self.agent.store(write=True) as db:
            check = ai.choose(db,self.agent.actor,route=OTHER,now=NOW+86401,input_bound=100)
            self.assertFalse(check["available"])
            ai.reconcile(db,self.agent.actor,"dispatch",now=NOW+1,evidence="statement",spent_micros=7)
        self.assertEqual(self.f.send("fresh",route=OTHER)["state"],"completed")
        self.assertEqual(self.client.request.call_count,2)

    def test_rate_limit_keeps_the_entire_pool_cooling(self):
        self.grant()
        self.grant(OTHER,payer="other")
        self.client.getresponse.return_value = reply({"error":{"code":"rate_limit_exceeded"}},429,
                                                     **{"Retry-After":"55"})
        self.assertEqual(self.f.send()["state"], "failed")
        self.assertEqual(self.f.send("new", Agent(self.agent.path), route=OTHER)["state"], "held")
        self.client.request.assert_called_once()
