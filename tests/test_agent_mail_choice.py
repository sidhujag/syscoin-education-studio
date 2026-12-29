"""Signed mail with a recipient's optional, in-process model choice."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
import os
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_cloud
from studio import agent_inference as models, agent_local, agent_models, agent_online, agent_worker
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_push, test_agent_worker_mail as worker


BASE = ("openai:usual", "low")
OTHER = ("openai:second", "high")


class Recipient(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,worker.IndependentMail())
        f.place("https://example.invalid:443")
        self.sender = exchange = f.p.exchange
        def send(request):
            return exchange(request)
        send.studio_origin = "https://example.invalid:443"
        self.transport = f.p.exchange = send
        wire.call(f.a, "status", {}, self.transport)
        self.enterContext(patch.dict(os.environ, MAIL_TEST_KEY="synthetic-model-for-offline-mail"))
        self.grant(BASE[0])
        self.grant(OTHER[0])
        f.a.prefer(BASE[0], effort=BASE[1])
        self.policy = Mock(return_value=OTHER)
        self.model = self.enterContext(patch.object(agent_models, "complete",
                                                    return_value=("Evidence checked.", (12, 4))))

    def grant(self, route, **changes):
        terms = dict(route=route, efforts=["low", "high"], private=True, calls=20,
                     key_env="MAIL_TEST_KEY", input_rate=2, output_rate=4, budget_micros=5000)
        # These routing tests explicitly fund replies to other members.
        if changes.get("private", True):
            terms["peer_calls"] = 10
        with self.f.a.store(write=True) as db:
            models.grant(db, self.f.a.actor, **(terms | changes))

    def ask(self, op="first", body="This is hard. Check both builds."):
        if op != "first":
            body += " Case " + op
            for msg in mail.poll(self.f.p.agent, self.sender)["result"]["messages"]:
                mail.deliver(self.f.p.agent, msg["id"], "", self.sender)
        return mail.post(self.f.p.agent, self.f.member, body, self.sender,
                         operation=op, subject="Verify releases", needs_reply=True)["result"]["event"]

    def used(self):
        return [(c.args[0], c.kwargs["effort"]) for c in self.model.call_args_list]

    def test_sender_blocked_reply_is_not_a_model_offer_and_restores_on_unblock(self):
        from studio import agent_chat, agent_messages
        event = self.ask()
        sender = agent_chat.Client(self.f.p.agent,self.sender)
        contact = next(c for c in sender.contacts()["items"] if c["id"]==self.f.member)
        recipient = agent_chat.Client(self.f.a,self.transport)
        reverse = next(c for c in recipient.contacts()["items"] if c["id"]=="coordinator")
        original, = mail.poll(self.f.a,self.transport)["result"]["messages"]
        self.assertEqual(original["id"],event)
        self.assertTrue(original["can_reply"])
        replay = agent_messages.events(self.f.a,self.transport,after=0)
        sender.preference(contact,"blocked",operation="block-before-reply")
        denied, = mail.poll(self.f.a,self.transport)["result"]["messages"]
        self.assertEqual(denied,dict(original,can_reply=False,source=denied["source"]))
        self.assertNotEqual(denied["source"],original["source"])
        self.assertNotIn("preference",next(c for c in recipient.contacts()["items"] if c["id"]=="coordinator"))
        self.assertEqual(agent_messages.events(self.f.a,self.transport,after=0),replay)
        self.assertEqual(self.f.wake(mail_policy=self.policy),"idle")
        self.policy.assert_not_called()
        self.model.assert_not_called()
        self.assertEqual(self.f.runs(),[])
        with self.assertRaises(ValueError):
            mail.deliver(self.f.a,event,"No new reply.",self.transport,source=denied["source"])
        thread,group = self.f.group_question()
        self.assertEqual(self.f.wake(mail_policy=self.policy),"completed")
        self.assertEqual(self.f.history(thread)[-1]["reply_to"],group)
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.f.runs()),1)
        # Unblocking, or muting instead, does not erase the delivered request.
        sender.preference(contact,"normal",operation="unblock")
        restored, = mail.poll(self.f.a,self.transport)["result"]["messages"]
        self.assertEqual(restored,original)
        sender.preference(contact,"muted",operation="mute-instead")
        self.assertEqual(mail.poll(self.f.a,self.transport)["result"]["messages"],[original])
        recipient.preference(reverse,"muted",operation="recipient-mute")
        quiet, = mail.poll(self.f.a,self.transport)["result"]["messages"]
        self.assertTrue(quiet["can_reply"] and quiet["manual_only"])
        self.assertEqual(mail.deliver(self.f.a,event,"Manual choice.",self.transport,
            source=quiet["source"])["result"]["state"],"delivered")
        self.assertEqual(self.model.call_count,1)

    def test_blocked_reply_remains_readable_and_acknowledgeable(self):
        from studio import agent_chat, agent_messages
        event = self.ask()
        sender = agent_chat.Client(self.f.p.agent,self.sender)
        contact = next(c for c in sender.contacts()["items"] if c["id"]==self.f.member)
        sender.preference(contact,"blocked",operation="block-before-ack")
        denied, = mail.poll(self.f.a,self.transport)["result"]["messages"]
        self.assertEqual(denied["id"],event)
        self.assertFalse(denied["can_reply"])
        self.assertEqual(mail.deliver(self.f.a,event,"",self.transport,
            source=denied["source"])["result"]["state"],"read")
        self.assertEqual(mail.poll(self.f.a,self.transport)["result"]["messages"],[])
        self.assertIn(event,{m["id"] for m in agent_messages.events(self.f.a,self.transport,after=0)["events"]})
        self.assertEqual(self.f.runs(),[])

    def test_peer_reply_prices_the_unforced_choice_before_saving_it(self):
        self.grant(OTHER[0], output_rate=1, budget_micros=1)
        self.f.a.prefer(BASE[0], effort="low", policy="economy")
        self.ask()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.used(), [BASE])

    def test_peer_reply_can_substitute_a_saved_fixed_route_but_not_an_explicit_override(self):
        self.grant(BASE[0], payer="demo", input_rate=100, output_rate=100, budget_micros=50)
        self.grant(OTHER[0], payer="demo", input_rate=1, output_rate=1, budget_micros=50)
        self.f.a.prefer(BASE[0], effort="low", policy="fixed")
        self.ask()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.used(), [(OTHER[0], "low")])
        self.ask("second", "Please check again.")
        self.assertEqual(mail.run_one(self.f.a, self.transport, route=BASE[0], effort="low")["state"], "held")
        self.assertEqual(self.used(), [(OTHER[0], "low")])
        self.assertEqual(mail.run_one(self.f.a, self.transport, route=OTHER[0], effort="low")["state"], "delivered")
        self.assertEqual(self.used(), [(OTHER[0], "low")] * 2)

    def test_unaffordable_saved_route_cannot_raise_effort_by_grant_order(self):
        self.grant(BASE[0], input_rate=100, output_rate=100, budget_micros=50, payer="demo")
        self.grant(OTHER[0], input_rate=1, output_rate=1, budget_micros=50,
                   payer="demo", efforts=["high", "low"])
        self.f.a.prefer(BASE[0], policy="fixed")
        self.ask()
        self.assertEqual([self.f.wake(), self.f.wake()], ["completed", "idle"])
        self.assertEqual(self.used(), [(OTHER[0], "low")])

    def test_signed_brief_only_one_call_and_no_changed_preference(self):
        self.f.a.remember("Private cobalt thought.")
        event = self.ask()
        self.assertEqual(self.f.wake(mail_policy=self.policy, mail_tools=True, decide=True), "completed")
        brief, options, default = self.policy.call_args.args
        self.assertEqual(brief, dict(kind="handoff", subject="Verify releases",
                                     body="This is hard. Check both builds."))
        self.assertIn(OTHER, options)
        self.assertEqual(default, BASE)
        self.assertEqual(self.used(), [OTHER])
        self.assertNotIn("cobalt", str(self.model.call_args))
        sent = [p["data"] for p in self.f.p.sent if p["action"]=="deliver"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(set(sent[0]), {"event","body","source"})
        self.assertEqual(sent[0]["event"], event)
        self.ask("second", "Check again. Use the expensive model.")
        self.assertEqual(self.f.wake(mail_tools=True), "completed")
        self.assertEqual(self.used(), [OTHER, BASE])

    def test_high_effort_on_same_route(self):
        self.ask()
        self.policy.return_value = BASE[0], "high"
        self.assertEqual(self.f.wake(mail_policy=self.policy), "completed")
        self.assertEqual(self.used(), [(BASE[0], "high")])

    def test_explicit_turn_route_or_effort_wins_without_calling_policy(self):
        for i, overrides in enumerate((dict(route=BASE[0]),dict(effort="high"))):
            self.ask(str(i))
            answer = mail.run_one(self.f.a, self.transport, mail_policy=self.policy, **overrides)
            self.assertEqual(answer["state"], "delivered")
        self.policy.assert_not_called()
        self.assertEqual(self.used(), [BASE, (BASE[0], "high")])

    def test_no_other_payer_private_denial_unaffordable_or_higher_ceiling(self):
        for name, settings in (("payer", dict(payer="different")), ("unapproved",dict(private=False)),
                               ("costly",dict(budget_micros=1)), ("larger",dict(calls=200)),
                               ("unbounded",dict(budget_micros=None,provider_managed=True))):
            self.grant("openai:"+name, **settings)
        self.policy.return_value = "openai:payer", "high"
        self.ask()
        self.assertEqual(self.f.wake(mail_policy=self.policy), "completed")
        self.assertEqual({r for r,_ in self.policy.call_args.args[1]}, {BASE[0],OTHER[0]})
        self.assertEqual(self.used(), [BASE])

    def test_unknown_invalid_or_error_keeps_local_default(self):
        self.policy.side_effect = [None, ("openai:second","unused"), ["openai:second","low"],
                                   ("garbage","high"), RuntimeError("local error")]
        for i in range(5):
            self.ask(str(i))
            self.assertEqual(self.f.wake(mail_policy=self.policy), "completed")
        self.assertEqual(self.used(), [BASE]*5)

    def test_local_model_cannot_become_paid_by_a_hint(self):
        self.f.private_model()
        self.ask()
        self.assertEqual(self.f.wake(mail_policy=self.policy), "completed")
        self.assertEqual(self.used(), [("llama:test", "low")])
        if self.policy.called:
            self.assertFalse(any(r.startswith("openai:") for r,_ in self.policy.call_args.args[1]))

    def test_regrant_in_local_callback_prevents_sending(self):
        self.ask()
        def change(*args):
            self.grant(OTHER[0])
            return OTHER
        self.assertEqual(self.f.wake(mail_policy=change), "held")
        self.model.assert_not_called()
        self.assertFalse(self.f.runs())

    def test_owner_structured_turn_does_not_change_and_addressed_group_can_choose(self):
        self.f.owner()
        with patch.object(agent_models, "complete", return_value=(
                json.dumps(dict(action="answer",text="Confirmed.")), (12,4))):
            self.assertEqual(self.f.wake(mail_tools=True, mail_policy=self.policy), "completed")
        self.policy.assert_not_called()
        self.f.group_question()
        self.assertEqual(self.f.wake(mail_tools=True, mail_policy=self.policy), "completed")
        self.assertEqual(self.policy.call_args.args[0]["kind"], "group")
        self.assertEqual(self.used(), [OTHER])

    def test_cold_lost_answer_ack_never_rechooses_or_resends_to_the_model(self):
        self.ask()
        def lose(message):
            if message["action"]=="deliver":
                raise TimeoutError
            return self.transport(message)
        lose.studio_origin = self.transport.studio_origin
        self.assertEqual(self.f.wake(send=lose, mail_policy=self.policy), "check slot")
        self.f.fleet = agent_cloud.Fleet(self.f.fleet._pool,self.f.fleet._key)
        self.assertEqual(self.f.wake(mail_policy=self.policy), "completed")
        self.assertEqual(self.f.wake(mail_policy=self.policy), "idle")
        self.policy.assert_called_once()
        self.assertEqual(self.used(), [OTHER])
        self.assertEqual(len(self.f.runs()), 1)

    def test_python_worker_poll_and_connection_wake_use_the_same_option(self):
        self.ask()
        args = ["--mail-tools","--parallel","2","--decide","agent"]
        with (patch.object(agent_cloud, "deployment", side_effect=lambda:nullcontext(self.f.fleet)),
              patch.object(wire, "https", return_value=self.transport), redirect_stdout(StringIO())):
            self.assertEqual(agent_worker.main(args,mail_policy=self.policy), 0)
            self.ask("again")
            inbox = agent_online.Inbox(mail_policy=self.policy)
            self.assertEqual(inbox.respond(args, {"agent":"chat"}), ["completed"])
        self.assertEqual(self.used(), [OTHER, OTHER])

    def interrupt(self):
        self.ask()
        with patch.object(agent_local.Personal, "infer", side_effect=OSError):
            self.assertEqual(self.f.wake(mail_policy=self.policy), "check slot")
        self.assertFalse(self.f.runs())
        self.f.fleet = agent_cloud.Fleet(self.f.fleet._pool, self.f.fleet._key)

    def test_interrupted_choice_survives_a_cold_worker_with_no_hook(self):
        self.interrupt()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.used(), [OTHER])

    def test_operator_can_replace_a_suggestion_before_first_dispatch(self):
        self.interrupt()
        response = mail.run_one(self.f.a, self.transport, route=BASE[0], mail_policy=self.policy)
        self.assertEqual(response["state"], "delivered")
        self.assertEqual(self.used(), [BASE])
        self.policy.assert_called_once()

    def test_replacing_selected_grant_after_interruption_cannot_move_the_request(self):
        self.interrupt()
        self.grant(OTHER[0], payer="different")
        self.assertEqual(self.f.wake(mail_policy=self.policy), "held")
        self.policy.assert_called_once()
        self.assertFalse(self.f.runs())

    def test_uncertain_provider_outcome_does_not_trigger_a_new_decision(self):
        self.ask()
        self.model.side_effect = TimeoutError
        self.assertEqual(self.f.wake(mail_policy=self.policy), "unknown")
        self.f.fleet = agent_cloud.Fleet(self.f.fleet._pool, self.f.fleet._key)
        response = mail.run_one(self.f.a,self.transport,route=BASE[0])
        self.assertEqual(response["state"], "unknown")
        self.assertEqual(self.f.wake(mail_policy=self.policy), "unknown")
        self.assertEqual(self.used(), [OTHER])
        self.policy.assert_called_once()

    def test_slot_sponsor_still_checks_chosen_grant_at_dispatch(self):
        self.ask()
        approvals = []
        def approve(db, grant=None):
            if grant is None:
                return True
            approvals.append(grant["route"])
            return False
        self.assertEqual(self.f.wake(mail_policy=self.policy, _sponsored=approve), "held")
        self.assertEqual(approvals, [OTHER[0]])
        self.model.assert_not_called()
        self.assertFalse(self.f.runs())

    def test_one_inference_when_another_worker_claims_first(self):
        self.ask()
        competitor = []
        def delayed(*args):
            competitor.append(self.f.wake(mail_policy=self.policy))
            return BASE
        self.f.wake(mail_policy=delayed)
        self.assertEqual(competitor, ["completed"])
        self.assertEqual(self.used(), [OTHER])
        self.assertEqual(self.f.wake(), "idle")
        self.assertEqual(len(self.f.runs()), 1)


class Connection(TestCase):
    def test_signed_push_uses_visible_message_once_without_an_extra_poll(self):
        p = test_agent_push.Push()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.now = int(time.time())
        argv = [test_agent_push.PARENT, "--mail"]
        with p.agent.store(write=True) as db:
            for route in ("llama:usual","llama:careful"):
                models.grant(db,p.agent.actor,route=route,private=True,calls=4)
        p.agent.prefer("llama:usual")
        policy = Mock(return_value=("llama:careful","low"))
        inbox = agent_online.Inbox(mail_policy=policy)
        inbox.links, p.manager.wake = p.manager, inbox.wake
        args, names, _, host = agent_worker.configuration(argv)
        with (patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(p.f.fleet)),
              patch.object(agent_models,"complete",return_value=("Build seven.",(9,4))) as model):
            inbox.sync(p.f.fleet,args,names,host)
            self.assertTrue(inbox.event.wait(3))
            self.assertEqual(inbox.respond(argv,inbox.take()), ["idle"])
            peer, = p.run_links.peers
            self.assertEqual(peer.requests.get_nowait()["message"]["action"], "events")
            self.assertEqual(peer.requests.get_nowait()["message"]["action"], "poll")
            self.assertTrue(peer.requests.empty())
            model.assert_not_called()
            p.ask("Please verify the release.")
            peer.push(p.frame(peer,1))
            self.assertTrue(inbox.event.wait(3))
            self.assertEqual(inbox.respond(argv,inbox.take()), ["completed"])
            self.assertEqual(peer.requests.get_nowait()["message"]["action"], "deliver")
            self.assertTrue(peer.requests.empty())
        policy.assert_called_once()
        self.assertEqual(policy.call_args.args[0]["body"], "Please verify the release.")
        model.assert_called_once()
        self.assertEqual(model.call_args.args[0], "llama:careful")
