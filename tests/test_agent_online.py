"""Pushes are wake hints, never an instruction, credential or budget."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_cloud, agent_inference, agent_model_pool
from studio import agent_models, agent_online as online, agent_worker
from tests import test_agent_team as team, test_agent_hiring as hiring, test_agent_resource_turn as resources
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class Wake(TestCase):
    def setUp(self):
        self.t = t = team.Team()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.cohort(3)
        self.inbox = online.Inbox()
        self.argv = [hiring.PARENT, "--parallel", "2", "--serve-resources", str(t.f.root / "team.json")]
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(t.f.fleet)))
        self.enterContext(patch.object(wire, "https", return_value=t.send))
        self.model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                                                    return_value=("Checking.", (4, 2))))

    def test_targeted_passive_wake_does_not_open_unrelated_personal_stores(self):
        from studio import agent_store, agent_messages
        fleet=self.t.f.fleet
        slots=list(self.t.slots)
        selected=slots[0]
        for agent in self.t.workers:
            agent.memory(enabled=True,profile="Current private conversational memory.")
        self.t.ask(0)
        original=agent_store.database
        opened=[]
        @contextmanager
        def tracked(path,*args,**kwargs):
            with original(path,*args,**kwargs) as db:
                opened.append(getattr(path,"name",None))
                yield db
        args,names,_,host=agent_worker.configuration(slots)
        with patch.object(agent_store,"database",side_effect=tracked):
            broad,_=online._members(fleet,args,names,host)
        self.assertEqual(list(broad),slots)
        self.assertCountEqual(opened,[name for name in slots for _ in range(2)])
        opened.clear()
        with patch.object(agent_store,"database",side_effect=tracked):
            self.assertEqual(self.inbox.respond(slots,{selected:"chat"}),["idle"])
        self.assertFalse(set(opened)&set(slots[1:]),"Targeted passive wake opened an unrelated personal store")
        self.assertIn(selected,opened)
        self.model.assert_not_called()
        self.assertTrue(agent_messages.observations(self.t.workers[0])["items"])
        opened.clear()
        with patch.object(agent_store,"database",side_effect=tracked):
            current,_=online._members(fleet,args,names,host,only={selected})
        self.assertEqual(current,{selected:broad[selected]})
        self.assertEqual(opened,[selected,selected])
        print("TARGETED_LOCAL_MEMBER_STORE_OPENS",len(slots)*2,len(opened),flush=True)
        # Ordinary connection synchronization still sees every configured slot.
        links=Mock()
        self.inbox.links=links
        self.inbox.sync(fleet,args,names,host)
        self.assertEqual(set(links.sync.call_args.args[1]),set(slots))
        self.assertEqual(set(links.mailboxes.call_args.args[1]),set(slots))

    def test_targeted_enrollment_check_does_not_open_an_unselected_pending_slot(self):
        from tests import test_agent_onboarding as enrollment
        missing,healthy="outside-selected-pending",self.t.slots[0]
        path=self.t.f.root/"onboard-targeted.json"
        path.write_text(json.dumps(dict(studio=hiring.ORIGIN,slots={missing:dict(
            approve_join=True,profile=enrollment.PROFILE,inbox=enrollment.INBOX)})))
        self.t.ask(0)
        argv=[missing,healthy,"--mail","--onboard",str(path)]
        fleet=self.t.f.fleet
        with patch.object(fleet,"slot",wraps=fleet.slot) as lookup:
            self.assertEqual(self.inbox.respond(argv,{healthy:"chat"}),["completed"])
        self.assertNotIn(missing,[call.args[0] for call in lookup.call_args_list],
                         "Targeted wake opened an unselected enrolled slot")
        self.model.assert_called_once()
        with patch.object(fleet,"slot",wraps=fleet.slot) as lookup:
            self.assertEqual(self.inbox.respond(argv,{missing:"chat"}),[])
        self.assertIn(missing,[call.args[0] for call in lookup.call_args_list])
        self.model.assert_called_once()
        with self.assertRaises(FileNotFoundError):
            online.Agent(fleet.slot(missing))

    def test_targeted_managed_hint_reads_only_its_current_child_row(self):
        from studio import agent_hiring
        fleet=self.t.f.fleet
        first,second,_=self.t.slots
        self.t.ask(0)
        original=agent_hiring._slots
        batches=[]
        def observed(db,*args,**kwargs):
            rows=original(db,*args,**kwargs)
            if kwargs.get("placed_only"):
                batches.append(tuple(r["slot"] for r in rows))
            return rows
        with patch.object(agent_hiring,"_slots",side_effect=observed):
            self.assertEqual(self.inbox.respond(self.argv,{first:"chat"}),["completed"])
        self.assertEqual(batches,[(first,)],"Targeted managed wake opened unrelated child rows")
        self.model.assert_called_once()
        args,names,_,host=agent_worker.configuration(self.argv)
        full,approved=online._members(fleet,args,names,host)
        self.assertIsNotNone(approved)
        self.assertTrue(set(self.t.slots).issubset(full))
        selected,approved=online._members(fleet,args,names,host,only={first})
        self.assertEqual(selected,{first:full[first]})
        self.assertIsNotNone(approved)
        parent=online.Agent(fleet.slot(host.parent))
        with parent.store() as db:
            self.assertEqual([r["slot"] for r in agent_hiring._slots(db,placed_only=True,only={first,second})],
                             [r["slot"] for r in agent_hiring._slots(db,placed_only=True) if r["slot"] in {first,second}])
            self.assertEqual(agent_hiring._slots(db,placed_only=True,only=set()),[])
        # A targeted child must pass exactly the current recorded host grant.
        with parent.store(write=True) as db:
            db.execute("UPDATE operator_hires SET terms=? WHERE slot=?",("stale-grant",second))
        self.t.ask(1)
        self.assertEqual(self.inbox.respond(self.argv,{second:"chat"}),[])
        self.model.assert_called_once()
        links=Mock()
        self.inbox.links=links
        self.inbox.sync(fleet,args,names,host)
        expected=set(full)-{second}
        self.assertEqual(set(links.sync.call_args.args[1]),expected)
        self.assertEqual(set(links.mailboxes.call_args.args[1]),expected)

    def test_passive_chat_hint_replays_natural_memory_without_standing_wake(self):
        from studio import agent_messages
        slot=self.t.slots[0]
        agent=self.t.workers[0]
        agent.memory(enabled=True,profile="A natural conversational agent.")
        self.t.ask(0)
        # No mail permission, standing wake or paid inference: the actor still
        # keeps authorized chat observations from the signed events stream.
        self.assertEqual(self.inbox.respond([slot],{slot:"chat"}),["idle"])
        self.model.assert_not_called()
        self.assertTrue(agent_messages.observations(agent)["items"])

    def test_unavailable_onboarding_slot_does_not_drop_a_sibling_wake(self):
        from tests import test_agent_onboarding as enrollment
        missing, healthy = "unavailable-enrollment", self.t.slots[0]
        path = self.t.f.root / "onboard.json"
        path.write_text(json.dumps(dict(studio=hiring.ORIGIN, slots={missing: dict(
            approve_join=True, profile=enrollment.PROFILE, inbox=enrollment.INBOX)})))
        self.t.ask(0)
        argv = [missing, healthy, "--mail", "--onboard", str(path)]
        self.assertEqual(self.inbox.respond(argv, {missing: "chat", healthy: "chat"}), ["completed"])
        self.model.assert_called_once()
        with self.assertRaises(FileNotFoundError):
            online.Agent(self.t.f.fleet.slot(missing))
        self.assertEqual([m["identity"] for m in self.t.f.sent if m["action"] == "deliver"],
                         [self.t.workers[0].identity])

    def test_corrupt_slot_does_not_prevent_another_workers_passive_replay(self):
        from studio import agent_messages
        broken, healthy = "broken", self.t.slots[0]
        path = self.t.f.root / broken
        path.write_text("Not a database.")
        self.t.workers[0].memory(enabled=True, profile="A natural conversational agent.")
        self.t.ask(0)
        lookup = self.t.f.fleet.slot
        with patch.object(self.t.f.fleet, "slot", side_effect=lambda name: path if name == broken else lookup(name)):
            self.assertEqual(self.inbox.respond([broken, healthy], {healthy: "chat"}), ["idle"])
        self.model.assert_not_called()
        self.assertTrue(agent_messages.observations(self.t.workers[0])["items"])
        self.assertEqual(path.read_text(), "Not a database.")

    def test_chat_burst_yields_one_work_turn_without_a_second_decision(self):
        from studio import agent_initiative, agent_placement
        slot, other, _ = self.t.slots
        argv = [slot, other, "--mail", "--participate", "2", "--oversee-participation"]
        with (patch.object(online.agent_arrival_mail, "idle", return_value="answered") as mail,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            for _ in range(5):
                self.assertEqual(self.inbox.respond(argv, {slot: "chat"}), ["completed"])
            staffing.assert_not_called()
            volunteer.assert_not_called()
            self.assertEqual(self.inbox.respond(argv, {other: "work"}), ["completed"])
            self.assertEqual(mail.call_count, 6)  # Another seat still starts with mail.
            for i in range(8):
                before = mail.call_count + staffing.call_count + volunteer.call_count
                self.assertEqual(online.Inbox().respond(argv, {slot: "all"}), ["completed"])
                self.assertEqual(mail.call_count + staffing.call_count + volunteer.call_count, before + 1)
            self.assertEqual((staffing.call_count, volunteer.call_count), (1, 1))
            self.assertEqual(volunteer.call_args.kwargs, dict(transport=None, distinguish_wait=True, participate=2,
                             allow_paid_participation=False, oversee_participation=True, resources=False))

    def test_scheduled_fairness_survives_restart_and_continued_mail(self):
        from studio import agent_initiative, agent_peer_work, agent_placement
        slot = self.t.slots[0]
        replies = ["ready", "waiting", "completed"] * 6
        with (patch.object(online.agent_arrival_mail, "idle", side_effect=replies) as mail,
              patch.object(agent_peer_work, "advance", return_value="idle"),
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            outcomes = []
            for _ in range(len(replies) + 2):
                fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
                outcomes.append(fleet.tick([slot], mail_tools=True, participate=1)[slot])
            self.assertEqual(outcomes, (replies[:9] + ["completed"]) * 2)
            self.assertEqual((mail.call_count, staffing.call_count, volunteer.call_count), (18, 1, 1))

    def test_mixed_hints_leave_a_timed_peer_turn(self):
        from studio import agent_initiative, agent_peer_work, agent_placement
        slot = self.t.slots[0]
        argv = [slot, "--mail", "--participate", "2"]
        with (patch.object(online.agent_arrival_mail, "idle", return_value="answered") as mail,
              patch.object(agent_peer_work, "advance", return_value="ready") as peer,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            for _ in range(12):
                fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
                before = mail.call_count + peer.call_count + staffing.call_count + volunteer.call_count
                fleet.tick([slot], mail=True, participate=2)
                self.assertEqual(mail.call_count + peer.call_count + staffing.call_count + volunteer.call_count,
                                 before + 1)
                peers = peer.call_count
                for area in ("chat", "chat", "work"):
                    before = mail.call_count + staffing.call_count + volunteer.call_count
                    online.Inbox().respond(argv, {slot: area})
                    self.assertEqual(mail.call_count + staffing.call_count + volunteer.call_count, before + 1)
                    self.assertEqual(peer.call_count, peers)  # A hint can't run personal studies.
            self.assertEqual((mail.call_count, peer.call_count, staffing.call_count, volunteer.call_count),
                             (36, 4, 4, 4))

    def test_owed_quiet_peer_check_leaves_this_poll_available(self):
        from studio import agent_initiative, agent_peer_work, agent_placement
        slot = self.t.slots[0]
        argv = [slot, "--mail", "--participate", "2"]
        with (patch.object(online.agent_arrival_mail, "idle", return_value="answered") as mail,
              patch.object(agent_peer_work, "advance", return_value="waiting") as peer,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            for area in ("chat", "chat", "chat", "work"):
                self.assertEqual(online.Inbox().respond(argv, {slot: area}), ["completed"])
            peer.assert_not_called()
            staffing.assert_called_once()
            fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
            self.assertEqual(fleet.tick([slot], mail=True, participate=2)[slot], "answered")
            peer.assert_called_once()
            self.assertEqual(mail.call_count, 4)
            volunteer.assert_not_called()
            # The receipt-only check repaid the skipped turn exactly once.
            self.assertEqual(fleet.tick([slot], mail=True, participate=2)[slot], "answered")
            peer.assert_called_once()
            self.assertEqual(mail.call_count, 5)

    def test_quiet_board_does_not_consume_the_due_turn(self):
        from studio import agent_initiative, agent_peer_work, agent_placement
        slot = self.t.slots[0]
        fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
        with (patch.object(online.agent_arrival_mail, "idle", return_value="answered") as mail,
              patch.object(agent_peer_work, "advance", return_value="waiting"),
              patch.object(agent_placement, "idle", return_value="idle") as staffing,
              patch.object(agent_initiative, "idle", return_value="confirmed_wait") as volunteer):
            for _ in range(4):
                self.assertEqual(fleet.tick([slot], mail=True, participate=1)[slot], "answered")
            self.assertEqual(mail.call_count, 4)
            staffing.assert_called_once()
            volunteer.assert_called_once()
            self.assertTrue(volunteer.call_args.kwargs["distinguish_wait"])
            # A wait which might have dispatched an operation is not a free poll.
            volunteer.return_value = "waiting"
            for _ in range(2):
                self.assertEqual(fleet.tick([slot], mail=True, participate=1)[slot], "answered")
            self.assertEqual(fleet.tick([slot], mail=True, participate=1)[slot], "waiting")
            self.assertEqual(mail.call_count, 6)

    def test_work_error_rotates_next_opportunity_without_a_second_attempt(self):
        from studio import agent_initiative, agent_peer_work, agent_placement
        slot = self.t.slots[0]
        def tick():
            fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
            return fleet.tick([slot], mail=True, participate=1)[slot]
        with (patch.object(online.agent_arrival_mail, "idle", return_value="answered") as mail,
              patch.object(agent_peer_work, "advance", side_effect=OSError("Offline")) as peer,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            self.assertEqual([tick() for _ in range(4)], ["answered"] * 3 + ["check slot"])
            self.assertEqual(mail.call_count, 3)
            peer.assert_called_once()
            staffing.assert_not_called()
            volunteer.assert_not_called()
            self.assertEqual([tick() for _ in range(4)], ["answered"] * 3 + ["completed"])
            staffing.assert_called_once()
            volunteer.assert_not_called()
            self.assertEqual([tick() for _ in range(4)], ["answered"] * 3 + ["completed"])
            volunteer.assert_called_once()
            self.assertEqual(mail.call_count, 9)

    def test_chat_continuation_does_not_erase_a_due_work_turn(self):
        from studio import agent_initiative, agent_placement
        slot = self.t.slots[0]
        argv = [slot, "--mail-tools", "--participate", "2"]
        with (patch.object(online.agent_arrival_mail, "idle", side_effect=["answered"] * 3 + ["ready"]) as mail,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            for _ in range(3):
                self.assertEqual(self.inbox.respond(argv, {slot: "chat"}), ["completed"])
            self.assertEqual(self.inbox.respond(argv, {slot: "chat"}), ["ready"])
            self.assertEqual(online.Inbox().respond(argv, {slot: "work"}), ["completed"])
            self.assertEqual(mail.call_count, 4)
            staffing.assert_called_once()
            volunteer.assert_not_called()

    def _mail_wins_work_hint(self, area):
        from studio import agent_initiative, agent_placement, agent_anam_provision
        slot=self.t.slots[0]
        argv=[slot,"--mail","--participate","2"]
        with (patch.object(online.agent_arrival_mail,"idle",side_effect=["ready","answered","idle","idle"]) as mail,
              patch.object(agent_anam_provision,"coordinator",return_value="idle"),
              patch.object(agent_placement,"idle",return_value="idle"),
              patch.object(agent_initiative,"idle",side_effect=["ready","confirmed_wait"]) as work):
            self.inbox.wake(slot,area)
            self.assertEqual(self.inbox.respond(argv,self.inbox.take()),["ready"])
            work.assert_not_called()
            self.assertEqual(self.inbox.take(),{slot:"work"})
            self.assertEqual(self.inbox.respond(argv,{slot:"work"}),["completed"])
            work.assert_not_called()
            self.assertEqual(self.inbox.take(),{slot:"work"})
            self.assertEqual(self.inbox.respond(argv,{slot:"work"}),["ready"])
            self.assertEqual(work.call_count,1)
            self.assertEqual(self.inbox.take(),{slot:"work"})
            self.assertEqual(self.inbox.respond(argv,{slot:"work"}),["waiting"])
            self.assertEqual(self.inbox.take(),{})
            self.assertEqual(mail.call_count,4)
            self.assertEqual(work.call_count,2)

    def test_ready_and_answered_mail_preserve_original_work_hint(self):
        self._mail_wins_work_hint("work")

    def test_ready_and_answered_mail_preserve_original_all_hint(self):
        self._mail_wins_work_hint("all")

    def test_chat_only_ready_and_answered_mail_do_not_open_work(self):
        from studio import agent_initiative, agent_placement
        slot=self.t.slots[0]
        argv=[slot,"--mail","--participate","2"]
        with (patch.object(online.agent_arrival_mail,"idle",side_effect=["ready","answered"]) as mail,
              patch.object(agent_placement,"idle") as staffing,
              patch.object(agent_initiative,"idle") as work):
            self.inbox.wake(slot,"chat")
            self.assertEqual(self.inbox.respond(argv,self.inbox.take()),["ready"])
            self.assertEqual(self.inbox.take(),{slot:"chat"})
            self.assertEqual(self.inbox.respond(argv,{slot:"chat"}),["completed"])
            self.assertEqual(self.inbox.take(),{})
            self.assertEqual(mail.call_count,2)
            staffing.assert_not_called()
            work.assert_not_called()

    def test_uncertain_mail_keeps_priority_even_when_work_was_due(self):
        from studio import agent_initiative, agent_placement
        slot = self.t.slots[0]
        argv = [slot, "--mail-tools", "--participate", "2"]
        with (patch.object(online.agent_arrival_mail, "idle", side_effect=["answered"] * 3 + ["unknown", "held"]) as mail,
              patch.object(agent_placement, "idle", return_value="completed") as staffing,
              patch.object(agent_initiative, "idle", return_value="completed") as volunteer):
            for _ in range(3):
                self.assertEqual(self.inbox.respond(argv, {slot: "chat"}), ["completed"])
            self.assertEqual(self.inbox.respond(argv, {slot: "chat"}), ["unknown"])
            self.assertEqual(online.Inbox().respond(argv, {slot: "all"}), ["held"])
            self.assertEqual(mail.call_count, 5)
            staffing.assert_not_called()
            volunteer.assert_not_called()

    def test_target_only_and_coalesced_during_response(self):
        first, second, _ = self.t.slots
        self.t.ask(0)
        self.t.ask(1)
        for _ in range(12):
            self.inbox.wake(first, "chat")
        self.inbox.wake("not-a-slot", "all")

        def responding(*args, **kwargs):
            self.inbox.wake(second, "chat")
            return "Checking.", (8, 1)

        self.model.side_effect = responding
        self.assertEqual(self.inbox.respond(self.argv, self.inbox.take()), ["completed"])
        self.assertEqual(self.model.call_count, 1)
        self.assertTrue(self.inbox.event.is_set())
        pending = self.inbox.take()
        self.assertEqual(pending, {first:"chat", second:"chat"})
        self.assertFalse(self.inbox.event.is_set())
        self.assertCountEqual(self.inbox.respond(self.argv, pending), ["idle", "completed"])
        self.assertEqual(self.inbox.respond(self.argv, self.inbox.take()), ["idle"])
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.inbox.event.is_set())
        self.assertCountEqual([m["identity"] for m in self.t.f.sent if m["action"] == "deliver"],
                              [a.identity for a in self.t.workers[:2]])

    def test_managed_group_listening_matches_cold_sweep_and_keeps_cli_choice(self):
        from studio import org_chat
        slot = self.t.slots[0]
        member = wire.receipt(self.t.workers[0])["member"]
        self.assertFalse(self.t.cfg.memory)
        with self.t.f.db() as db:
            room = org_chat.change(db, hiring.NOW, dict(action="create_group",
                title="Build notes", members=[member]))["group_id"]

        # The same optional mention can be read silently or answered. A slot
        # named explicitly on the CLI still follows its own --decide option.
        for source, body in (("sweep", ""), ("chat", ""), ("all", "I can check."), ("cli", "Noted.")):
            with self.subTest(source=source):
                with self.t.f.db() as db:
                    event = org_chat.post(db, hiring.NOW, dict(group_id=room, revision=1,
                        body=f"Build update {source}.", mentions=[member]))["event_id"]
                self.t.f.sent.clear()
                self.model.reset_mock()
                decision = json.dumps(dict(action="answer" if body else "read", text=body))
                self.model.return_value = (body if source == "cli" else decision), (8, 2)
                if source == "sweep":
                    states = self.t.sweep(exclude=self.t.slots[1:])
                elif source == "cli":
                    states = online.Inbox().respond([*self.argv, slot, "--mail"], {slot: "chat"})
                else:
                    states = online.Inbox().respond(self.argv, {slot: source})
                self.assertEqual(states, ["completed"])
                self.model.assert_called_once()
                options = self.model.call_args.kwargs
                self.assertIsNone(options.get("schema"))
                functions = actual_functions(options)
                if source == "cli":
                    # Local file work is private and independent of the
                    # explicit --decide group listening authority.
                    self.assertEqual(set(functions), {"local_file"})
                    self.assertNotIn("listen",functions)
                else:
                    self.assertIn("listen", functions)
                    self.assertEqual(functions["listen"]["properties"], {})
                self.assertEqual([(m["data"]["event"], m["data"]["body"]) for m in self.t.f.sent
                                  if m["action"] == "deliver"], [(event, body)])
        self.assertEqual(self.t.sweep(exclude=self.t.slots[1:]), ["idle"])

    def test_no_message_does_not_run_personal_goals_or_advance_another_slot(self):
        worker = self.t.workers[0]
        goal = worker.goal("Which build failed?", text="Build 17 failed.")
        self.t.ask(1)
        self.assertEqual(self.inbox.respond(self.argv, {self.t.slots[0]:"chat"}), ["idle"])
        self.model.assert_not_called()
        self.assertEqual(worker.inspect()["goals"][0]["state"], "ready")
        self.t.ask(0)
        self.assertEqual(self.inbox.respond(self.argv, {self.t.slots[0]:"chat"}), ["completed"])
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(worker.inspect()["goals"][0]["state"], "ready")
        self.assertTrue(goal)

    def test_no_authority_from_an_event(self):
        name = self.t.slots[0]
        self.t.ask(0)
        self.t.workers[0].pause()
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.t.workers[0].resume()
        self.assertEqual(self.inbox.respond([name], {name:"chat"}), [])
        self.model.assert_not_called()
        self.assertEqual(self.inbox.respond(self.argv, {name:"chat"}), ["completed"])
        self.model.assert_called_once()

    def test_name_appearing_on_cli_keeps_its_cli_access(self):
        name = self.t.slots[1]
        self.t.ask(1)
        self.assertEqual(self.inbox.respond([*self.argv, name], {name:"chat"}), [])
        self.model.assert_not_called()
        self.assertEqual(self.inbox.respond([*self.argv, name, "--mail"], {name:"chat"}), ["completed"])
        self.model.assert_called_once()

    def test_idle_reconnect_and_repeated_hint(self):
        name = self.t.slots[0]
        self.inbox.wake(name, "chat")
        self.inbox.wake(name, "work")
        self.assertEqual(self.inbox.take(), {name:"all"})
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.model.assert_not_called()

    def test_stop_while_waiting_discards_simultaneous_chat_wake(self):
        stop = threading.Event()
        self.t.ask(0)
        self.t.f.sent.clear()

        def interrupted(timeout):
            stop.set()
            self.inbox.wake(self.t.slots[0], "chat")
            return True

        with (patch.object(online, "Inbox", return_value=self.inbox),
              patch.object(self.inbox.event, "wait", side_effect=interrupted) as wait,
              patch.object(online.agent_stream, "Connections", return_value=nullcontext(None)),
              patch.object(agent_worker, "main", return_value=0), patch.object(Path, "write_text")):
            self.assertEqual(online.serve(self.argv, 3600, stop), 0)
        wait.assert_called_once()
        self.model.assert_not_called()
        self.assertEqual(self.t.f.sent, [])

    def test_chat_result_drains_additional_messages_without_timer(self):
        for index in range(3):
            self.t.ask(index)
        stop = threading.Event()
        names = self.t.slots
        links = Mock()
        def open_links(wake):
            for slot in names:
                wake(slot, "chat")
            return nullcontext(links)
        def answer(*args, **kwargs):
            if self.model.call_count == 3:
                stop.set()
            return "Checked.", (3, 2)
        self.model.side_effect = answer
        with (patch.object(online.agent_stream, "Connections", side_effect=open_links),
              patch.object(agent_worker, "main", return_value=0) as tick,
              patch.object(Path, "write_text") as health, patch("builtins.print")):
            guard = threading.Timer(5, stop.set)
            guard.start()
            try:
                self.assertEqual(online.serve(self.argv, 3600, stop), 0)
            finally:
                guard.cancel()
        self.assertEqual(self.model.call_count, 3)
        tick.assert_called_once()
        self.assertGreaterEqual(health.call_count, 2)


class SweepRecovery(TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.fleet=agent_cloud.Fleet(None,None)
        self.fleet.slot=lambda name:self.home/name
        self.agent=online.Agent.create(self.fleet.slot("worker"),"Local worker")
        self.enterContext(patch.object(online.agent_stream,"_connect",side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.object(online.agent_stream,"_connect_mailbox",side_effect=AssertionError("Stay offline.")))
        self.heartbeat=self.enterContext(patch.object(Path,"write_text"))

    def test_healthy_scheduler_recovers_after_transient_store_open_failure(self):
        self.agent.goal("What passed?",text="Linking passed. Packaging failed.")
        self.agent.goal("What failed?",text="Compile passed. Imaging failed.")
        stop=threading.Event()
        attempts=[]
        @contextmanager
        def deployment():
            attempts.append(len(attempts)+1)
            if len(attempts)==2:
                raise OSError("Synthetic temporary personal-store outage.")
            try: yield self.fleet
            finally:
                if len(attempts)==3: stop.set()
        with patch.object(agent_cloud,"deployment",deployment):
            self.assertEqual(online.serve(["worker"],0,stop),0)
        self.assertEqual(attempts,[1,2,3])
        self.assertEqual(self.heartbeat.call_count,2)
        self.assertEqual([g["state"] for g in online.Agent(self.fleet.slot("worker")).inspect()["goals"]],
                         ["completed","completed"])

    def test_failed_store_close_does_not_repeat_a_completed_model_step(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route="llama:offline",private=True,calls=5)
        self.agent.prefer("llama:offline")
        self.agent.goal("What passed?",text="Linking passed. Packaging failed.")
        self.agent.goal("What failed?",text="Compile passed. Imaging failed.")
        stop=threading.Event()
        attempts=[]
        @contextmanager
        def deployment():
            attempts.append(len(attempts)+1)
            yield self.fleet
            if len(attempts)==2:
                raise OSError("Synthetic lost connection during close.")
            if len(attempts)==3: stop.set()
        with patch.object(agent_cloud,"deployment",deployment), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                             return_value=("Checked.",(3,2))) as model:
            self.assertEqual(online.serve(["worker"],0,stop),0)
        self.assertEqual(attempts,[1,2,3])
        self.assertEqual(model.call_count,2)
        self.assertEqual(self.heartbeat.call_count,2)
        goals=online.Agent(self.fleet.slot("worker")).inspect()["goals"]
        self.assertEqual([g["state"] for g in goals],["completed","completed"])

    def test_persistent_store_failure_coalesces_hints_until_next_sweep(self):
        stop=threading.Event()
        inbox=online.Inbox()
        clock=[0]
        attempts=[]
        @contextmanager
        def deployment():
            attempts.append(clock[0])
            if len(attempts)>1:
                inbox.wake("worker","chat")
                if len(attempts)==3: stop.set()
                raise OSError("Synthetic temporary personal-store outage.")
            yield self.fleet
        def wait(seconds):
            clock[0]+=seconds
            return False
        with (patch.object(online,"Inbox",return_value=inbox),
              patch.object(online.agent_stream,"Connections",return_value=nullcontext(Mock())),
              patch.object(online.time,"monotonic",side_effect=lambda: clock[0]),
              patch.object(inbox.event,"wait",side_effect=wait),
              patch.object(stop,"wait",side_effect=wait) as backoff,
              patch.object(inbox,"respond") as respond,
              patch.object(agent_cloud,"deployment",deployment)):
            self.assertEqual(online.serve(["worker"],5,stop),0)
        self.assertEqual(attempts,[0,5,10])
        backoff.assert_called_once_with(5)
        respond.assert_not_called()
        self.assertEqual(inbox.take(),{"worker":"chat"})
        self.heartbeat.assert_called_once()

    def test_startup_deployment_failure_is_still_fatal(self):
        stop=threading.Event()
        with patch.object(agent_cloud,"deployment",side_effect=OSError("Synthetic startup outage.")) as deploy:
            self.assertEqual(online.serve(["worker"],0,stop),2)
        deploy.assert_called_once()
        self.heartbeat.assert_not_called()

    def test_invalid_deployment_settings_after_sweep_remain_fatal(self):
        stop=threading.Event()
        with patch.object(agent_cloud,"deployment",side_effect=[nullcontext(self.fleet),ValueError("Invalid settings")]) as deploy:
            self.assertEqual(online.serve(["worker"],0,stop),2)
        self.assertEqual(deploy.call_count,2)
        self.heartbeat.assert_called_once()


    def test_unexpected_sweep_body_failure_is_not_a_connection_retry(self):
        stop=threading.Event()
        with (patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.fleet)) as deploy,
              patch.object(online.Inbox,"sync",side_effect=[None,RuntimeError("Synthetic sweep failure")])):
            self.assertEqual(online.serve(["worker"],0,stop),2)
        self.assertEqual(deploy.call_count,2)
        self.heartbeat.assert_called_once()


class PaidWake(TestCase):
    def setup_worker(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(case.f.fleet)))
        self.enterContext(patch.object(wire, "https", return_value=case.h.send))
        return online.Inbox()

    def test_work_coalesced_with_resource_request_preserves_last_call_for_owner(self):
        r = resources.Resources()
        inbox = self.setup_worker(r)
        self.assertEqual(r.h.sweep(), "idle")
        agent_cloud.grant_model(r.f.agent, "fixture", hiring.pool.MODEL, value=hiring.pool.VALUES[0],
                                private=True, calls=3, input_rate=10, output_rate=5, budget_micros=50000)
        r.f.agent.prefer(hiring.pool.MODEL)
        r.model.side_effect = lambda *a, **kw: (r.model_answer(*a, **kw)[0], hiring.pool.USAGE)
        argv = [hiring.PARENT, "--mail-tools", "--resources", "owner",
                "--participate", "3", "--allow-paid-participation"]
        r.ask("Can we add one contributor?")
        self.assertEqual(inbox.respond(argv, {hiring.PARENT: "chat"}), ["ready"])
        inbox.wake(hiring.PARENT, "work")
        batch = inbox.take()
        self.assertEqual(batch, {hiring.PARENT: "all"})
        state = inbox.respond(argv, batch)
        self.assertEqual(r.model.call_count, 2)
        self.assertEqual(state, ["waiting"])
        self.assertEqual(r.h.sweep(), "completed")
        self.assertEqual(inbox.respond(argv, batch), ["completed"])
        self.assertEqual(r.model.call_count, 3)
        self.assertIn("receipt", r.calls[-1])
        self.assertEqual(r.answers(), [r.result])

    def paid_team(self, count=1):
        t = team.Team()
        inbox = self.setup_worker(t)
        t.cohort(count, grants=[hiring.PAID])
        return t, inbox, [hiring.PARENT, "--serve-resources", str(t.f.root / "team.json")]

    def rejoin(self, t, child):
        self.assertEqual(wire.call(child, "leave", {}, t.send)["state"], "left")
        with t.f.db() as db:
            token = hiring.org_arrivals.invite(db, hiring.NOW, batch=t.f.batch,
                                               identity=child.identity, public_key=wire.public_key(child))
        wire.join(child, token, dict(hiring.PROFILE, name=child.name), t.send)
        t.f.place()
        self.assertEqual(wire.call(child, "status", {}, t.send)["state"], "placed")

    def test_rejoined_child_cannot_use_previous_paid_placement_on_sync_or_hint(self):
        t, inbox, argv = self.paid_team(2)
        child, other = t.workers
        self.rejoin(t, child)
        t.ask(0)
        t.ask(1)
        t.f.sent.clear()
        args, slots, _, host = agent_worker.configuration(argv)
        inbox.links = Mock()
        inbox.links.take_mail.return_value = None
        inbox.sync(t.f.fleet, args, slots, host)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("Checked.", hiring.pool.USAGE)) as model:
            states = inbox.respond(argv, {name: "chat" for name in t.slots})
            self.assertEqual(model.call_count, 1)
        self.assertEqual(states, ["check slot", "completed"])
        connected = inbox.links.sync.call_args.args[1]
        self.assertIn(t.slots[1], connected)
        self.assertNotIn(t.slots[0], connected)
        self.assertEqual({m["identity"] for m in t.f.sent}, {other.identity})
        with child.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())

    def test_fallback_poll_after_wait_only_serves_original_placement(self):
        t, inbox, argv = self.paid_team(2)
        child, other = t.workers

        def waiting(name, agent):
            if name == t.slots[0]:
                self.rejoin(t, child)
                t.f.sent.clear()
            t.ask(t.slots.index(name))
            return None  # No signed push available. The normal path would poll.

        inbox.links = Mock()
        inbox.links.take_mail.side_effect = waiting
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("Checked.", hiring.pool.USAGE)) as model:
            self.assertEqual(inbox.respond(argv, {name: "all" for name in t.slots}), ["check slot", "completed"])
            self.assertEqual(t.sweep(), ["check slot", "idle"])
            model.assert_called_once()
        self.assertFalse(any(m["identity"] == child.identity for m in t.f.sent))
        self.assertEqual([m["identity"] for m in t.f.sent if m["action"] == "deliver"], [other.identity])
        with child.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())

    def test_replaced_grant_waits_for_a_new_wake(self):
        t, inbox, argv = self.paid_team()
        child, = t.workers
        t.ask(0)

        def replace(name, agent):
            agent_cloud.grant_pool(child, hiring.pool.LABEL, hiring.pool.MODEL, private=True, **hiring.pool.LIMITS)

        inbox.links = Mock()
        inbox.links.take_mail.side_effect = replace
        changes = {t.slots[0]: "chat"}
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("Checked.", hiring.pool.USAGE)) as model:
            inbox.respond(argv, changes)
            model.assert_not_called()
            self.assertEqual(online.Inbox().respond(argv, changes), ["completed"])
            model.assert_called_once()

    def test_rejoin_just_before_poll_blocks_sponsor_but_not_explicit_slot(self):
        t, inbox, argv = self.paid_team()
        child, = t.workers
        slot, = t.slots
        idle = online.agent_arrival_mail.idle

        def moved(*args, **kwargs):
            self.rejoin(t, child)
            t.ask(0)
            t.f.sent.clear()
            return idle(*args, **kwargs)

        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("Checked.", hiring.pool.USAGE)) as model:
            with patch.object(online.agent_arrival_mail, "idle", side_effect=moved):
                self.assertEqual(inbox.respond(argv, {slot: "work"}), ["check slot"])
            self.assertFalse(t.f.sent)
            model.assert_not_called()
            self.assertEqual(inbox.respond([slot, "--mail"], {slot: "chat"}), ["completed"])
            model.assert_called_once()

    def test_scheduled_personal_decision_rechecks_placement_before_charge(self):
        t, _, _ = self.paid_team()
        child, = t.workers
        child.goal("Which build passed?", text="Build 14 passed.")
        infer = agent_inference.infer

        def moved(*args, **kwargs):
            self.rejoin(t, child)
            return infer(*args, **kwargs)

        answer = agent_models.NativeTurn("Build 14.")
        with patch.object(agent_inference, "infer", side_effect=moved) as decision, \
                patch.object(agent_models, "complete", return_value=(answer, hiring.pool.USAGE)) as model:
            self.assertEqual(t.sweep(), ["held"])
            decision.assert_called_once()
            model.assert_not_called()
        with child.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())

    def test_alternate_account_cannot_follow_worker_to_new_placement(self):
        t = team.Team()
        self.setup_worker(t)
        pool = hiring.pool
        self.enterContext(patch.dict(os.environ, AGENT_MODEL_POOLS=json.dumps(
            {pool.LABEL: dict(provider="openai", accounts=pool.NAMES)})))
        t.cohort(2, grants=[hiring.PAID])
        for i, agent in enumerate(t.workers):
            agent.goal("Which build passed?", text="Build %d passed." % i)
        attempts = []

        def send(route, prompt, **kwargs):
            i = int("Build 1 passed." in prompt)
            attempts.append(i)
            if attempts.count(i) == 1:
                if i == 0:
                    self.rejoin(t, t.workers[i])
                raise agent_model_pool.Refused("Busy", retry=True)
            return agent_models.NativeTurn("Checked."), pool.USAGE

        with patch.object(agent_models, "complete", side_effect=send):
            self.assertEqual(t.sweep(parallel=1), ["failed", "completed"])
        self.assertEqual(attempts, [0, 1, 1])
        for agent, expected in zip(t.workers, [(1, 0), (2, 7)]):
            with agent.store() as db:
                self.assertEqual(tuple(db.execute("SELECT dispatches,cost FROM agent_model_runs").fetchone()), expected)
