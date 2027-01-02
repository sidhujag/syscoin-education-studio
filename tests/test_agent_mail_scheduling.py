"""Signed mail has priority. Manual holds and confirmed receipt checks need no model."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_cloud, agent_inference, agent_initiative as initiative
from studio import agent_models, agent_shared, org_peer_compute
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import actual_functions
from tests import test_agent_initiative as board, test_agent_mail_context as context, test_agent_worker_mail as worker
from tests import test_peer_compute as cpu, test_peer_placement as setup


class Scheduling(TestCase):
    def setUp(self):
        c = self.c = setup_fixture(self,context.Context())
        self.f, self.model = c.f, c.model
        with c.actor.store(write=True) as db:
            agent_inference.grant(db,c.actor.actor,route="llama:test",private=True,calls=8)
        initiative.volunteer(c.actor,operation="release",objective=setup.GOAL,
                             focus="Compare builds.",calls=1,transport=c.p.exchange)

    def decisions(self):
        return initiative.status(self.f.a,"release")["calls"]

    def test_fresh_unavailable_mail_route_leaves_independent_work_available(self):
        self.c.actor.prefer("llama:test", objective=setup.GOAL)
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:no-private", private=False)
        self.c.actor.prefer("llama:no-private")
        event = self.f.owner(body="Please check the cobalt invoice.")["event_id"]
        self.model.return_value = json.dumps(board.SKIP), (8, 4)
        self.assertEqual(self.c.wake(cold=True), "completed")
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.decisions(), 1)
        self.assertNotIn("cobalt", self.model.call_args.args[1])
        self.assertFalse(self.c.requests("deliver"))
        self.assertEqual(self.c.wake(cold=True), "held")
        self.assertEqual(self.model.call_count, 1)
        # No reservation or route substitution was made for the held message.
        self.c.actor.undo_preference()
        self.model.return_value = context.decision("answer", "The invoice was checked.")
        self.assertEqual(self.c.wake(cold=True), "completed")
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual([r["event"] for r in self.c.requests("deliver")], [event])

    def test_resumed_unavailable_mail_route_keeps_original_receipt(self):
        self.c.start()
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:board-only", private=True)
            agent_inference.revoke(db, self.c.actor.actor, "llama:test")
        self.c.actor.prefer("llama:board-only", objective=setup.GOAL)
        self.assertEqual(self.c.wake(cold=True), "held")
        self.assertEqual(self.c.wake(cold=True), "held")
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.decisions(), 0)
        self.assertFalse(self.c.requests("deliver"))

    def test_held_answer_yields_on_later_poll_and_is_still_recoverable(self):
        event = self.f.owner(body="What about our private build?")["event_id"]
        self.model.return_value = context.decision("worklog")
        self.assertEqual(self.c.wake(),"ready")
        def changed_page(*args, **kwargs):
            self.c.task()  # Change the exact signed worklog after the model sees it.
            return context.decision("answer","Our private build passed. My private note says cobalt.")
        self.model.side_effect = changed_page
        self.assertEqual(self.c.wake(cold=True),"held")
        self.model.side_effect = None
        self.assertEqual(self.decisions(),0)
        self.model.return_value = json.dumps(board.SKIP),(20,4)
        self.assertEqual(self.c.wake(cold=True),"completed")
        prompt = self.model.call_args.args[1]
        self.assertNotIn("private build",prompt)
        self.assertNotIn("cobalt",prompt)
        self.assertEqual(self.decisions(),1)
        self.assertEqual(self.c.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,3)
        self.assertFalse(self.c.requests("deliver"))
        self.assertEqual(mail.deliver(self.f.a,event,"My manual answer.",self.c.p.exchange)["result"]["state"],
                         "delivered")
        self.assertEqual(self.c.wake(),"idle")

    def test_stale_page_fences_first_poll_then_later_dm_precedes_volunteering(self):
        self.c.start()
        self.c.task()
        self.assertEqual(self.c.wake(cold=True),"held")
        self.assertEqual(self.decisions(),0)
        second = self.f.owner(body="Please confirm 2 + 2.")["event_id"]
        self.model.return_value = context.decision("answer","Four.")
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertEqual([r["event"] for r in self.c.requests("deliver")],[second])
        self.assertEqual(self.decisions(),0)
        self.model.return_value = json.dumps(board.SKIP),(8,4)
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertEqual(self.decisions(),1)
        self.assertEqual(len(self.f.runs()),3)

    def test_unsendable_private_completion_keeps_group_priority_and_isolation(self):
        self.f.owner(body="Estimate the cobalt expense.")
        self.model.return_value = "Build passed. Keep invitation marker join1_ out of mail.",(3,8)
        self.assertEqual(self.c.wake(tools=False),"held")
        self.assertEqual(self.decisions(),0)
        thread,group = self.f.group_question()
        self.model.return_value = "The public build failed.",(12,3)
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertNotIn("cobalt",self.model.call_args.args[1])
        self.assertEqual(self.f.history(thread)[-1]["reply_to"],group)
        self.assertEqual(self.decisions(),0)
        self.model.return_value = json.dumps(board.SKIP),(8,5)
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertNotIn("cobalt",self.model.call_args.args[1])
        self.assertEqual(self.decisions(),1)
        self.assertEqual(len(self.f.history()),1)

    def test_unknown_model_and_disabled_private_read_keep_the_slot(self):
        self.f.owner()
        self.model.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.c.wake()
        self.assertEqual(self.c.wake(cold=True),"unknown")
        self.assertEqual(self.c.wake(cold=True,tools=False),"held")
        self.model.assert_called_once()
        self.assertEqual(self.decisions(),0)

    def test_changed_room_holds_its_draft_without_blocking_unrelated_work(self):
        p = self.c.p
        added = p.submit("Finley")
        p.call(p.decision("new-member"))
        extra = agent_arrival.call(added,"status",{},p.exchange)["member"]
        thread,event = self.f.group_question()

        def add_member(*args,**kwargs):
            self.f.owner("add_group",group_id=int(thread.split(":")[1]),revision=1,members=[extra])
            return "Draft for original audience only.",(22,6)

        self.model.side_effect = add_member
        self.assertEqual(self.c.wake(),"held")
        self.assertEqual(self.decisions(),0)
        self.model.side_effect = None
        self.model.return_value = json.dumps(board.SKIP),(8,4)
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertNotIn("original audience",self.model.call_args.args[1])
        self.assertEqual(self.decisions(),1)
        self.assertEqual(self.c.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(self.c.requests("deliver"))
        updated, = mail.poll(self.f.a,p.exchange)["result"]["messages"]
        answer = mail.deliver(self.f.a,event,"New audience confirmed.",p.exchange,source=updated["source"])
        self.assertEqual(answer["result"]["state"], "delivered")

    def test_new_owner_question_invalidating_group_cursor_retains_priority(self):
        self.f.owner(body="What about cobalt?")
        self.model.return_value = "Build passed. Keep invitation marker join1_ out of mail.",(3,8)
        self.assertEqual(self.c.wake(tools=False),"held")
        self.f.group_question()
        newer = []

        def send(request):
            if request["action"]=="poll" and "groups_after" in request["data"]:
                newer.append(self.f.owner(body="What about silver?")["event_id"])
            return self.c.p.exchange(request)

        self.assertEqual(self.c.wake(send=send,cold=True),"held")
        self.model.assert_called_once()
        self.assertEqual(self.decisions(),0)
        self.model.return_value = context.decision("answer","Silver will arrive today.")
        self.assertEqual(self.c.wake(cold=True),"completed")
        self.assertEqual(len(newer),1)
        self.assertEqual([r["event"] for r in self.c.requests("deliver")],newer)

    def test_failed_choice_stays_visible_even_with_a_later_manual_hold(self):
        first = self.f.owner()["event_id"]
        self.model.return_value = context.decision("invalid")
        self.assertEqual(self.c.wake(),"failed")
        failed, = self.f.runs()
        self.assertEqual((failed["state"], failed["cost"], failed["dispatches"]), ("failed", 0, 1))
        second = self.f.owner(body="What about the inventory?")["event_id"]
        self.model.return_value = "Build passed. Keep invitation marker join1_ out of mail.",(3,8)
        self.assertEqual(self.c.wake(tools=False),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.decisions(),0)

        # Both mail attempts have settled. Only the approved board decision can use the next poll.
        self.model.return_value = json.dumps(board.SKIP), (8, 4)
        self.assertEqual(self.c.wake(cold=True), "completed")
        self.assertEqual(self.decisions(), 1)
        self.assertEqual(self.c.wake(cold=True), "held")
        self.assertEqual(self.model.call_count, 3)
        self.assertFalse(self.c.requests("deliver"))
        self.assertIn(failed, self.f.runs())
        pending = mail.poll(self.f.a, self.c.p.exchange)["result"]["messages"]
        self.assertCountEqual([m["id"] for m in pending], [first, second])
        reply = mail.deliver(self.f.a, first, "My manual answer.", self.c.p.exchange)
        self.assertEqual(reply["result"]["state"], "delivered")
        self.assertEqual(self.c.wake(cold=True), "held")
        self.assertEqual(self.model.call_count, 3)

    def poll(self, *, resources=False, owner_resources=True):
        f = self.f
        fleet = agent_cloud.Fleet(f.fleet.directory,f.fleet._key)
        return fleet.tick(["agent"],peers={"agent":self.c.p.exchange},mail_tools=True,
                          owner_resources=owner_resources,resources=resources)["agent"]

    def enqueue(self):
        with self.c.p.db() as db:
            cpu.sample(db,self.c.p.now)
            cpu.authorize(db,self.c.p.now,actor=self.f.member,deployment="offline")
        event = self.f.owner(body="Compute the sample counts. Reference cobalt.")["event_id"]
        self.model.return_value = context.decision("resources")
        self.assertEqual(self.poll(),"ready")

        def choose(route,prompt,**options):
            entry, = (e for e in json.loads(prompt)["resources"] if e["method"]=="calculate")
            self.assertIsNone(options["schema"])
            operation = actual_functions(options)["use_resource"]
            self.assertIn(entry["key"], operation["properties"]["choice"]["enum"])
            return agent_models.NativeTurn("", dict(id="sample-counts", name="use_resource",
                arguments=dict(choice=entry["key"], purpose=cpu.PURPOSE,
                               arguments_json=json.dumps(dict(program=cpu.PROGRAM))))), (50,22)

        self.model.side_effect = choose
        self.assertEqual(self.poll(),"waiting")
        submitted, = (r["data"] for r in self.c.p.sent if r["data"].get("action") == "submit")
        self.assertEqual((submitted["purpose"], submitted["program"]), (cpu.PURPOSE, cpu.PROGRAM))
        self.model.side_effect = None
        self.assertEqual(self.decisions(),0)
        self.assertEqual(self.model.call_count,2)
        return event

    def test_confirmed_queue_yields_to_dm_then_volunteer_then_reports_once(self):
        first = self.enqueue()
        second = self.f.owner(body="What color is the flag?")["event_id"]
        self.model.return_value = context.decision("answer","Green.")
        self.assertEqual(self.poll(),"completed")
        self.assertEqual(self.decisions(),0)
        self.assertNotIn("cobalt",self.model.call_args.args[1])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual([r["event"] for r in self.c.requests("deliver")],[second])
        self.model.return_value = json.dumps(board.SKIP),(8,4)
        self.assertEqual(self.poll(),"completed")
        self.assertEqual(self.decisions(),1)
        public = json.loads(self.model.call_args.args[1])
        self.assertNotIn("cobalt",str(public))
        self.assertNotIn("services",public)
        self.assertEqual(self.poll(),"waiting")
        self.assertEqual(self.model.call_count,4)
        p = self.c.p
        with p.db() as db:
            job = org_peer_compute.claim(db,p.now,cpu.SLOT,1,cpu.IMAGE,deployment="offline")
            self.assertEqual(job["program"],cpu.PROGRAM)
            self.assertTrue(org_peer_compute.preflight(db,p.now,cpu.SLOT,1,job,deployment="offline"))
            self.assertTrue(org_peer_compute.finish(db,p.now,cpu.SLOT,1,job,"[10,4]"))
        self.model.return_value = "The counts were 10 and 4.", (24,6)
        self.assertEqual(self.poll(),"completed")
        self.assertEqual(self.poll(),"idle")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual([r["event"] for r in self.c.requests("deliver")],[second,first])
        self.assertEqual(self.c.requests("deliver")[-1]["body"], "The counts were 10 and 4.")
        self.assertEqual(len([r for r in p.sent if r["data"].get("action")=="submit"]),1)

    def test_uncertain_wait_or_disabled_resource_lane_never_yields(self):
        self.enqueue()
        self.f.owner(body="Later owner question.")
        with patch.object(agent_shared,"use",return_value=dict(state="waiting",unconfirmed=True)):
            self.assertEqual(self.poll(),"waiting")
        self.assertEqual(self.poll(owner_resources=False),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.decisions(),0)
        self.assertFalse(self.c.requests("deliver"))

    def test_unknown_operation_does_not_masquerade_as_an_inactive_answer(self):
        self.enqueue()
        with patch.object(agent_shared,"use",return_value=dict(state="unknown")) as attempt:
            self.assertEqual(self.poll(),"unknown")
            self.assertEqual(self.poll(),"held")
            self.assertEqual(self.poll(),"held")
            attempt.assert_called_once()
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.decisions(),0)

    def test_fresh_unavailable_request_does_not_hide_earlier_unknown_operation(self):
        self.enqueue()
        with patch.object(agent_shared, "use", return_value=dict(state="unknown")):
            self.assertEqual(self.poll(), "unknown")
        self.c.actor.prefer("llama:test", objective=setup.GOAL)
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:no-private", private=False)
        self.c.actor.prefer("llama:no-private")
        self.f.owner(body="A different request.")
        self.assertEqual(self.poll(), "held")
        self.assertEqual(self.poll(), "held")
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.c.requests("deliver"))
        self.assertEqual(self.decisions(), 0)

    def test_confirmed_queue_allows_separate_group_only_message(self):
        self.enqueue()
        thread,event = self.f.group_question()
        self.model.return_value = "The public check passed.", (15,6)
        self.assertEqual(self.poll(resources=True),"completed")
        prompt = self.model.call_args.args[1]
        self.assertIn("Everyone in this group",prompt)
        self.assertNotIn("cobalt",prompt)
        self.assertNotIn(cpu.PROGRAM,prompt)
        self.assertEqual(self.f.history(thread)[-1]["reply_to"],event)
        self.assertEqual(self.decisions(),0)
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len(self.f.history()),1)

    def test_pause_during_empty_group_check_does_not_start_volunteering(self):
        self.f.owner()
        self.model.return_value = "Build passed. Keep invitation marker join1_ out of mail.",(3,8)
        self.assertEqual(self.c.wake(tools=False),"held")

        def pause(request):
            result = self.c.p.exchange(request)
            if request["action"]=="poll" and "groups_after" in request["data"]:
                self.f.a.pause()
                self.f.a.resume()
            return result

        self.assertEqual(self.c.wake(send=pause,cold=True),"paused")
        self.assertEqual(self.decisions(),0)
        self.model.assert_called_once()


class LiveReceipts(TestCase):
    def setUp(self):
        from studio import agent_live
        f = self.f = setup_fixture(self,worker.IndependentMail())
        origin = "https://studio.example.invalid"
        f.place(origin=origin)

        def send(request):
            return f.p.exchange(request)
        send.studio_origin = origin
        self.assertEqual(agent_arrival.call(f.a,"status",{},send)["state"],"placed")
        with f.a.store(write=True) as db:
            agent_live._install(db)
        self.sibling = Agent.create(f.fleet.slot("second"),"Sibling")
        self.slots = ["second","agent"]

    def test_idle_live_table_never_opens_even_a_pinned_transport(self):
        def send(request):
            self.fail("No outstanding request.")
        send.studio_origin = "https://studio.example.invalid"
        with patch.object(agent_arrival,"https",side_effect=AssertionError("No transport needed.")):
            self.assertEqual(self.f.fleet.tick(self.slots),dict(second="idle",agent="idle"))
            self.assertEqual(self.f.fleet.tick(self.slots,peers={"agent":send}),dict(second="idle",agent="idle"))

    def test_only_matching_slot_reconciles_and_a_failed_poll_keeps_local_work(self):
        from studio import agent_live
        with patch.object(agent_live,"reconcile",side_effect=[OSError(),ValueError()]) as reconcile:
            for _ in range(2):
                self.f.a.goal("Which step failed?",text="Packaging failed.")
                self.sibling.goal("What passed?",text="The install passed.")
                peers = {"agent":self.f.p.exchange,"second":self.fail}
                states = self.f.fleet.tick(self.slots,peers=peers)
                self.assertEqual(states,dict(second="completed",agent="completed"))
                self.assertEqual(reconcile.call_args.args[0].identity,self.f.a.identity)
                self.assertEqual(reconcile.call_args.args[1],peers["agent"])
            self.assertEqual(reconcile.call_count,2)


class LiveRecovery(TestCase):
    def test_explicit_wrong_origin_refused_then_pinned_origin_settles_once(self):
        from tests import test_agent_hiring as hierarchy, test_agent_live as live
        ticket = setup_fixture(self,live.Live())
        call = ticket.open()
        ticket.outside(call.ticket)
        f = ticket.f
        fleet = agent_cloud.Fleet(f.personal, f.key)

        def wrong(request):
            self.fail("An unrelated transport must never receive the ticket.")
        wrong.studio_origin = "https://elsewhere.example.invalid:443"
        with patch.object(agent_arrival,"https",return_value=f.send) as pinned:
            fleet.tick([hierarchy.PARENT],peers={hierarchy.PARENT:wrong})
            pinned.assert_not_called()
            self.assertEqual(ticket.rows()[0]["state"],"open")
            fleet.tick([hierarchy.PARENT])
            fleet.tick([hierarchy.PARENT])
            # Activity telemetry can use the same pinned origin without
            # resubmitting or superseding the paid ticket.
            self.assertTrue(pinned.call_args_list)
            self.assertTrue(all(c.args==(f.send.studio_origin,) and not c.kwargs
                                for c in pinned.call_args_list))
        self.assertEqual([r["data"] for r in f.sent if "ticket" in r["data"]],[{"ticket":call.ticket}])
        self.assertEqual(ticket.rows()[0]["state"],"ended")
        self.assertEqual(ticket.rows("agent_model_runs")[0]["dispatches"],1)
