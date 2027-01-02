"""Real signed exchanges between two temporary stores, with no services."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_inference, agent_models
from studio import org_arrivals, org_arrival_mail as server, org_chat, org_formation, org_replies, org_shared_work, org_store as store
from studio import organization
from studio.agent import Agent
from tests.native_pg_fixture import native_workspace, reopen_workspace
from tests.native_work_fixture import NativeMemoryFixture


QUESTION = "Which build failed?\nBuild 1 passed. Build 2 failed."


class Mail(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.now = 1_800_000_000
        self.path = self.enterContext(native_workspace("demo",now=self.now))
        self.swarm = SimpleNamespace(db_path=self.path, model_provider="local")
        self.agent = Agent.create(directory / "agent", "Leo Grey")
        self.requests = []
        with store.database(self.path, write=True) as db:
            self.assertEqual(server.external(db), set())
            token = org_arrivals.invite(db, self.now)
        profile = dict(name="Leo Grey", role="Analyst", region="Global",
                       qualifications="Release checks", introduction="I compare build logs.")
        agent_arrival.join(self.agent, token, profile, self.exchange)
        self.assertRaises(ValueError, mail.poll, self.agent, self.exchange)
        with store.database(self.path, write=True) as db:
            offer = org_formation.packet(db, "", self.now)
            lead = next(m for m in offer["leads"] if m["sector"] == "engineering" and m["depth"] == 1)
            place = dict(application=offer["applications"][0]["application"], manager=lead["manager"],
                         rank="staff", role=profile["role"], sector=lead["sector"])
            decision = org_formation.apply(db, "", self.now, dict(placements=[place]))
            self.actor = decision["members"][0]["member"]
            goal=store.settings(db)["goal"]
            org_shared_work.change(db,self.now,goal,False,initial=True)
            org_shared_work.change(db,self.now,goal,True)
            self.assertEqual(server.external(db), {self.actor})

    def exchange(self, request):
        self.requests.append(request)
        with store.database(self.path, write=True) as db:
            return org_arrivals.exchange(db, self.now, request, handler=server.handle)

    def action(self, action, **options):
        self.now += 1
        with store.database(self.path) as db:
            version = store.settings(db)["version"]
        payload = dict(action=action, request_id=str(self.now), version=version, **options)
        return organization.act(self.swarm, payload, now=self.now)

    def owner(self, body=QUESTION, **options):
        return self.action("message", member_id=options.pop("member_id", self.actor),
                           body=body, **options)["event_id"]

    def room(self):
        return self.action("create_group", members=[self.actor, "engineering"],
                           title="Unrelated room heading")["group_id"]

    def ask(self, room, body="@Leo Grey " + QUESTION, revision=1):
        return self.action("group_message", group_id=room, revision=revision, body=body)["event_id"]

    def reopen(self):
        self.path = self.swarm.db_path = reopen_workspace(self,self.path)
        self.agent = Agent(self.agent.path)

    def messages(self):
        return mail.poll(self.agent, self.exchange)["result"]["messages"]

    def history(self):
        with store.database(self.path) as db:
            return org_chat.history(db, self.now, "dm:"+self.actor)["items"]

    def test_personal_worker_and_lost_delivery(self):
        self.agent.remember("A personal annotation that must not leave this store.")
        first, second = self.owner(), self.owner("Which package did you use?")
        def lose(request):
            answer = self.exchange(request)
            if request["action"] == "deliver":
                raise TimeoutError
            return answer
        self.assertRaises(TimeoutError, mail.run_one, self.agent, lose)
        self.reopen()
        self.assertEqual([m["id"] for m in self.messages()], [second])
        answer = self.history()[-1]
        self.assertEqual((answer["answers"], answer["body"]), ([first], "Build 2 failed."))
        self.assertEqual(mail.deliver(self.agent, first, answer["body"], self.exchange)["result"]["event"],
                         answer["id"])
        self.assertRaises(ValueError, mail.deliver, self.agent, first, "A different reply.", self.exchange)
        self.assertEqual(len(self.history()), 3)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        with store.database(self.path) as db:
            self.assertFalse(db.table_exists("org_turns"))
        self.assertEqual(set(self.requests[-1]["data"]), {"event", "body", "source"})
        for value in ("local:extractive", "personal annotation", "cost_micros", "usage_ref", "api_key"):
            self.assertNotIn(value, str(self.requests))

    def test_historical_partial_delivery_never_reaches_signed_acknowledgement(self):
        prior=self.owner("Partially read by a historical hosted worker.")
        current=self.owner("A separate current owner question.")
        offered={m["id"]:m["source"] for m in self.messages()}
        self.assertIn(prior,offered)
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_delivery VALUES(%s,%s,%s)",(prior,1,"Retained old cursor"))
        self.reopen()
        self.assertEqual([m["id"] for m in self.messages()],[current])
        # Even an older worker retaining the original offered source cannot
        # complete that partial historical packet or advance its old cursor.
        self.assertRaises(ValueError,mail.deliver,self.agent,prior,"Stale answer.",self.exchange,
                          source=offered[prior])
        result=mail.deliver(self.agent,current,"Current answer.",self.exchange,source=offered[current])
        self.reopen()
        self.assertEqual(mail.deliver(self.agent,current,"Current answer.",self.exchange,
                                     source=offered[current])["result"],result["result"])
        self.assertEqual(self.messages(),[])
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT position,takeaway FROM org_delivery WHERE event_id=%s",(prior,)).fetchone()),(1,"Retained old cursor"))
            self.assertEqual([tuple(r) for r in db.execute("SELECT id,unread FROM org_events WHERE id IN (%s,%s) ORDER BY id",(prior,current))],[(prior,1),(current,0)])
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation LIKE 'reply:%'").fetchone()[0],1)

    def test_cold_model_answer_before_delivery_and_no_unknown_retry(self):
        self.owner()
        def lose(request):
            if request["action"] == "deliver":
                raise TimeoutError
            return self.exchange(request)
        self.assertRaises(TimeoutError, mail.run_one, self.agent, lose)
        self.reopen()
        with patch.object(agent_models, "complete", side_effect=TimeoutError) as send:
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "delivered")
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "idle")
            send.assert_not_called()
            second = self.owner()
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "unknown")
            self.reopen()
            self.assertEqual(mail.run_one(self.agent, self.exchange, route="bm25:passages")["state"], "unknown")
            self.assertEqual([m["id"] for m in self.messages()], [second])
            send.assert_called_once()

    def test_paused_and_stopped(self):
        event = self.owner()
        self.agent.pause()
        self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "paused")
        self.agent.resume()
        old, = self.messages()
        self.assertEqual(old["id"],event)
        with store.database(self.path, write=True) as db:
            org_shared_work.change(db,self.now,store.settings(db)["goal"],False)
        paused, = self.messages()
        self.assertTrue(paused["conversation_only"])
        self.assertEqual(paused["id"],event)
        self.assertNotEqual(paused["source"],old["source"])
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Reply", self.exchange,source=old["source"])
        mail.post(self.agent, "coordinator", "Question", self.exchange, operation="q")
        with store.database(self.path, write=True) as db:
            org_shared_work.change(db,self.now,store.settings(db)["goal"],True)
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Old run", self.exchange)
        self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "delivered")

    def test_owner_correction_during_inference(self):
        original = self.owner("The Cypress budget is 0.250 SYS.")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route="llama:test", private=True)
        def amend(*args, **kwargs):
            self.owner("Use 0.125 SYS instead.", reply_to=original, supersedes=original)
            return "The budget is 0.250 SYS.", (4, 7)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=amend):
            self.assertEqual(mail.run_one(self.agent, self.exchange, route="llama:test")["state"], "held")
        self.assertNotIn("deliver", [r["action"] for r in self.requests])
        self.reopen()
        self.assertTrue(all(r["member_id"] == "owner" for r in self.history()))
        self.assertEqual([m["body"] for m in self.messages()], ["Use 0.125 SYS instead."])

    def test_post_and_receive_answer_without_automatic_ping_pong(self):
        def post(to, body="Could you check the guide?", transport=None):
            return mail.post(self.agent, to, body, transport or self.exchange,
                             operation="guide-1", needs_reply=True)["result"]["event"]
        def lose(request):
            self.exchange(request)
            raise TimeoutError
        self.assertRaises(TimeoutError, post, "coordinator", transport=lose)
        self.reopen()
        event = post("coordinator")
        self.assertRaises(ValueError, post, "engineering")
        self.assertRaises(ValueError, post, "coordinator", body="Changed")
        with store.database(self.path, write=True) as db:
            reply = store.event(db, self.now, "coordinator", "handoff", "Checked", "Page three.",
                                peer=self.actor, notify=True, reply_to=event)
            self.assertTrue(org_replies._answered(db, self.now, event, "coordinator", reply))
            self.assertEqual(len(org_chat.history(db, self.now, org_chat.pair(self.actor, "coordinator"))["items"]), 2)
        self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "idle")
        self.assertEqual([m["id"] for m in self.messages()], [reply])
        self.assertRaises(ValueError, mail.deliver, self.agent, reply, "Another message", self.exchange)
        self.assertEqual(mail.deliver(self.agent, reply, "", self.exchange)["result"]["state"], "read")
        self.assertEqual(self.messages(), [])

    def test_handoff_matches_only_its_source(self):
        unrelated = self.owner()
        with store.database(self.path, write=True) as db:
            origin = store.event(db, self.now, "owner", "message", "Owner direction",
                                 "Ask Leo to review the guide.", peer="engineering", notify=True)
            handoff = store.event(db, self.now, "engineering", "handoff", "Review", "Which chapter?",
                                  peer=self.actor, notify=True)
            org_replies._save(db, handoff, self.actor, None, {"event": origin})
        self.assertEqual([m["id"] for m in self.messages()], [unrelated, handoff])
        self.reopen()
        sent = mail.deliver(self.agent, handoff, "Third.", self.exchange)["result"]["event"]
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT peer_id,reply_to FROM org_events WHERE id=%s", (sent,)).fetchone()),
                             ("engineering", handoff))
            self.assertEqual(tuple(db.execute("SELECT question,answer FROM org_chat_routes WHERE event=%s",
                                               (handoff,)).fetchone()), (origin, sent))
        self.assertEqual([m["id"] for m in self.messages()], [unrelated])
        self.assertEqual(len(self.history()), 1)

    def test_consumed_simulated_and_wrong_recipient(self):
        first, second = self.owner(), self.owner("What version?")
        other = self.owner("Another person's DM.", member_id="engineering")
        messages = self.messages()
        self.assertEqual([m["id"] for m in messages], [first, second])
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_events SET unread=0 WHERE id=%s", (first,))
            db.execute("INSERT INTO org_simulated_events VALUES(%s)", (second,))
        self.assertEqual(self.messages(), [])
        for key in (first, second, other):
            data = dict(event=key, body="Hello", source=messages[0]["source"])
            self.assertRaises(ValueError, agent_arrival.call, self.agent, "deliver", data, self.exchange)
        self.assertEqual(len(self.history()), 2)

    def test_permissions_and_departure(self):
        result = mail.poll(self.agent, self.exchange)["result"]
        self.assertEqual({r["id"] for r in result["contacts"]}, {"engineering", "coordinator"})
        for recipient in ("owner", "marketing", self.actor, "unknown"):
            self.assertRaises(ValueError, mail.post, self.agent, recipient, "Hi", self.exchange, operation="a")
        self.owner()
        self.messages()
        self.assertEqual(agent_arrival.call(self.agent, "leave", {}, self.exchange)["state"], "left")
        self.reopen()
        self.assertRaises(ValueError, self.messages)
        self.assertRaises(ValueError, mail.post, self.agent, "engineering", "Hi", self.exchange, operation="a")
        with store.database(self.path) as db:
            self.assertFalse(store.member(db, self.actor, active=False)["active"])
            self.assertIn(self.actor, server.external(db))
            self.assertEqual(server.external(db,[self.actor,"engineering","unknown"]),{self.actor})
            self.assertEqual(server.external(db,["engineering"]),set())
            self.assertTrue(server.any_external(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0], 42)
        # An archived-only independent member still determines the historic
        # shared-work display, even though current roster cards are hosted.
        from studio import cloud_view
        snapshot=cloud_view.snapshot(self.swarm,self.now,owner=True)
        self.assertIn("shared_work",snapshot)
        self.assertFalse(any(m.get("independent") for m in snapshot["members"]))


    def test_private_handoff_does_not_export_its_owner_origin(self):
        original = self.owner("The Cypress budget is 0.250 SYS.", member_id="engineering")
        with store.database(self.path, write=True) as db:
            check = store.event(db, self.now, "engineering", "handoff", "Budget", "Which chart?",
                                peer=self.actor, notify=True)
            org_replies._save(db, check, self.actor, None, {"event": original})
        inbox = self.messages()
        self.assertEqual([m["id"] for m in inbox], [check])
        self.assertNotIn("Cypress", str(inbox))
        self.owner("Use 0.125 SYS instead.", member_id="engineering", reply_to=original, supersedes=original)
        self.assertRaises(ValueError, mail.deliver, self.agent, check, "First chart", self.exchange)
        self.assertEqual(self.messages(), [])

    def test_nested_private_origin_correction_retires_pending_and_receipt(self):
        original = self.owner("Secret Cypress budget is 0.250 SYS.", member_id="engineering")
        with store.database(self.path, write=True) as db:
            upstream = store.event(db, self.now, "engineering", "handoff", "Budget", "First question?",
                                   peer="coordinator", notify=True)
            org_replies._save(db, upstream, "coordinator", None, {"event": original})
            check = store.event(db, self.now, "coordinator", "handoff", "Chart", "Which chart?",
                                peer=self.actor, notify=True)
            org_replies._save(db, check, self.actor, None, {"event": upstream})
        self.assertEqual([m["id"] for m in self.messages()], [check])
        self.assertNotIn("Cypress", str(self.messages()))
        result = mail.deliver(self.agent, check, "First chart", self.exchange)["result"]["event"]
        with store.database(self.path) as db:
            self.assertIn(check, [r["event"] for r in org_replies.pending(db, self.now, actor="coordinator")])
        self.owner("Use 0.125 SYS instead.", member_id="engineering", supersedes=original)
        with store.database(self.path) as db:
            self.assertNotIn(check, [r["event"] for r in org_replies.pending(db, self.now, actor="coordinator")])
            self.assertEqual(db.execute("SELECT answer FROM org_chat_routes WHERE event=%s", (check,)).fetchone()[0], result)
        self.assertRaises(ValueError, mail.deliver, self.agent, check, "First chart", self.exchange)
        self.assertNotIn("Cypress", str(self.requests))

    def test_no_new_destination_after_leave_and_rejoin_during_inference(self):
        self.owner()
        def move(*args, **kwargs):
            agent_arrival.call(self.agent, "leave", {}, self.exchange)
            with store.database(self.path, write=True) as db:
                token = org_arrivals.invite(db, self.now)
            agent_arrival.join(self.agent, token, self.requests[0]["data"], self.exchange)
            return "Do not share this answer with the new application.", (4, 7)
        with patch.object(agent_models, "complete", side_effect=move):
            self.assertRaises(ValueError, mail.run_one, self.agent, self.exchange)
        self.assertEqual([r["action"] for r in self.requests][-2:], ["leave", "join"])
        self.assertNotIn("Do not share", str(self.requests))
        self.assertEqual(len(self.history()), 1)

    def test_personal_private_grant_required(self):
        self.owner()
        with store.database(self.path) as db:
            self.assertFalse(db.table_exists("org_turns"))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route="llama:test", private=False)
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(mail.run_one(self.agent, self.exchange, route="llama:test")["state"], "held")
            model.assert_not_called()
        self.assertEqual(len(self.messages()), 1)

    def test_lead_must_transfer_and_sponsored_disconnect_preserves_roster(self):
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_members SET rank='manager' WHERE id=%s", (self.actor,))
            store.hire(db, self.now, store.member(db, self.actor), "staff", "Elena")
        with self.assertRaisesRegex(ValueError, "Transfer"):
            agent_arrival.call(self.agent, "leave", {}, self.exchange)
        self.assertEqual(agent_arrival.call(self.agent, "status", {}, self.exchange)["state"], "placed")
        colleague = Agent.create(self.agent.path.with_name("other"), "Mika Soren")
        with store.database(self.path, write=True) as db:
            token = org_arrivals.invite(db, self.now, sponsor="engineering", identity=colleague.identity,
                                        public_key=agent_arrival.public_key(colleague))
        profile = dict(self.requests[0]["data"], name="Mika Soren")
        agent_arrival.join(colleague, token, profile, self.exchange)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_arrivals SET member=sponsor,state='placed' WHERE sponsor='engineering'")
        event = self.owner(member_id="engineering")
        self.assertEqual(mail.run_one(colleague, self.exchange)["event"], event)
        self.assertEqual(agent_arrival.call(colleague, "leave", {}, self.exchange)["state"], "left")
        with store.database(self.path) as db:
            self.assertTrue(store.member(db, "engineering")["active"])
            self.assertEqual(server.external(db), {self.actor})

    def test_local_pause_after_final_check_keeps_the_answer_private(self):
        self.owner()
        polls = 0
        def pause(request):
            nonlocal polls
            if request["action"] == "poll":
                polls += 1
                if polls == 2:
                    self.agent.pause()
            return self.exchange(request)
        self.assertEqual(mail.run_one(self.agent, pause)["state"], "paused")
        self.assertNotIn("deliver", [r["action"] for r in self.requests])
        self.agent.resume()
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "delivered")
            model.assert_not_called()

    def test_intervening_stop_start_does_not_replay_a_completed_model_turn(self):
        event = self.owner()
        def restart(*args, **kwargs):
            with store.database(self.path, write=True) as db:
                goal=store.settings(db)["goal"]
                org_shared_work.change(db,self.now,goal,False)
                org_shared_work.change(db,self.now,goal,True)
            return "Early answer.", (4, 7)
        with patch.object(agent_models, "complete", side_effect=restart) as send:
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "held")
            self.reopen()
            self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "held")
            send.assert_called_once()
        self.assertNotIn("deliver", [r["action"] for r in self.requests])
        request, = self.messages()
        mail.deliver(self.agent, event, "Checked again after restart.", self.exchange, source=request["source"])
        self.assertEqual(self.history()[-1]["body"], "Checked again after restart.")

    def test_reply_link_does_not_share_unaddressed_posts_or_restore_prior_stay(self):
        room = self.room()
        unrelated = self.ask(room, "@Mika Soren A different task about Ginkgo.")
        self.action("group_message", group_id=room, revision=1, body="@Leo Grey Any thoughts?",
                    reply_to=unrelated)
        request, = self.messages()
        self.assertEqual(request.get("reply_to"), unrelated)
        self.assertNotIn("quote", request)
        self.assertNotIn("Ginkgo", str(request))
        mail.deliver(self.agent, request["id"], "", self.exchange)
        first = self.ask(room, "@Leo Grey Are there enough chairs?")
        self.messages()
        mail.deliver(self.agent, first, "", self.exchange)
        event = self.action("group_message", group_id=room, revision=1, body="@Leo Grey How many?",
                            reply_to=first)["event_id"]
        request, = self.messages()
        self.assertIn("chairs", request["quote"]["text"])
        self.action("remove_group", group_id=room, revision=1, members=[self.actor])
        self.action("add_group", group_id=room, revision=2, members=[self.actor])
        self.assertEqual(self.messages(), [])
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Twelve.", self.exchange)

    def test_signed_group_worker_and_private_mail_keep_separate_audiences(self):
        room = self.room()
        first = self.ask(room, "@Mika Soren An unrelated question?")
        question = self.ask(room)
        self.agent.remember("Private personal statement")
        self.reopen()
        request, = self.messages()
        self.assertEqual((request["kind"], request["group_id"], request["id"]), ("group", room, question))
        # The signed room name is visible source metadata. No part of the
        # other member's question belongs in this addressed request.
        facts = dict(request["observation"])
        self.assertEqual(facts.pop("title"), "Unrelated room heading")
        self.assertNotIn("unrelated", str(dict(request, observation=facts)).casefold())
        self.assertNotIn("Mika Soren", str(request))
        self.assertEqual(request["body"], "@Leo Grey " + QUESTION)
        direct = self.owner("Private owner question?")
        self.assertEqual([m["id"] for m in self.messages()], [direct])
        mail.deliver(self.agent, direct, "Private owner reply.", self.exchange)
        with patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            result = mail.run_one(self.agent, self.exchange)
            self.assertNotIn("private", model.call_args.args[1].casefold())
            self.assertNotIn("unrelated", model.call_args.args[1].casefold())
        self.assertEqual((result["state"], result["event"]), ("delivered", question))
        self.reopen()
        self.assertEqual(self.messages(), [])
        self.assertEqual([m["id"] for m in self.history() if m["member_id"] == "owner"], [direct])
        with store.database(self.path) as db:
            thread = org_chat.history(db, self.now, f"group:{room}")
            answer = thread["items"][-1]
            self.assertEqual((answer["id"], answer["member_id"], answer["body"]),
                             (result["reply"], self.actor, "Build 2 failed."))
            self.assertEqual((answer["reply_to"], answer["answers"]), (question, [question]))
            self.assertEqual(thread["group"]["status"]["waiting"], ["engineering"])
            self.assertEqual([r["event"] for r in org_replies.pending(db, self.now)], [first])
            self.assertLess(db.execute("SELECT seen FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                                       (room, self.actor)).fetchone()[0], first)
            self.assertFalse(db.table_exists("org_turns"))

    def test_group_read_retries_without_speaking_or_acknowledging_a_neighbour(self):
        room = self.room()
        other = self.ask(room, "@Mika Soren How is it going?")
        event = self.ask(room, "@Leo Grey Heads up.")
        message, = self.messages()
        self.assertTrue(message["can_acknowledge"])
        self.assertEqual(message["as_member"], {"name": "Leo Grey", "role": "Analyst"})

        def lose(request):
            self.exchange(request)
            raise TimeoutError

        self.assertRaises(TimeoutError, mail.deliver, self.agent, event, "", lose)
        self.reopen()
        self.assertEqual(mail.deliver(self.agent, event, "", self.exchange)["result"],
                         {"state": "read", "event": event})
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Late answer", self.exchange)
        self.assertEqual(self.messages(), [])
        with store.database(self.path) as db:
            self.assertEqual([r["event"] for r in org_replies.pending(db, self.now)], [other])
            room_log = org_chat.history(db, self.now, f"group:{room}")
            self.assertEqual([m["id"] for m in room_log["items"]], [other, event])
            self.assertFalse(any(m.get("answers") for m in room_log["items"]))
            self.assertLess(db.execute("SELECT seen FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                                       (room, self.actor)).fetchone()[0], other)
        self.action("remove_group", group_id=room, revision=1, members=[self.actor])
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "", self.exchange)
        direct = self.owner()
        self.assertNotIn("can_acknowledge", self.messages()[0])
        self.assertRaises(ValueError, mail.deliver, self.agent, direct, "", self.exchange)

    def test_exact_group_reply_receipt_measures_unrelated_current_roster(self):
        from studio import org_agent_history, org_roster
        from studio.agent_store import digest
        from tests.native_signed_checks import measured, assert_read_only

        room = self.room()
        secret = self.owner("Private decision about shipping.", member_id="engineering")
        with store.database(self.path, write=True) as db:
            post = org_chat.post(db, self.now, dict(group_id=room, revision=1, body="@Leo Grey Status?"),
                                 actor="engineering", question={"event": secret})
        event = post["event_id"]
        self.assertEqual([m["id"] for m in self.messages()], [event])
        sent = mail.deliver(self.agent, event, "Build checked.", self.exchange)["result"]["event"]
        original=next(r for r in reversed(self.requests) if r["action"]=="deliver" and r["data"]["event"]==event)
        checksum=digest(original["data"])
        names=org_agent_history._names

        def sample(label, field):
            projections=[]
            def observe(db, *, actor=None, ids=None):
                work,sql=[],[]
                with measured(db,work=work,sql=sql):
                    result=names(db,actor=actor,ids=ids)
                assert_read_only(sql)
                projections.append((actor,ids,len(result),sum(work)))
                return result
            with patch.object(org_agent_history,"_names",side_effect=observe):
                result=agent_arrival.call(self.agent,"poll",{field:event,"checksum":checksum},self.exchange)["result"]
            print("GROUP_EXACT_RECEIPT_ROSTER",label,field,projections,flush=True)
            self.assertEqual(result["event"],sent)
            observation=result["observation"]
            self.assertEqual((observation["id"],observation["sender"],observation["name"],
                              observation["thread"],observation["text"],observation["reply_to"]),
                             (sent,self.actor,"Leo Grey",f"group:{room}","Build checked.",event))
            self.assertNotIn("Private decision",str(result))
            self.assertNotIn("Unrelated current worker",str(result))
            return result,projections

        small=[sample("small",field) for field in ("receipt","delivered")]
        self.assertEqual(small[0][0],small[1][0])
        with store.database(self.path,write=True) as db:
            db.executemany(org_roster._INSERT,((f"other-receipt-{i:05d}","coordinator","studio","staff",
                f"Unrelated current worker {i}","Reviewer","Global","","",self.now) for i in range(4096)))
            db.execute("ANALYZE org_members")
        dense=[sample("dense",field) for field in ("receipt","delivered")]
        for before,after in zip(small,dense):
            self.assertEqual(before[0],after[0])
            self.assertEqual(len(before[1]),len(after[1]))
            self.assertTrue(before[1])
            self.assertTrue(all(row[:2]==(self.actor,[sent]) for row in after[1]))
            self.assertEqual([r[:3] for r in before[1]],[r[:3] for r in after[1]])
            self.assertTrue(all(r[2]<=3 for r in after[1]))
            for sparse,loaded in zip(before[1],after[1]):
                self.assertLessEqual(loaded[3],2*sparse[3]+128)
        self.assertEqual(agent_arrival.call(self.agent,"poll",dict(receipt=event,checksum="0"*64),self.exchange)["result"],{"event":0})
        self.action("remove_group",group_id=room,revision=1,members=[self.actor])
        for field in ("receipt","delivered"):
            self.assertEqual(agent_arrival.call(self.agent,"poll",{field:event,"checksum":checksum},self.exchange)["result"],{"event":0})

    def test_group_retry_after_commit_and_removal(self):
        room = self.room()
        event = self.ask(room, "@Leo Grey @Mika Soren Which version?")
        self.messages()
        def lose(request):
            self.exchange(request)
            raise TimeoutError
        self.assertRaises(TimeoutError, mail.deliver, self.agent, event, "Version 7.", lose)
        self.reopen()
        sent = mail.deliver(self.agent, event, "Version 7.", self.exchange)["result"]["event"]
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Changed.", self.exchange)
        with store.database(self.path) as db:
            self.assertEqual([tuple(r) for r in db.execute(
                "SELECT member,answer FROM org_chat_routes WHERE event=%s ORDER BY member", (event,))],
                [("engineering", None), (self.actor, sent)])
            self.assertEqual(len(org_chat.history(db, self.now, f"group:{room}")["items"]), 2)
            self.assertEqual(db.execute("SELECT seen FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                                        (room, self.actor)).fetchone()[0], event)
        self.action("remove_group", group_id=room, revision=1, members=[self.actor])
        self.assertRaises(ValueError, mail.deliver, self.agent, event, "Version 7.", self.exchange)

    def test_group_roster_change_between_poll_and_commit_requires_recheck(self):
        room = self.room()
        event = self.ask(room)
        def change(request):
            if request["action"] == "deliver":
                self.action("add_group", group_id=room, revision=1, members=["protocol"])
            return self.exchange(request)
        self.assertRaises(ValueError, mail.run_one, self.agent, change)
        self.reopen()
        self.assertEqual(mail.run_one(self.agent, self.exchange)["state"], "held")
        request, = self.messages()
        self.assertEqual(request["revision"], 2)
        with store.database(self.path) as db:
            self.assertEqual(len(org_chat.history(db, self.now, f"group:{room}")["items"]), 1)
        with self.assertRaisesRegex(ValueError, "source"):
            mail.deliver(self.agent, event, "For the old audience.", self.exchange)
        mail.deliver(self.agent, event, "For the new audience.", self.exchange, source=request["source"])
        self.assertEqual(self.messages(), [])

    def test_group_stop_holds_and_membership_gap(self):
        room = self.room()
        old = self.ask(room)
        original, = self.messages()
        # Retired hosted stop cannot edit explicit sharing; pause rotates
        # the source while preserving the signed conversation-only offer.
        self.assertRaises(ValueError,self.action,"stop")
        with store.database(self.path,write=True) as db:
            org_shared_work.change(db,self.now,store.settings(db)["goal"],False)
        paused, = self.messages()
        self.assertTrue(paused["conversation_only"])
        self.assertEqual(paused["id"],old)
        self.assertNotEqual(paused["source"],original["source"])
        self.assertRaises(ValueError, mail.deliver, self.agent, old, "Stale", self.exchange,source=original["source"])
        with store.database(self.path, write=True) as db:
            org_shared_work.change(db,self.now,store.settings(db)["goal"],True)
        self.assertRaises(ValueError, mail.deliver, self.agent, old, "Stale", self.exchange)
        self.assertEqual(self.messages()[0]["id"], old)
        self.action("remove_group", group_id=room, revision=1, members=[self.actor])
        self.action("add_group", group_id=room, revision=2, members=[self.actor])
        self.reopen()
        self.assertEqual(self.messages(), [])
        self.assertRaises(ValueError, mail.deliver, self.agent, old, "Stale", self.exchange)
        fresh = self.ask(room, revision=3)
        self.assertEqual([m["id"] for m in self.messages()], [fresh])

    def test_group_handoff_returns_to_the_room_without_disclosing_the_private_origin(self):
        room = self.room()
        origin = self.owner("Private decision about shipping.", member_id="engineering")
        with store.database(self.path, write=True) as db:
            post = org_chat.post(db, self.now, dict(group_id=room, revision=1, body="@Leo Grey Status?"),
                                 actor="engineering", question={"event": origin})
        request, = self.messages()
        self.assertEqual(request["id"], post["event_id"])
        self.assertNotIn("Private decision", str(request))
        sent = mail.deliver(self.agent, request["id"], "Build checked.", self.exchange)["result"]["event"]
        with store.database(self.path) as db:
            waiting, = org_replies.pending(db, self.now, actor="engineering")
            self.assertEqual((waiting["answer"], waiting["question"]), (sent, origin))
            self.assertEqual(org_chat.history(db, self.now, f"group:{room}")["items"][-1]["body"], "Build checked.")
            self.assertEqual(len(org_chat.history(db, self.now, "dm:engineering")["items"]), 1)
