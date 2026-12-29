"""Provider-managed worker calls with synthetic accounts and offline transports."""
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_inference as ai, agent_local, agent_models, agent_parallel
from tests import test_agent_live as voice, test_agent_mail_choice as mail
from tests import test_agent_managed as sandbox, test_agent_operator_accounts as accounts


UNCAPPED = dict(provider_managed=True, budget_micros=None, calls=None)


class Workers(TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    # Each finite mail grant includes one additional call reserved for the owner.
    def test_signed_mail_choice_cannot_raise_a_finite_default(self):
        f = self.fixture(mail.Recipient)
        f.grant(mail.BASE[0], provider_managed=True, budget_micros=None, calls=2)
        f.grant(mail.OTHER[0], **UNCAPPED)
        f.ask()
        self.assertEqual(f.f.wake(mail_policy=f.policy), "completed")
        self.assertNotIn(mail.OTHER, f.policy.call_args.args[1])
        self.assertEqual(f.used(), [mail.BASE])
        f.grant(mail.BASE[0], **UNCAPPED)
        f.ask("second")
        self.assertEqual(f.f.wake(mail_policy=f.policy), "completed")
        self.assertEqual(f.used(), [mail.BASE, mail.OTHER])
        f.grant(mail.OTHER[0], provider_managed=True, budget_micros=None, calls=4)
        f.ask("third")
        self.assertEqual(f.f.wake(mail_policy=f.policy), "completed")
        self.assertIn(mail.OTHER, f.policy.call_args.args[1])
        f.ask("fourth")
        self.assertEqual(f.f.wake(mail_policy=f.policy), "completed")
        self.assertNotIn(mail.OTHER, f.policy.call_args.args[1])
        self.assertEqual(f.used(), [mail.BASE, mail.OTHER, mail.OTHER, mail.BASE])

    def test_mail_economy_preselection_preserves_original_payer_ceiling(self):
        f = self.fixture(mail.Recipient)
        f.grant(mail.BASE[0], payer="builds", provider_managed=True, budget_micros=None,
                calls=2, output_rate=100)
        f.grant(mail.OTHER[0], payer="builds", output_rate=1, **UNCAPPED)
        f.f.a.prefer(mail.BASE[0], policy="economy")
        f.ask()
        self.assertEqual(f.f.wake(), "completed")
        f.ask("second")
        self.assertEqual(f.f.wake(), "held")
        self.assertEqual(len(f.used()), 1)

    def test_mail_economy_skips_an_exhausted_alternative(self):
        f = self.fixture(mail.Recipient)
        f.grant(mail.BASE[0], payer="builds", output_rate=100, **UNCAPPED)
        f.grant(mail.OTHER[0], payer="builds", provider_managed=True, budget_micros=None,
                calls=2, output_rate=1)
        f.f.a.prefer(mail.BASE[0], policy="economy")
        for op in ("first","second"):
            f.ask(op)
            self.assertEqual(f.f.wake(), "completed")
        self.assertEqual(f.used(), [(mail.OTHER[0],"low"), mail.BASE])

    @skipUnless(sandbox.openai, "Install the OpenAI SDK for the isolated sandbox test.")
    def test_managed_lost_creation_held_until_receipt_then_finite_regrant(self):
        f = self.fixture(sandbox.Sessions)
        f.grant(**UNCAPPED)
        f.lose = True
        first = f.use()
        self.assertEqual(first["state"], "waiting")
        self.assertEqual(f.use(), first)
        self.assertEqual(f.use("another"), {"state":"held"})
        self.assertEqual(f.window(), (1,80000,1))
        self.assertEqual(f.records[0]["spend_control"]["limit"], 8)
        self.assertEqual(f.settle(), "completed")
        self.assertEqual(f.use()["response"], f.answer)
        self.assertEqual(f.window(), (1,30000,0))
        f.grant(provider_managed=True, budget_micros=None, calls=1)
        self.assertEqual(f.use("another"), {"state":"held"})
        self.assertEqual(sum(method=="POST" for method,_,_ in f.wire), 1)

    def test_live_both_channels_still_hold_unknown_dispatch(self):
        f = self.fixture(voice.Live)
        f.grant(calls=None)
        f.open().settle({"seconds":4}, final=True)
        next_call = f.reserve("Meet")
        next_call.dispatch()
        with self.assertRaises(ValueError):
            next_call.dispatch()
        with self.assertRaises(ValueError):
            f.reserve()
        runs = f.rows("agent_model_runs")
        self.assertEqual([r["state"] for r in runs], ["completed","unknown"])
        self.assertEqual([r["dispatches"] for r in runs], [1,1])

    def test_live_approval_rechecked_after_reservation(self):
        f = self.fixture(voice.Live)
        f.grant(calls=None)
        call = f.reserve()
        f.grant(calls=None)
        self.assertFalse(call.current())
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(f.rows("agent_model_runs"), [])
        call = f.reserve()
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            answer = ai.infer(f.agent.path, f.agent.actor, "Which build?", request_id="before",
                              route=voice.ROUTE, objective="build", now=f.now)
        self.assertEqual(answer["state"], "unknown")
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(len(f.rows("agent_model_runs")), 1)

    def test_parallel_omitted_limit_retries_once_and_serializes_paid_payer(self):
        f = self.fixture(accounts.Accounts)
        agent_cloud.grant_pool(f.a, accounts.fixture.LABEL, accounts.MODEL, private=True,
                               provider_managed=True, payer="builds", input_rate=2, output_rate=4)
        f.a.prefer(accounts.MODEL)
        for goal in ("First","Second"):
            f.a.goal(goal, text="Linking failed.")
        f.client.getresponse.side_effect = [accounts.reply(accounts.BUSY, 503), accounts.success()]
        answer, = agent_parallel.choose(f.a, 4)
        self.assertEqual(answer.run(), "completed")
        with f.a.store() as db:
            self.assertIsNone(ai.choose(db, f.a.actor, input_bound=1024)["remaining_calls"])
            self.assertEqual(tuple(ai._window(db, "builds", agent_local.now())), (2,7,0))
        stale, = agent_parallel.choose(f.a, 4)
        f.f.grant(f.a, private=True, calls=2)
        self.assertEqual(stale.run(), "ready")
        self.assertEqual(agent_parallel.choose(f.a, 4), [])
        self.assertEqual(f.client.request.call_count, 2)

    def test_unknown_parallel_charge_holds_only_its_own_payer(self):
        f = self.fixture(accounts.Accounts)
        f.f.grant(f.a, private=True, **UNCAPPED)
        f.f.grant(f.a, accounts.OTHER, private=True, payer="review", **UNCAPPED)
        f.a.prefer(accounts.MODEL)
        f.a.prefer(accounts.OTHER, objective="Review")
        for goal in ("Build","Build again","Review"):
            f.a.goal(goal, text="Check the build.")
        f.client.getresponse.side_effect = [TimeoutError(), accounts.success()]
        build, review = agent_parallel.choose(f.a, 3)
        self.assertEqual(build.run(), "unknown")
        self.assertEqual(review.run(), "completed")
        self.assertEqual(agent_parallel.choose(f.a, 3), [])
        self.assertEqual(f.client.request.call_count, 2)
