"""Current signed mail, private deferral and one paid decision per wake."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_inference, agent_models, cloud_usage, org_store, sdk
from studio import agent_local, agent_mail_context, agent_store
from studio.agent import Agent
from studio.client_dialogue import MAIL_PAGE
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests import test_agent_mail_routing as routing, test_agent_worker_mail as worker, test_sdk


def _reply_cost(agent, msg, limit=16, *, apps=False):
    """Price a text reply with the current tools and the fixture's 20/20 rates."""
    sender = mail._signed_sender(msg, ())
    methods = agent_mail_context._methods(msg, None, False, False, apps, apps, mail_tools=True)
    prompt = agent_store.encode(agent_mail_context._question(msg, sender))
    with agent.store() as db:
        offer = agent_mail_context._offer(db, agent, msg, methods, card=msg.get("reply_card", ""),
                                          sender=sender, mail_route="")
        size = agent_inference.message_bound(db, agent.actor, agent_local.now(), prompt, offer, None,
                                             route=routing.FAST, preview_count=0, peer_reply=msg["sender"] != "owner")
    return ((size + limit) * 20 + 999) // 1000


class MailProgress(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self, worker.IndependentMail())
        f.place()
        self.send = f.p.exchange
        agent_arrival.call(f.a, "status", {}, self.send)
        self.enterContext(patch.dict(os.environ, TEST_MAIL_PROGRESS="synthetic-local-fixture-only"))
        self.grant(10000)
        f.a.prefer(routing.FAST, effort="low")
        # Price before any reminders or charges. Leave room for the peer reserve
        # and intervening spend, but keep long questions above the 16-token floor.
        group = dict(id=1, kind="group", subject="Group #1", can_acknowledge=True,
                     as_member=dict(name=f.a.name, role="Product researcher"))
        short = dict(group, sender="coordinator", body=f"Check build {MAIL_PAGE}?")
        long = dict(group, sender="owner", body="@Leo Grey Compare builds 0?\n" + "word " * 210)
        self.page_budget = (_reply_cost(f.a, short) + _reply_cost(f.a, long)) // 2
        self.usage = cloud_usage.Usage((5, 3), {}, cost_micros=1)
        self.model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=("Checked.", self.usage)))

    def grant(self, budget):
        with self.f.a.store(write=True) as db:
            agent_inference.grant(db, self.f.a.actor, route=routing.FAST, key_env="TEST_MAIL_PROGRESS",
                                  private=True, efforts=["low"], calls=10, peer_calls=6,
                                  budget_micros=budget, input_rate=20, output_rate=20)

    def post(self, sender, recipient, key, reply=False):
        return mail.post(sender, recipient, "Check the shipment " + key, self.send,
                         operation=key, needs_reply=reply)["result"]["event"]

    def inbox(self, agent):
        return mail.poll(agent, self.send)["result"]["messages"]

    def wake(self, **options):
        self.f.p.sent.clear()
        return mail.run_one(Agent(self.f.a.path), self.send, automatic=True, **options)

    def test_full_destination_defers_optional_reply_but_honors_current_request(self):
        f = self.f
        other = f.p.submit("Eli West")
        f.p.call(f.p.decision("second-placement"))
        with f.p.db() as db:
            manual = org_store.event(db, f.p.now, "coordinator", "handoff", "Design", "Which draft?",
                                     peer=f.member, notify=True)
        optional, = self.inbox(f.a)
        self.assertTrue(optional["manual_only"])
        first = self.post(f.p.agent, f.member, "first", True)
        offer = next(m for m in self.inbox(f.a) if m["id"] == first)
        for key in ("one", "two"):
            self.post(f.a, "coordinator", key)
        second = self.post(other, f.member, "second", True)
        requested, eligible, deferred = self.inbox(f.a)
        self.assertEqual(requested, offer)
        self.assertEqual(eligible["id"], second)
        self.assertEqual(deferred, dict(optional, reply_deferred=True))
        with self.assertRaises(ValueError):
            mail.deliver(f.a, first, "", self.send)
        with self.assertRaises(ValueError):
            mail.deliver(f.a, manual, "Not yet.", self.send)
        for event in (first, second):
            result = self.wake()
            self.assertEqual((result["state"], result["event"]), ("delivered", event))
        self.assertEqual(self.wake()["state"], "idle")
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(self.inbox(f.a), [deferred])
        for message in self.inbox(f.p.agent):
            if not message["reply_to"]:
                mail.deliver(f.p.agent, message["id"], "", self.send)
        self.assertEqual(self.inbox(f.a), [optional])
        self.assertEqual(mail.deliver(f.a, manual, "Ready.", self.send)["result"]["state"], "delivered")

    def test_destination_fills_during_inference_and_requested_answer_delivers_once(self):
        f = self.f
        self.post(f.a, "coordinator", "one")
        event = self.post(f.p.agent, f.member, "request", True)

        def fill(*args, **kwargs):
            self.post(f.a, "coordinator", "two")
            return "Ready.", (4, 2)

        self.model.side_effect = fill
        result = self.wake()
        self.assertEqual((result["event"], result["state"]), (event, "delivered"))
        self.assertEqual(self.wake()["state"], "idle")
        self.assertEqual([m["body"] for m in self.inbox(f.p.agent) if m["reply_to"] == event], ["Ready."])
        self.model.assert_called_once()

    def test_precommit_loss_retries_only_the_staged_answer_behind_a_held_predecessor(self):
        f = self.f
        self.grant(54)
        first = f.owner(body="Review the release.\n" + "word " * 210)["event_id"]
        target = f.owner(body="Which release?")["event_id"]
        staged = []
        def drop(packet):
            if packet["action"] == "deliver":
                staged.append(packet["data"])
                raise OSError("offline before delivery")
            return self.send(packet)

        with self.assertRaises(OSError):
            mail.run_one(f.a, drop, automatic=True)
        self.assertEqual(staged[0]["event"], target)
        self.assertEqual([m["id"] for m in self.inbox(f.a)], [first,target])
        self.assertEqual(self.wake()["state"], "delivered")
        self.assertEqual([p["data"] for p in f.p.sent if p["action"]=="deliver"], staged)
        self.assertEqual([m["id"] for m in self.inbox(f.a)], [first])
        self.model.assert_called_once()

    def test_unspent_explicit_route_stays_pinned_but_does_not_hide_an_affordable_request(self):
        f = self.f
        self.grant(54)
        first = f.owner(body="Review the release.\n" + "word " * 210)["event_id"]
        target = f.owner(body="Which release?")["event_id"]
        refused = mail.run_one(f.a, self.send, route=routing.FAST)
        self.assertEqual((refused["event"],refused["state"]), (first,"held"))
        self.model.assert_not_called()
        self.assertEqual(self.wake()["event"], target)
        self.assertEqual([p["data"]["event"] for p in f.p.sent if p["action"]=="deliver"], [target])
        with f.a.store(write=True) as db:
            agent_inference.grant(db, f.a.actor, route=routing.CHEAP, key_env="TEST_MAIL_PROGRESS",
                                  private=True, efforts=["low"], calls=10, budget_micros=10000,
                                  input_rate=1, output_rate=1)
        f.a.prefer(routing.CHEAP, effort="low")
        self.assertEqual(self.wake()["state"], "held")
        self.model.assert_called_once()
        self.assertEqual([m["id"] for m in self.inbox(f.a)], [first])
        self.assertEqual(mail.run_one(f.a, self.send, route=routing.CHEAP)["state"], "delivered")
        self.assertEqual(self.model.call_count, 2)

    def test_retired_group_draft_yields_to_affordable_owner_mail_without_releasing_the_slot(self):
        f = self.f
        # The short group draft reserves 79 micros before its actual 1-micro charge.
        self.grant(79)
        _, group = f.group_question()
        staged = []
        def drop(packet):
            if packet["action"] == "deliver":
                staged.append(packet["data"])
                raise OSError("offline before delivery")
            return self.send(packet)

        self.model.return_value = json.dumps(dict(action="answer", text="Group answer.")), self.usage
        with self.assertRaises(OSError):
            mail.run_one(f.a, drop, automatic=True, decide=True)
        self.assertEqual(staged[0]["event"], group)
        long = f.owner(body="Review the build.\n" + "编译 " * 340)["event_id"]
        target = f.owner(body="Which release?")["event_id"]
        self.model.return_value = "Amber.", self.usage
        self.assertEqual(self.wake()["event"], target)
        self.assertEqual([p["data"]["event"] for p in f.p.sent if p["action"]=="deliver"], [target])
        self.assertEqual([m["id"] for m in self.inbox(f.a)], [long])
        held = self.wake()
        self.assertEqual(held["state"], "held")
        self.assertFalse(held.get("inactive"))
        self.assertEqual(self.wake(decide=True)["state"], "delivered")
        self.assertEqual([p["data"] for p in f.p.sent if p["action"]=="deliver"], staged)
        self.assertEqual(self.model.call_count, 2)

    def test_filled_pair_displaced_during_structured_answer_rechecks_exact_source(self):
        f = self.f
        f.a.memory(enabled=True)
        self.post(f.a, "coordinator", "one")
        event = self.post(f.p.agent, f.member, "peer", True)
        arrivals = []

        def fill(*args, **kwargs):
            self.post(f.a, "coordinator", "two")
            arrivals.extend(f.owner(body=f"Owner case {i}.")["event_id"] for i in range(MAIL_PAGE))
            return json.dumps(dict(action="answer", text="Amber.")), self.usage

        self.model.side_effect = fill
        result = self.wake(decide=True)
        self.assertEqual((result["event"], result["state"]), (event, "delivered"))
        self.assertEqual([m["id"] for m in self.inbox(f.a)], arrivals)
        self.assertEqual([m["body"] for m in self.inbox(f.p.agent) if m["reply_to"]==event], ["Amber."])
        self.model.assert_called_once()

    def test_group_backlog_crosses_two_pages_and_rechecks_the_owner_head(self):
        f = self.f
        room = f.owner("create_group", title="Builds", members=[f.member, "coordinator"])["group_id"]

        def ask(body):
            return f.owner("group_message", group_id=room, revision=1, body="@Leo Grey "+body)["event_id"]

        # Hold long questions even at 16 output tokens, leaving room
        # for the short question after the intervening owner charge.
        self.grant(self.page_budget)
        self.model.return_value = json.dumps(dict(action="answer", text="Amber.")), self.usage
        before = [ask(f"Review case {i}.\n" + "word " * 210) for i in range(2*MAIL_PAGE)]
        target = ask("Which release?")
        for _ in range(2):
            self.assertEqual(self.wake(decide=True)["state"], "held")
            self.assertLessEqual(sum(p["action"]=="poll" for p in f.p.sent), MAIL_PAGE+1)
            self.model.assert_not_called()
        private = f.owner(body="Answer privately.")["event_id"]
        self.assertEqual(self.wake(decide=True)["event"], private)
        for _ in range(2):
            self.assertEqual(self.wake(decide=True)["state"], "held")
        answered = self.wake(decide=True)
        self.assertEqual((answered["state"], answered["event"]), ("delivered", target))
        self.assertEqual([m["id"] for m in self.inbox(f.a)], before[:MAIL_PAGE])
        self.assertEqual(self.model.call_count, 2)

    def _group_questions(self):
        f=self.f
        room=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        def ask(body):
            return f.owner("group_message",group_id=room,revision=1,body="@Leo Grey "+body)["event_id"]
        self.model.return_value=agent_models.NativeTurn("Amber."),self.usage
        long="\n".join(f"Release {m} // compiler test: {['passed','failed'][m%2]}" for m in range(71,101))
        return ask, long

    def test_long_group_message_fits_with_a_shorter_answer(self):
        ask, long = self._group_questions()
        body = "Which compiler builds failed (set 0)?\n" + long
        first = ask(body)
        msg, = self.inbox(self.f.a)
        # Admit the full question with only a partial answer allowance.
        self.grant((_reply_cost(self.f.a, msg) + _reply_cost(self.f.a, msg, 1024)) // 2)
        result = self.wake(decide=True, mail_tools=True)
        self.assertEqual((result["state"], result["event"]), ("delivered", first))
        self.model.assert_called_once()
        self.assertIn(json.dumps(body)[1:-1], self.model.call_args.args[1])
        self.assertTrue(16 <= self.model.call_args.kwargs["limit"] < 1024)

    def _group_under_arrivals(self, *, pages, direct, lose=False):
        f = self.f
        # Keep the long questions beyond even the minimum reply allowance.
        self.grant(self.page_budget)
        ask, long = self._group_questions()
        for i in range(pages*MAIL_PAGE):
            ask(f"Which compiler builds failed (set {i})?\n"+long)
        target=ask("What is the release name?")
        arrivals=[]
        for index,count in enumerate(direct):
            for _ in range(count):
                arrivals.append(f.owner(body=f"New checklist {len(arrivals)+1}?\n"+long)["event_id"])
            if lose and index==1:
                def lost(packet):
                    result=self.send(packet)
                    if packet["action"]=="poll" and "groups_after" in packet["data"]:
                        raise TimeoutError("Interrupted group rescan.")
                    return result
                with self.assertRaises(TimeoutError):
                    mail.run_one(Agent(f.a.path),lost,automatic=True,decide=True,mail_tools=True)
                self.model.assert_not_called()
            result=self.wake(decide=True,mail_tools=True)
            self.assertLessEqual(sum(p["action"]=="poll" for p in f.p.sent),2*MAIL_PAGE+4)
            if index+1<len(direct):
                self.assertEqual(result["state"],"held")
                self.model.assert_not_called()
        self.assertEqual((result["state"],result["event"]),("delivered",target))
        self.assertEqual([p["data"]["event"] for p in f.p.sent if p["action"]=="deliver"],[target])
        self.model.assert_called_once()
        self.assertEqual([m["id"] for m in self.inbox(f.a)],arrivals[:MAIL_PAGE])
        # A completed answer clears the scheduling hint. A newly affordable
        # owner request must still precede the earlier deferred group work.
        self.grant(10000)
        self.assertEqual(self.wake(decide=True,mail_tools=True)["event"],arrivals[0])

    def _group_budget(self,amount):
        f=self.f
        with f.a.store(write=True) as db:
            agent_inference.grant(db,f.a.actor,route=routing.FAST,key_env="TEST_MAIL_PROGRESS",
                                  private=True,efforts=["low"],calls=50,peer_calls=40,
                                  budget_micros=amount,peer_budget_micros=amount-1,
                                  input_rate=20,output_rate=20)

    def _held_group(self,*,prior=0,short_owner=False):
        from studio import agent_chat
        f=self.f
        self._group_budget(self.page_budget)
        self.model.return_value=agent_models.NativeTurn("Amber."),self.usage
        room=f.owner("create_group",title="Release review",members=[f.member,"coordinator"])["group_id"]
        channel=agent_chat.Client(f.p.agent,self.send)
        current=channel.get(room)
        def question(label,short):
            return f"Check build {label}?" if short else f"Compare builds {label}?\n"+"word "*210
        def owner(label,short=False):
            return f.owner("group_message",group_id=room,revision=1,
                           body="@Leo Grey "+question(label,short))["event_id"]
        def peer(i,short=False):
            return channel.post(current,question(i,short),operation=f"review-{i}",
                                mentions=[f.member])["event_id"]
        held=MAIL_PAGE
        for i in range(held):
            peer(i)
        target=peer(held,short=True)
        earlier=[owner(i,short=short_owner) for i in range(prior)]
        # Leave the affordable peer in the unvisited suffix.
        for _ in range((prior+held)//MAIL_PAGE):
            self.assertEqual(self.wake(decide=True,mail_tools=True)["state"],"held")
        self.model.assert_not_called()
        return earlier,target,owner

    def _first_group_delivery(self,expected,*,arrive=None,send=None):
        deliveries=[]
        for i in range(4*MAIL_PAGE):
            if arrive:
                arrive(i)
            self.f.p.sent.clear()
            result=mail.run_one(Agent(self.f.a.path),send or self.send,automatic=True,decide=True,mail_tools=True)
            deliveries.extend(p["data"]["event"] for p in self.f.p.sent if p["action"]=="deliver")
            if deliveries:
                self.assertEqual((result["state"],result["event"]),("delivered",expected))
                break
        self.assertEqual(deliveries,[expected])
        self.model.assert_called_once()

    def test_group_progress_during_sustained_unaffordable_owner_posts(self):
        _,target,owner=self._held_group()
        arrivals=[]
        self._first_group_delivery(target,arrive=lambda i:arrivals.append(owner(i)))
        self._group_budget(10000)
        self.assertEqual(self.wake(decide=True,mail_tools=True)["event"],arrivals[0])
        self.assertEqual(self.model.call_count,2)

    def test_affordable_owner_precedes_peer_beyond_first_group_page(self):
        _,_,owner=self._held_group(prior=MAIL_PAGE+1)
        self._first_group_delivery(owner("current",short=True))

    def test_unaffordable_owner_does_not_hide_peer_beyond_first_group_page(self):
        _,target,owner=self._held_group(prior=MAIL_PAGE+1)
        owner("current")
        self._first_group_delivery(target)

    def test_cursor_without_local_quotes_rechecks_the_owner(self):
        from studio import agent_messages
        earlier,_,_=self._held_group(prior=MAIL_PAGE)
        position=mail.poll(self.f.a,self.send)["result"]["mail_after"]
        with self.f.a.store(write=True) as db:
            agent_messages.advance_mail(db,agent_messages.mail_position(db),position)
        self._group_budget(10000)
        self._first_group_delivery(earlier[0])

    def test_approved_budget_reopens_earlier_group_question(self):
        earlier,_,_=self._held_group(prior=1)
        self._group_budget(10000)
        self._first_group_delivery(earlier[0])

    def test_budget_increase_during_group_resume_reopens_earlier_question(self):
        earlier,_,_=self._held_group(prior=1)
        changed=False
        def approve(packet):
            nonlocal changed
            reply=self.send(packet)
            if not changed and packet["action"]=="poll" and "mail_after" in packet["data"]:
                self.model.assert_not_called()
                self._group_budget(10000)
                changed=True
            return reply
        self._first_group_delivery(earlier[0],send=approve)
        self.assertTrue(changed)

    def test_unchanged_approval_preserves_group_progress(self):
        _,target,_=self._held_group(prior=1)
        self._first_group_delivery(target,arrive=lambda _:self._group_budget(self.page_budget))

    def test_new_preference_spends_only_available_call_on_earlier_owner(self):
        agent=self.f.a
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route=routing.CHEAP,key_env="TEST_MAIL_PROGRESS",
                                  payer="alternate",private=True,efforts=["low"],calls=1,
                                  budget_micros=10,input_rate=1,output_rate=1)
        earlier,_,_=self._held_group(prior=1)
        agent.prefer(routing.CHEAP,effort="low")
        self._first_group_delivery(earlier[0])
        self.assertEqual(self.model.call_args.args[0],routing.CHEAP)

    def test_cancelled_reminder_reopens_newly_affordable_owner_question(self):
        from studio import agent_iterative,agent_local,agent_reminders
        agent=self.f.a
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route=routing.CHEAP,key_env="TEST_MAIL_PROGRESS",
                                  payer="alternate",private=True,efforts=["low"],calls=50,
                                  budget_micros=1000,input_rate=1,output_rate=1)
            agent_iterative.standing_settings(db,agent.actor,dict(route=routing.CHEAP,effort="low",
                                                                steps=3,budget_micros=200))
            generation,_=agent_reminders.approval(db,agent.actor)
            now=agent_local.now()
            item=agent_reminders.schedule(db,agent.actor,generation,"review-reminder",
                dict(at=now+3600,reason="Check the latest report. "+("word "*140).strip()),now=now)
        earlier,_,_=self._held_group(prior=1,short_owner=True)
        with agent.store(write=True) as db:
            self.assertTrue(agent_reminders.cancel(db,agent.actor,generation,dict(id=item)))
        self._first_group_delivery(earlier[0])
        self.assertEqual(self.model.call_args.args[0],routing.FAST)

    def test_unchanged_preference_preserves_group_progress(self):
        _,target,_=self._held_group(prior=1)
        self._first_group_delivery(target,arrive=lambda _:self.f.a.prefer(routing.FAST,effort="low"))

    def test_restarting_a_legacy_scan_respects_another_workers_progress(self):
        agent=self.f.a
        self.f.owner(body="Which release?\nThe Amber release.")
        with agent.store(write=True) as db:
            mail.advance_mail(db,None,"legacy")
        def concurrent(packet):
            reply=self.send(packet)
            if packet["action"]=="poll":
                with agent.store(write=True) as db:
                    mail.advance_mail(db,"legacy","moved")
            return reply
        result=mail.run_one(agent,concurrent,automatic=True)
        self.assertEqual(result["state"],"held")
        self.model.assert_not_called()
        with agent.store() as db:
            self.assertEqual(mail.mail_position(db),"moved")

    def test_unrelated_preference_churn_preserves_interrupted_group_scan(self):
        agent=self.f.a
        _,target,_=self._held_group(prior=1)
        with agent.store() as db:
            first=json.loads(mail.mail_position(db))
        for i in range(MAIL_PAGE+1):
            self.f.owner(body=f"Private report {i}?\n"+"编译 "*340)
        agent.prefer(routing.FAST,effort="low",objective="Inventory")
        self.assertEqual(self.wake(decide=True,mail_tools=True)["state"],"held")
        self.model.assert_not_called()
        with agent.store() as db:
            resumed=json.loads(mail.mail_position(db))
        self.assertTrue(set(first["objectives"]) <= set(resumed["objectives"]))
        self.assertTrue(agent.undo_preference(objective="Inventory"))
        result=self.wake(decide=True,mail_tools=True)
        self.assertEqual((result["state"],result["event"]),("delivered",target))
        for packet in self.f.p.sent:
            if packet["action"]=="poll":
                self.assertNotIn("objectives",packet["data"])
                self.assertNotIn("preferences",packet["data"])
                self.assertNotIn("goal:",json.dumps(packet["data"]))
        self.model.assert_called_once()

    def test_explicit_equivalent_default_keeps_group_progress(self):
        with patch.object(agent_inference,"choose",wraps=agent_inference.choose) as choose:
            _,target,_=self._held_group(prior=1)
        key=next(c.kwargs["objective"] for c in choose.call_args_list if c.kwargs.get("input_bound"))
        with self.f.a.store(write=True) as db:
            agent_inference.prefer(db,self.f.a.actor,route=routing.FAST,objective=key,now=1)
        result=self.wake(decide=True,mail_tools=True)
        self.assertEqual((result["state"],result["event"]),("delivered",target))
        self.model.assert_called_once()

    def test_earlier_preference_survives_intervening_private_page(self):
        self._change_earlier_choice(interrupt=True)

    def test_earlier_preference_rechecked_before_peer_reservation(self):
        self._change_earlier_choice(interrupt=False)

    def _change_earlier_choice(self,*,interrupt):
        from contextlib import contextmanager
        agent=self.f.a
        # One call on the shared payer can fund either request.
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route=routing.CHEAP,key_env="TEST_MAIL_PROGRESS",
                private=True,efforts=["high"],calls=1,budget_micros=10,input_rate=1,output_rate=1)
        with patch.object(agent_inference,"choose",wraps=agent_inference.choose) as choose:
            earlier,target,_=self._held_group(prior=1 if interrupt else MAIL_PAGE)
        key=next(c.kwargs["objective"] for c in choose.call_args_list if c.kwargs.get("input_bound"))
        store=Agent.store
        def change():
            with store(agent,write=True) as db:
                agent_inference.prefer(db,agent.actor,route=routing.CHEAP,effort="high",objective=key,now=1)
        if interrupt:
            for i in range(MAIL_PAGE+1):
                self.f.owner(body=f"Private report {i}?\n"+"编译 "*340)
            self.assertEqual(self.wake(decide=True,mail_tools=True)["state"],"held")
            self.model.assert_not_called()
            change()
            self._first_group_delivery(earlier[0])
        else:
            changed=False
            @contextmanager
            def between_transactions(worker,*args,**kwargs):
                nonlocal changed
                with store(worker,*args,**kwargs) as db:
                    yield db
                if selected.called and not changed:
                    changed=True
                    change()
            with patch.object(agent_inference,"preference_anchor",wraps=agent_inference.preference_anchor) as selected:
                with patch.object(Agent,"store",between_transactions):
                    self._first_group_delivery(earlier[0])
            self.assertTrue(changed)
        self.assertEqual(self.model.call_args.args[0],routing.CHEAP)
        self.model.reset_mock()
        self._first_group_delivery(target)

    def test_peer_is_affordable_while_owner_exceeds_remaining_allowance(self):
        self._group_charge_expiry("later")

    def test_expired_charge_reopens_earlier_group_question(self):
        self._group_charge_expiry("before")

    def test_charge_expiry_during_group_resume_reopens_earlier_question(self):
        self._group_charge_expiry("during")

    def _group_charge_expiry(self,when):
        from studio import agent_chat, agent_local
        f=self.f
        # Leave the usual page budget until the 30-micro charge expires.
        self._group_budget(self.page_budget + 30)
        self.model.return_value="Received.",cloud_usage.Usage((5,3),{},cost_micros=30)
        f.owner(body="Check yesterday's delivery.")
        self.assertEqual(self.wake()["state"],"delivered")
        charge,=f.runs()
        self.assertEqual((charge["state"],charge["cost"]),("completed",30))
        self.model.reset_mock()
        self.model.return_value=agent_models.NativeTurn("Received."),self.usage
        expiry=charge["ended"]+86400
        clock=self.enterContext(patch.object(agent_local,"now",return_value=expiry-1))

        room=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        peer=agent_chat.Client(f.p.agent,self.send)
        channel=peer.get(room)
        long="Compare builds?\n"+"word "*210
        earlier=f.owner("group_message",group_id=room,revision=1,body="@Leo Grey "+long)["event_id"]
        for i in range(MAIL_PAGE-1):
            peer.post(channel,f"Review {i}. "+long,operation=f"review-{i}",mentions=[f.member])
        target=peer.post(channel,"Which build?",operation="short",mentions=[f.member])["event_id"]
        self.assertEqual(self.wake(decide=True,mail_tools=True)["state"],"held")
        self.model.assert_not_called()

        def resume(packet):
            reply=self.send(packet)
            if when=="during" and packet["action"]=="poll" and "mail_after" in packet["data"]:
                clock.return_value=expiry
            return reply

        if when=="before":
            clock.return_value=expiry
        self._first_group_delivery(target if when=="later" else earlier,send=resume)
        self.assertEqual(clock.return_value,expiry-1 if when=="later" else expiry)

    def test_group_progress_under_staggered_owner_arrivals(self):
        self._group_under_arrivals(pages=2,direct=[0,1,1])

    def test_group_progress_survives_lost_rescan(self):
        self._group_under_arrivals(pages=1,direct=[0,1],lose=True)

    def test_group_progress_survives_multiple_private_pages(self):
        self._group_under_arrivals(pages=1,direct=[0,MAIL_PAGE+1,1])

    def test_restored_owner_request_precedes_deferred_peer_tail(self):
        self._restored_owner_request(prefix=0,priority=1)

    def test_restored_owner_request_beyond_the_first_page(self):
        self._restored_owner_request(prefix=MAIL_PAGE,priority=1)

    def test_restored_owner_request_before_a_saved_priority_anchor(self):
        self._restored_owner_request(prefix=MAIL_PAGE,priority=MAIL_PAGE)

    def _restored_owner_request(self,*,prefix,priority):
        from studio import agent_chat, org_groups
        from studio.client_dialogue import _direct_cursor
        f=self.f
        peer=agent_chat.Client(f.p.agent,self.send)
        reader=agent_chat.Client(f.a,self.send)
        room=peer.create("Review",operation="create-review")["group_id"]
        contact=next(c for c in peer.contacts()["items"] if c["id"]==reader.member)
        invite=peer.invite(peer.get(room),contact,operation="invite-review")
        invitation=next(i for i in reader.invitations()["items"] if i["id"]==invite["invitation"])
        reader.accept(invitation,operation="join-review")
        def change(action):
            with f.p.db() as db:
                status=org_groups.groups(db,f.p.now,[room])[room]["status"]
            f.owner(action,group_id=room,checkpoint=status["checkpoint"])
        def page(**fields):
            return mail.poll(Agent(f.a.path),self.send,**fields)["result"]
        def ids(result):
            return [m["id"] for m in result["messages"]]
        other=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        def ask(body):
            return f.owner("group_message",group_id=other,revision=1,body="@Leo Grey "+body)["event_id"]
        first=[ask(f"Review build {i}?") for i in range(prefix)]
        restored=f.owner("group_message",group_id=room,revision=peer.get(room)["revision"],
                         body="@Leo Grey Check the older build?")["event_id"]
        change("archive_group")
        # Keep a newer owner question visible so the latest priority ID stays unchanged.
        later=[ask(f"Which build {i}?") for i in range(priority)]
        channel=peer.get(other)
        peers=[peer.post(channel,f"Test {i}?",operation=f"question-{i}",mentions=[f.member])["event_id"]
               for i in range(MAIL_PAGE-priority+1)]
        initial=page()
        if first:
            self.assertEqual(ids(initial),first)
            initial=page(mail_after=initial["mail_after"])
        self.assertEqual(ids(initial),later+peers[:-1])
        change("restore_group")
        private=f.owner(body="New private question?")["event_id"]
        self.assertEqual(ids(page(mail_after=initial["mail_after"])),[])
        head=page()
        self.assertEqual(ids(head),[private])
        scope=_direct_cursor(head["messages"])
        fresh=page(groups_after=scope)
        if first:
            self.assertEqual(ids(fresh),first)
            fresh=page(mail_after=fresh["mail_after"])
        self.assertEqual(ids(fresh),([restored]+later+peers)[:MAIL_PAGE])
        resumed=page(groups_after=scope,group_after=initial["group_after"])
        if first and ids(resumed)==first:
            resumed=page(mail_after=resumed["mail_after"])
        self.assertEqual(ids(resumed),ids(fresh))
        self.model.assert_not_called()

    def test_priority_request_becomes_current_as_one_peer_is_acknowledged(self):
        from studio import agent_chat
        from studio.client_dialogue import _direct_cursor
        f=self.f
        room=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        peer=agent_chat.Client(f.p.agent,self.send)
        channel=peer.get(room)
        def post(i):
            return peer.post(channel,f"Test {i}?",operation=f"question-{i}",mentions=[f.member])["event_id"]
        def page(**fields):
            return mail.poll(Agent(f.a.path),self.send,**fields)["result"]
        def ids(result):
            return [m["id"] for m in result["messages"]]
        earlier=[post(i) for i in range(MAIL_PAGE-1)]
        priority=f.owner("group_message",group_id=room,revision=1,body="@Leo Grey Which build?")["event_id"]
        # Simulate one second of clock skew between already committed requests.
        f.p.now-=1
        anchor=post(MAIL_PAGE)
        initial=page()
        self.assertEqual(ids(initial),[*earlier,anchor])
        f.p.now+=1
        mail.deliver(f.a,earlier[0],"",self.send)
        tail=post(MAIL_PAGE+1)
        private=f.owner(body="New private question?")["event_id"]
        direct=page()
        self.assertEqual(ids(direct),[private])
        scope=_direct_cursor(direct["messages"])
        fresh=page(groups_after=scope)
        self.assertEqual(ids(fresh),[priority,*earlier[1:],anchor])
        self.assertEqual(ids(page(mail_after=fresh["mail_after"])),[tail])
        resumed=page(groups_after=scope,group_after=initial["group_after"])
        self.assertEqual(ids(resumed),ids(fresh))
        self.model.assert_not_called()

    def test_priority_append_keeps_unvisited_ordinary_tail(self):
        self._ordinary_tail(1)

    def test_full_priority_page_keeps_unvisited_ordinary_tail(self):
        self._ordinary_tail(MAIL_PAGE)

    def test_private_request_does_not_reopen_unchanged_group_priority(self):
        self._ordinary_tail(0)

    def _ordinary_tail(self,added):
        from studio import agent_chat
        from studio.client_dialogue import _direct_cursor
        f=self.f
        room=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        peer=agent_chat.Client(f.p.agent,self.send)
        channel=peer.get(room)
        peers=[peer.post(channel,f"Test {i}?",operation=f"question-{i}",mentions=[f.member])["event_id"]
               for i in range(MAIL_PAGE+1)]
        def ask(i):
            return f.owner("group_message",group_id=room,revision=1,body=f"@Leo Grey Build {i}?")["event_id"]
        def page(**fields):
            return mail.poll(Agent(f.a.path),self.send,**fields)["result"]
        def following(prior):
            return page(mail_after=prior["mail_after"],group_after=prior["group_after"])
        def ids(result):
            return [m["id"] for m in result["messages"]]
        owners=[ask(i) for i in range(MAIL_PAGE+1)]
        head=page()
        self.assertEqual(ids(head),owners[:-1])
        middle=following(head)
        self.assertEqual(ids(middle),[owners[-1],*peers[:-2]])
        extra=[ask(len(owners)+i) for i in range(added)]
        if extra:
            tail=following(middle)
            if added==MAIL_PAGE:
                self.assertEqual(ids(tail),extra)
                tail=following(tail)
                extra=[]
        else:
            private=f.owner(body="Separate private question?")["event_id"]
            self.assertEqual(ids(following(middle)),[])
            direct=page()
            self.assertEqual(ids(direct),[private])
            tail=page(groups_after=_direct_cursor(direct["messages"]),group_after=middle["group_after"])
        self.assertEqual(ids(tail),extra+peers[-2:])
        self.model.assert_not_called()

    def test_new_priority_group_request_precedes_deferred_peer_tail(self):
        from studio import agent_chat
        from studio.client_dialogue import _direct_cursor
        f=self.f
        room=f.owner("create_group",title="Builds",members=[f.member,"coordinator"])["group_id"]
        def ask(i):
            return f.owner("group_message",group_id=room,revision=1,body=f"@Leo Grey Build {i}?")["event_id"]
        first=[ask(i) for i in range(MAIL_PAGE)]
        peer=agent_chat.Client(f.p.agent,self.send)
        channel=peer.get(room)
        others=[peer.post(channel,f"Test {i}?",operation=f"question-{i}",mentions=[f.member])["event_id"]
                for i in range(MAIL_PAGE+1)]
        def page(**fields):
            return mail.poll(Agent(f.a.path),self.send,**fields)["result"]
        def ids(result):
            return [m["id"] for m in result["messages"]]
        initial=page()
        self.assertEqual(ids(initial),first)
        ordinary=page(mail_after=initial["mail_after"])
        self.assertEqual(ids(ordinary),others[:-1])
        private=f.owner(body="New private question?")["event_id"]
        priority=ask(MAIL_PAGE)
        self.assertEqual(ids(page(mail_after=ordinary["mail_after"])),[])
        head=page()
        self.assertEqual(ids(head),[private])
        resumed=page(groups_after=_direct_cursor(head["messages"]),group_after=ordinary["group_after"])
        # The private interruption must not replay the held prefix.
        self.assertEqual(ids(resumed),[priority,others[-1]])
        self.assertNotIn("mail_after",resumed)
        self.model.assert_not_called()


class StructuredProgress(TestCase):
    def test_exhausted_followup_leaves_one_owner_call_available_for_the_group(self):
        from tests.test_agent_peer_allowance import SignedMail
        from tests.test_agent_mail_context import decision
        peer = setup_fixture(self, SignedMail())
        peer.grant(peer_calls=1)
        peer.f.a.memory(enabled=True)
        peer.f.a.remember("The Cypress report is ready.")
        first = peer.ask(1)
        peer.model.return_value = decision("history", dict(query="Cypress", cursor="", open=[]))
        self.assertEqual(peer.f.wake(decide=True), "ready")
        _, target = peer.f.group_question()
        peer.model.return_value = decision("answer", "Ready.")
        peer.reopen()
        self.assertEqual(peer.f.wake(decide=True), "completed")
        self.assertEqual(peer.f.wake(decide=True), "held")
        self.assertEqual([m["id"] for m in mail.poll(peer.f.a, peer.send)["result"]["messages"]], [first])
        self.assertEqual([p["data"]["event"] for p in peer.f.p.sent if p["action"]=="deliver"], [target])
        self.assertEqual([r["peer_reply"] for r in peer.f.runs()], [1,0])
        self.assertEqual(peer.model.call_count, 2)

    def changed_route(self, revoke):
        from tests.test_agent_mail_choice import Recipient, BASE, OTHER
        from studio import agent_cloud
        case = setup_fixture(self, Recipient())
        first = case.ask()
        def lose(packet):
            if packet["action"] == "deliver":
                raise TimeoutError
            return case.transport(packet)
        lose.studio_origin = case.transport.studio_origin
        self.assertEqual(case.f.wake(send=lose, mail_policy=case.policy), "check slot")
        case.f.fleet = agent_cloud.Fleet(case.f.fleet.directory, case.f.fleet._key)
        if revoke:
            with case.f.a.store(write=True) as db:
                agent_inference.revoke(db, case.f.a.actor, OTHER[0])
        else:
            case.grant(OTHER[0], payer="different")
        target = case.f.owner(body="Is the release finished?")["event_id"]
        self.assertEqual([case.f.wake() for _ in range(3)], ["completed","held","held"])
        self.assertEqual([p["data"]["event"] for p in case.f.p.sent if p["action"]=="deliver"], [target])
        self.assertEqual(case.used(), [OTHER,BASE])
        with case.f.a.store() as db:
            pending, = db.execute("SELECT event FROM arrival_outgoing WHERE reply IS NULL")
        self.assertEqual(pending[0], first)

    def test_replaced_draft_grant_cannot_block_an_independent_request(self):
        self.changed_route(False)

    def test_revoked_draft_grant_cannot_block_an_independent_request(self):
        self.changed_route(True)

    def test_thirteenth_deferred_owner_request_rechecked_outside_first_page(self):
        fixture = setup_fixture(self, routing.Routing())
        f = fixture.f
        fixture.agent.prefer(routing.FAST, effort="low", policy="fixed")
        f.inputs = [("answer", "Amber.")]
        before = [f.ask(body=f"Review case {i}.\n" + "word " * 210) for i in range(MAIL_PAGE+1)]
        question = "Which release?"
        target = f.ask(body=question)
        # The owner's app tools change the price. Only the short request
        # should fit at the 16-token floor on either route.
        long = mail.poll(f.agent, f.f.exchange)["result"]["messages"][0]
        short = dict(long, id=target, body=question)
        budget = (_reply_cost(f.agent, short, apps=True) + _reply_cost(f.agent, long, apps=True)) // 2
        for route in (routing.FAST, routing.CHEAP):
            fixture.grant(route, budget_micros=budget, input_rate=20, output_rate=20)
        self.assertEqual(f.wake(), "held")
        fixture.provider.assert_not_called()
        self.assertEqual(f.wake(), "completed")
        fixture.provider.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in f.f.sent if p["action"]=="deliver"], [target])
        page = mail.poll(f.agent, f.f.exchange)["result"]
        self.assertEqual([m["id"] for m in page["messages"]], before[:MAIL_PAGE])


class SignedInbox(TestCase):
    def test_defer_each_page_through_sdk_without_acknowledgements(self):
        from studio import organization, org_store
        f = setup_fixture(self, test_sdk.Independent())
        member = f.connect()
        team = f.team
        team.service.swarm.model_provider = "local"

        def act(action, **fields):
            team.now += 1
            with team.db() as db:
                version = org_store.settings(db)["version"]
            return organization.act(team.service.swarm, dict(action=action, version=version,
                                    request_id=sdk.request_id(), **fields), now=team.now)

        room = act("create_group", title="Review", members=["coordinator",member.status()["member"]])["group_id"]
        direct = [act("message", member_id="coordinator", body=f"Private {i}?")["event_id"]
                  for i in range(MAIL_PAGE+1)]
        groups = [act("group_message", group_id=room, revision=1, body=f"@Quinn Question {i}?")["event_id"]
                  for i in range(MAIL_PAGE+1)]

        def page(expected, **kwargs):
            result = sdk.Client(team.root/"lead", team.exchange).inbox(**kwargs)
            self.assertEqual([m["id"] for m in result["result"]["messages"]], expected)
            return result

        position = page(direct[:-1])["result"]["mail_after"]
        self.assertIsInstance(position, str)
        direct_end = page(direct[-1:], mail_after=position)
        room_first = page(groups[:-1], mail_after=position, groups_after=direct_end["groups_after"])
        self.assertEqual(room_first["result"]["contacts"], [])
        next_group = room_first["result"]["mail_after"]
        room_end = page(groups[-1:], mail_after=next_group)
        self.assertNotIn("mail_after", room_end["result"])
        self.assertEqual(room_end["result"]["contacts"], [])
        new = act("message", member_id="coordinator", body="Another?")["event_id"]
        page([], mail_after=next_group)
        page(direct[:-1])
        page([direct[-1],new], mail_after=position)
