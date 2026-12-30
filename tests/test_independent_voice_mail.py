"""Signed private memory, an admitted Meet and a private Live call. No remote services."""
from dataclasses import replace
from importlib.util import find_spec
import asyncio
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, cloud, cloud_live_chat, cloud_meet, cloud_operator_live, cloud_voice as voice
from studio import org_agent_history, org_knowledge, org_store as store, org_voice_access
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_memory_mail as mail, test_independent_voice as calls
from tests.test_agent_mail_context import decision
from tests import test_meet_queue as queue, meet_fixtures as attendance
from tests.meet_legacy_fixture import seed, seed_private


@skipUnless(find_spec("agents"), "Voice setup needs the hosted SDK.")
class VoiceMail(TestCase):
    # Exercise the same async socket and correlated acknowledgements as hosted DMs.
    ack = queue.GuidanceTiming.ack

    def pump(self):
        asyncio.run(queue.GuidanceTiming.pump(self))

    def setUp(self):
        w = self.worker = setup_fixture(self,mail.OwnerMemory())
        self.p, self.f, self.model = w.p, w.f, w.model
        self.actor = self.f.member
        self.enterContext(patch("time.time", side_effect=lambda:self.p.now))
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1", STUDIO_LIVE_OPERATOR=""))
        s = self.service = self.p.service
        s.config.model = "offline"
        s.swarm.org_deployment = s.config.deployment
        s.swarm.org_index = SimpleNamespace(query=lambda q:None)
        s.vault = SimpleNamespace(metadata=lambda:dict(configured=True,revision=1))
        s.pool = self.p.path.pool
        self.route = self.operator()
        self.sent, self.frames = [], []

    def voice(self, enabled):
        return agent_arrival.voice(self.f.a, self.p.exchange, enabled=enabled, worker=True,meet=True, approver=self.p.agent)

    def operator(self):
        # Use two actual signing slots and a synthetic host, without a Studio provider.
        if hasattr(self, "route"):
            return self.route
        self.service.config.model = ""
        self.service.vault.metadata = lambda:dict(configured=False, revision=1)
        self.enterContext(patch.dict(os.environ, STUDIO_LIVE_OPERATOR="synthetic"))
        route = self.enterContext(patch.object(cloud_operator_live, "route", return_value="a"*64))
        key = agent_arrival.public_key(self.p.agent, create=False)
        self.enterContext(patch.object(cloud_operator_live, "operator", return_value=key))
        self.assertTrue(agent_arrival.voice(self.f.a,self.p.exchange,enabled=True,worker=True,meet=True,approver=self.p.agent)["enabled"])
        return route

    def chat(self):
        response = cloud.Service.owner_action(self.service, "messages", {}, self.actor)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.body)

    def dm(self, body, **extra):
        self.p.now += 1
        with self.p.db() as db:
            version = store.settings(db)["version"]
        data = dict(body=body, member_id=self.actor, meet_reference=self.chat()["meet"]["reference"],
                    version=version, request_id="dm-"+str(self.p.now), **extra)
        response = cloud.Service.owner_action(self.service, "message", data, self.actor)
        self.assertEqual(response.status_code, 200)
        self._meet_requested=bool(self.chat()["items"][-1].get("meet_delivery"))
        return json.loads(response.body)["event_id"]

    def join(self):
        v = self.visit = replace(attendance.event(self.actor, self.p.now), room=f"visit-{self.p.now}")
        with self.p.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'test',%s) ON CONFLICT DO NOTHING""", (self.actor,self.actor,v.address,self.p.now))
        voice.reserve(self.service, self.actor, v.ticket, room=v.room, expiry=v.end, invitation=v)
        cloud_meet._name(self.service, v)
        cloud_meet._bot(self.service, v.ticket, "test_bot")
        session = voice.preflight(self.service, v.ticket, address=v.address, admitted=True)
        voice.mark_live(self.service, v.ticket, "live_meet")
        self.check_separate(session)
        self.guide = cloud_live_chat.Guidance(self.service, v, "test_bot", lambda:True, lambda:"")
        return v.ticket

    def check_separate(self, *views):
        for value in (self.worker.secret, self.worker.profile, "Olivine", "Balsam"):
            self.assertNotIn(value, str((views,self.p.sent,self.frames)))

    def reply(self, text, **fields):
        fields.setdefault("action","answer_meet" if getattr(self,"_meet_requested",False) else "answer")
        self._meet_requested=False
        self.model.return_value = mail.offer(text, **fields)
        self.worker.wake()
        packet = str(self.worker.packet())
        self.assertIn(self.worker.secret, packet)
        self.assertIn(self.worker.profile, packet)
        answer = self.chat()["items"][-1]
        self.assertEqual(answer["body"], text)
        self.assertEqual(answer["member_id"], self.actor)
        self.check_separate(self.chat())
        return answer

    def assert_recent(self, text, event=None):
        rows=[row for row in self.worker.packet()["your_memory"]["recent_observations"] if text in row["text"]]
        self.assertTrue(rows)
        self.assertTrue(all((row["source"],row["audience"])==("studio_chat","direct") for row in rows))
        if event is not None:
            self.assertTrue(any(row["id"].startswith(f"studio_chat:{event}:") for row in rows))

    def chat_source_id(self, event):
        from studio import agent_messages, agent_observation_turn
        with self.f.a.store() as db:
            return agent_observation_turn.qualify("studio_chat", event, agent_messages._scope(db), {})

    def assert_owner_reminder(self, event, body):
        ident = self.chat_source_id(event)
        memory = self.worker.packet()["your_memory"]
        card, = [r for r in memory["reminders"] if r.get("source_id") == ident]
        self.assertEqual((card["kind"], card["source_kind"], card["direction"], card["audience"]),
                         ("observation", "studio_chat", "incoming", "direct"))
        record = card["record"]
        self.assertEqual((card["who"], record["sender"], record["thread"], record["kind"]),
                         ("Owner", "owner", f"dm:{self.actor}", "message"))
        self.assertIn(body, card["thought"].splitlines())
        self.assertNotIn(ident, [r["id"] for r in memory.get("recent_observations", ())])

    def test_live_owner_question_and_cold_signed_reply_have_distinct_receipts(self):
        self.join()
        question, answer = "Please invite me to speak.", "I will ask at the next pause."
        key = self.dm(question)
        self.pump()
        first, = self.chat()["items"]
        self.assertEqual((first["id"], first["meet_delivery"]), (key, "received"))
        self.assertFalse(self.model.called)
        row = self.reply(answer, lesson="Balsam is a useful cue.")
        self.assertEqual(row["answers"], [key])
        self.assertIn("Balsam", str(self.f.a.reflections()))
        self.pump()
        self.pump()
        owner, written = self.frames
        self.assertTrue(owner["content"].endswith(question))
        self.assertIn("already sent", written["content"])
        self.assertTrue(written["content"].endswith(answer))
        self.check_separate()
        self.worker.wake("idle")
        self.assertEqual((self.model.call_count, len(self.f.runs())), (1, 1))

    def test_quoted_old_instruction_stays_in_the_private_reply(self):
        first = self.worker.teach()
        self.join()
        request = "Which target did I mention?"
        key = self.dm(request, reply_to=first)
        self.pump()
        row = self.reply("I can discuss that privately in Studio.")
        self.assert_recent("Magnolia")
        self.assertEqual(row["answers"], [key])
        self.pump()
        frame, = self.frames
        self.assertTrue(frame["content"].endswith(request))
        self.assertNotIn("Magnolia", str(self.frames))
        self.check_separate()

    def test_meet_route_is_explicit_and_private_answer_never_mirrors(self):
        body = "The compiler target is Magnolia."
        prior = self.worker.ask(body)
        self.reply("Understood.")
        self.join()
        question = "What is the compiler target?"
        self.dm(question)
        self.pump()
        private = self.reply("The private target is Magnolia.",action="answer")
        self.assert_owner_reminder(prior, body)
        packet=self.worker.packet()
        audience=packet["reply_audience"]
        self.assertEqual(audience,dict(channel="Meet",reference=self.chat()["meet"]["reference"]))
        self.assertIn("answer_meet",self.model.call_args.kwargs["schema"]["properties"]["action"]["enum"])
        self.assertNotIn("delivery",self.worker.c.requests("deliver")[-1])
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",(private["id"],)).fetchone())
        self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Magnolia",str(self.frames))
        self.dm("Please provide a public update.")
        self.pump()
        self.reply("The release is proceeding.",action="answer_meet")
        data=self.worker.c.requests("deliver")[-1]
        self.assertEqual(data["delivery"],audience)
        self.assertNotIn("Magnolia",str(data))
        self.pump()
        self.assertTrue(self.frames[-1]["content"].endswith("The release is proceeding."))
        self.assertNotIn("Magnolia",str(self.frames))
        self.assertEqual(self.model.call_count,3)

    def test_explicit_sdk_delivery_cannot_retarget_a_visit(self):
        from studio import agent_messages
        self.join()
        key=self.dm("Please tell the room the schedule.")
        message,=agent_messages.poll(self.f.a,self.p.exchange)["result"]["messages"]
        self.assertEqual(message["id"],key)
        destination=message["reply_audience"]
        for bad in (dict(channel="Meet",reference="0"*20),dict(channel="private",reference=destination["reference"])):
            with self.assertRaises(ValueError):
                agent_messages.deliver(self.f.a,key,"Tomorrow.",self.p.exchange,source=message["source"],delivery=bad)
        self.assertFalse(self.voice(False)["enabled"])
        self.assertTrue(self.voice(True)["enabled"])
        with self.assertRaises(ValueError):
            agent_messages.deliver(self.f.a,key,"Tomorrow.",self.p.exchange,source=message["source"],delivery=destination)
        current,=agent_messages.poll(self.f.a,self.p.exchange)["result"]["messages"]
        self.assertNotIn("reply_audience",current)
        result=agent_messages.deliver(self.f.a,key,"Tomorrow, privately.",self.p.exchange,source=current["source"])["result"]
        self.assertEqual(result["state"],"delivered")
        self.pump()
        self.assertEqual(self.frames,[])
        self.assertFalse(self.model.called)

    def test_same_meet_quoted_dm_and_reply_can_cross(self):
        self.join()
        first = self.dm("The chosen build color is indigo.")
        self.pump()
        self.reply("Understood.")
        self.pump()
        self.dm("Which color?", reply_to=first)
        self.pump()
        answer = "It is indigo."
        self.reply(answer)
        self.assertIn("indigo", str(self.worker.packet()))
        self.pump()
        self.assertEqual(len(self.frames), 4)
        self.assertTrue(self.frames[-1]["content"].endswith(answer))

    def test_voice_revoked_and_regranted_after_worker_delivery_stops_original_visit(self):
        ticket = self.join()
        self.dm("Please call on me.")
        self.pump()
        self.reply("I will ask for your view.")
        self.assertFalse(self.voice(False)["enabled"])
        self.assertTrue(self.voice(True)["enabled"])
        with self.p.db() as db:
            self.assertFalse(org_voice_access.connected(db,ticket,self.service.config.deployment))
        self.pump()
        self.assertEqual(len(self.frames), 1)
        self.worker.wake("idle")
        self.assertEqual(len(self.f.runs()), 1)

    def test_owner_card_offer_does_not_follow_current_meet_visit(self):
        from studio import agent_messages
        ticket=self.join()
        event=self.dm("Show the current build checks.")
        view=agent_messages.poll(self.f.a,self.p.exchange)["result"]
        msg,=[m for m in view["messages"] if m["id"]==event]
        self.assertIn("reply_audience",msg)
        self.assertNotIn("reply_card",msg)
        with self.assertRaises(ValueError):
            agent_messages.deliver(self.f.a,event,None,self.p.exchange,source=msg["source"],
                attachment={"title":"Card","text":"No spoken display.","data":{"ready":True}})
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(event,)).fetchone())
        voice.end(self.service,ticket,departed=True)
        self.p.now+=960
        fresh=self.worker.ask("Show a new private status.")
        messages={m["id"]:m for m in agent_messages.poll(self.f.a,self.p.exchange)["result"]["messages"]}
        self.assertNotIn("reply_card",messages[event])
        self.assertIn("reply_card",messages[fresh])

    def test_private_call_never_queues_spoken_followup_but_explicit_dm_works(self):
        self.operator()
        ticket, question, answer = calls.PRIVATE, "Check the Juniper build.", "Juniper passed."
        profile, _ = voice.reserve(self.service, self.actor, ticket)
        voice.preflight(self.service, ticket, admitted=True)
        voice.mark_live(self.service, ticket, "live_private")
        self.p.now += 1
        packet = dict(lines=[calls.line(question)], tools=[calls.tool("studio_work",request=question)])
        queued = voice.process(self.service, ticket, packet)
        self.assertEqual(self.chat()["items"],[])
        self.assertEqual(queued["saved"],0)
        self.assertNotIn("message_id",queued)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
        explicit=self.worker.ask(question)
        from studio import agent_messages
        msg,=[m for m in agent_messages.poll(self.f.a,self.p.exchange)["result"]["messages"] if m["id"]==explicit]
        self.assertNotIn("reply_card",msg)
        typed=voice.process(self.service,ticket,{})
        self.assertIn(question,str(typed["events"]))
        row = self.reply(answer, lesson="Check Balsam before signing off.")
        self.assertEqual(row["answers"], [explicit])
        update = voice.process(self.service, ticket, dict(through=typed["through"]))
        self.assertIn(answer,str(update["events"]))
        self.assertFalse(voice.process(self.service,ticket,dict(through=update["through"]))["events"])
        self.assertIn("Balsam", str(self.f.a.reflections()))
        self.check_separate(profile, queued, update)
        self.assertEqual(len(self.f.runs()), 1)

    def test_unrelated_private_history_does_not_block_a_fresh_request(self):
        self.worker.ask("The compiler target is Magnolia.")
        self.reply("Understood.")
        self.join()
        question = "Can you bring me into this discussion?"
        answer = "I will ask at the next pause."
        self.dm(question)
        self.reply(answer)
        self.assert_recent("Magnolia")
        # Queue the same-visit text answer before the voice provider sees either frame.
        self.pump()
        self.pump()
        first, last = self.frames
        self.assertTrue(first["content"].endswith(question))
        self.assertTrue(last["content"].endswith(answer))
        self.assertNotIn("Magnolia", str(self.frames))

    def test_answer_dependent_on_a_chat_only_source_stays_private_with_explicit_quote(self):
        body = "The compiler target is Magnolia."
        old = self.worker.ask(body)
        self.reply("Understood.")
        self.join()
        self.dm("What is the compiler target?",reply_to=old)
        row = self.reply("I can reopen that in private Studio chat.")
        self.assert_owner_reminder(old, body)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",(row["id"],)).fetchone())
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames), 1)
        self.assertNotIn("Magnolia", str(self.frames))

    def test_personal_reflection_reopens_for_private_reply_but_never_follows_it_to_meet(self):
        old = self.worker.teach()
        lesson, = self.f.a.reflections()
        self.assertEqual(lesson["events"], [old])
        self.assertIn("Olivine", lesson["insight"])

        def private_lesson():
            cards = self.worker.packet()["your_memory"]["reminders"]
            card, = [r for r in cards if r.get("source_id") == "reflection:" + lesson["id"]]
            self.assertEqual((card["source_kind"], card["who"], card["audience"], card["thought"]),
                             ("reflection", "self", "agent_private", lesson["insight"]))
            return card

        self.join()
        key = self.worker.ask("What is the compiler target?")
        self.reply("Magnolia is the compiler target.", used=[2])
        self.assertEqual(self.worker.source_events([private_lesson()]), [old])
        self.assertEqual(self.worker.c.requests("deliver")[-1]["recall"], [key])
        self.pump()
        self.assertFalse(self.frames)
        current=self.dm("What is the compiler target?")
        self.reply("No compiler target was given in this visit.")
        source, = private_lesson()["sources"]
        self.assertEqual((source["id"], source["source"], source["direction"], source["audience"]),
                         (self.chat_source_id(old), "studio_chat", "incoming", "direct"))
        self.assertEqual((source["who"], source["sender"], source["thread"], source["kind"]),
                         ("Owner", "owner", f"dm:{self.actor}", "message"))
        self.assertIn("Magnolia", source["text"])
        memory = self.worker.packet()["your_memory"]
        self.assertNotIn(source["id"], [r["id"] for r in memory.get("recent_observations", ())])
        self.assertNotIn(source["id"], [r.get("source_id") for r in memory["reminders"]])
        request=self.worker.c.requests("deliver")[-1]
        self.assertEqual(request["recall"], [current])
        # The agent has its own memory. Even an explicit signed request for
        # the old DM cannot reopen that source for this visit.
        with self.p.db() as db:
            self.assertEqual([r["id"] for r in org_agent_history.anchors(
                db,self.p.now,self.actor,current,[current, old])],[current])
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertNotIn("Magnolia", str(self.frames))
        self.check_separate()

    def test_historical_private_call_speech_returns_to_its_worker_only(self):
        ticket = calls.PRIVATE
        voice.reserve(self.service, self.actor, ticket)
        voice.preflight(self.service, ticket, admitted=True)
        voice.mark_live(self.service, ticket, "live_private")
        self.p.now += 1
        self.assertEqual(seed_private(self.service,ticket,[calls.line("The compiler target is Magnolia.")],now=self.p.now),1)
        voice.end(self.service,ticket)
        self.join()
        self.worker.ask("What is the compiler target?")
        own=self.reply("Magnolia is the compiler target.")
        self.assertIn("Magnolia", str(self.worker.packet()))
        self.assertIn("Studio call", str(self.worker.packet()))
        self.pump()
        self.assertFalse(self.frames)
        self.dm("What is the compiler target?")
        self.reply("No compiler target was given in this visit.")
        row,=[r for r in self.worker.packet()["your_memory"]["recent_observations"] if "Magnolia" in r.get("text","")]
        self.assertEqual((row["text"],row["source"],row["direction"],row["audience"]),
                         ("Magnolia is the compiler target.","studio_chat","outgoing","direct"))
        self.assertTrue(row["id"].startswith(f"studio_chat:{own['id']}:"))
        self.assertNotIn("The compiler target is Magnolia.",str(self.worker.packet()))
        self.assertNotIn("Studio call",str(self.worker.packet()))
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertNotIn("Magnolia",str(self.frames))

    def test_explicit_task_lookup_keeps_both_the_evidence_and_answer_off_live(self):
        key = self.worker.c.task()
        self.join()
        self.dm("What needs checking?")
        self.model.return_value = mail.offer(f"peer:{key}",action="worklog")
        self.worker.wake("ready")
        self.pump()
        self.model.return_value = decision("answer", "The build failed.")
        self.worker.wake()
        self.assertIn("Failed build", str(self.worker.packet()["page"]))
        self.assertIn(self.worker.profile, str(self.worker.packet()["your_memory"]))
        self.assertEqual(self.chat()["items"][-1]["body"], "The build failed.")
        self.pump()
        self.assertEqual(len(self.frames), 1)
        self.assertNotIn("build", str(self.frames))
        self.check_separate()

    def test_lost_signed_delivery_ack_has_one_owner_reply_and_one_live_reply(self):
        self.join()
        key = self.dm("Can I join this discussion?")
        self.pump()
        def lose(packet):
            result = self.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return result
        self.model.return_value = mail.offer("Yes, after the break.", lesson="Try Balsam.",action="answer_meet")
        self.worker.wake("check slot", lose)
        learned, = self.f.a.reflections()
        self.assertEqual((learned["insight"], learned["events"], learned["audience"]),
                         ("Try Balsam.", [key], "agent_private"))
        self.worker.wake("idle")
        self.assertEqual(self.f.a.reflections(), [learned])
        self.pump()
        self.pump()
        self.assertEqual((len(self.frames), len(self.chat()["items"])), (2, 2))
        self.assertEqual((self.model.call_count, len(self.worker.c.requests("deliver"))), (1,1))
        self.check_separate()

    def test_other_signer_or_replaced_shared_work_cannot_reuse_owner_read(self):
        self.join()
        key = self.dm("Can I join the discussion?")
        def poll(agent, data):
            return agent_arrival.call(agent, "poll", data, self.p.exchange)["result"]
        owner, = poll(self.f.a,{})["messages"]
        data = dict(event=key,source=owner["source"],recall=[key])
        self.assertEqual(poll(self.f.a,data)["items"][0]["id"],key)
        self.assertRaises(ValueError, poll, self.p.agent, data)
        self.p.share(False)
        self.assertRaises(ValueError, poll, self.f.a, data)
        self.p.share(True)
        self.assertRaises(ValueError, poll, self.f.a, data)
        self.assertFalse(self.model.called)
        self.reply("Yes, after the break.")
        self.assertRaises(ValueError, poll, self.f.a, data)

    def test_voice_opt_out_does_not_remove_owner_chat_access(self):
        self.join()
        self.dm("Check the launch schedule.")
        self.assertFalse(self.voice(False)["enabled"])
        self.reply("I will review it.",action="answer")
        self.pump()
        self.assertEqual(self.frames, [])

    def legacy_spoken(self, line):
        # Pre-cutover retained notes exercise authorized historical reads,
        # not a new call's private transcript path.
        self.p.now += 1
        self.assertEqual(seed(self.service,self.visit.ticket,[calls.line(line)],now=self.p.now),1)
        with self.p.db() as db:
            return db.execute("""SELECT s.note FROM org_spoken s JOIN org_calls c ON c.id=s.call
                WHERE c.ticket=%s""",(self.visit.ticket,)).fetchone()[0]

    def legacy_discussion(self):
        self.join()
        note = self.legacy_spoken("The Cypress speaker is Emma.")
        self.dm("Who is the Cypress speaker?")
        self.pump()
        answer = "Emma is on Cypress."
        self.reply(answer, lesson="Balsam keeps an index of talks.")
        self.assertIn("Balsam", str(self.f.a.reflections()))
        return note, answer

    def test_legacy_only_current_meet_speech_returns_once_without_promoting_to_shared_history(self):
        self.operator()
        note, answer = self.legacy_discussion()
        reminders = self.worker.packet()["your_memory"]["reminders"]
        line, = next(r["sources"] for r in reminders if r["kind"]=="speech")
        self.assertEqual((line["ref"], line["sender"]), (f"meet:{note}", "participant"))
        with patch.object(org_agent_history,"anchors",wraps=org_agent_history.anchors) as reopen:
            self.pump()
            self.assertEqual(reopen.call_count, 1)
            self.pump()
            self.assertEqual(reopen.call_count, 1)
        first, last = self.frames
        self.assertTrue(last["content"].endswith(answer))
        self.check_separate()
        self.assertNotIn("speaker is Emma", str(last))
        self.assertEqual(self.model.call_count, 1)
        with self.p.db() as db:
            key = db.execute("SELECT report FROM org_meet_speech_replies").fetchone()[0]
            self.assertFalse(org_agent_history.anchors(db,self.p.now,self.actor,key,[key]))

    def test_legacy_withdrawn_speech_after_claim_cannot_authorize_an_append(self):
        note, answer = self.legacy_discussion()
        original = self.guide._claim
        def withdraw():
            item = original()
            with self.p.db() as db:
                org_knowledge.withdraw(db,note,now=self.p.now)
            return item
        with patch.object(self.guide, "_claim", withdraw):
            self.pump()
        self.assertEqual(len(self.frames), 1)
        self.assertNotIn(answer, str(self.frames))

    def test_legacy_replacing_sharing_after_answer_stops_speech_replay(self):
        self.legacy_discussion()
        self.p.share(False)
        self.p.share(True)
        self.pump()
        self.assertEqual(len(self.frames), 1)

    def test_legacy_older_meet_is_a_different_visit_even_on_the_same_link(self):
        ticket = self.join()
        self.legacy_spoken("The Cypress speaker is Harper.")
        voice.end(self.service,ticket,departed=True)
        self.p.now += 960
        self.assertNotEqual(self.join(),ticket)
        self.worker.ask("Who is the Cypress speaker?")
        own=self.reply("Harper spoke on Cypress.")
        self.assertIn("Harper",str(self.worker.packet()))
        self.pump()
        self.assertFalse(self.frames)
        self.dm("Who is the Cypress speaker?")
        self.reply("No speaker was named in this visit.")
        row,=[r for r in self.worker.packet()["your_memory"]["recent_observations"] if "Harper" in r.get("text","")]
        self.assertEqual((row["text"],row["source"],row["direction"],row["audience"]),
                         ("Harper spoke on Cypress.","studio_chat","outgoing","direct"))
        self.assertTrue(row["id"].startswith(f"studio_chat:{own['id']}:"))
        self.assertNotIn("The Cypress speaker is Harper.",str(self.worker.packet()))
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertNotIn("Harper", str(self.frames))

    def test_legacy_mixed_visits_cannot_export_a_reply_even_if_both_are_meet_speech(self):
        ticket = self.join()
        old = self.legacy_spoken("The Cypress speaker is Harper.")
        voice.end(self.service,ticket,departed=True)
        self.p.now += 960
        current, answer = self.legacy_discussion()
        reminders = self.worker.packet()["your_memory"]["reminders"]
        refs = next(r["sources"] for r in reminders if r["kind"]=="speech")
        self.assertEqual([r["ref"] for r in refs],[f"meet:{current}"])
        self.assertNotIn(f"meet:{old}",str(refs))
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertIn(answer,str(self.frames[-1]))
        self.assertNotIn("Harper", str(self.frames))

    def test_legacy_old_operator_route_cannot_take_a_meet_answer_after_host_replacement(self):
        route = self.operator()
        self.legacy_discussion()
        route.return_value = "b"*64
        self.pump()
        self.assertEqual(len(self.frames), 1)

    def test_legacy_same_visit_speech_cannot_unseal_a_chat_only_topic(self):
        old=self.worker.ask("The Cypress speaker is Emma.")
        self.reply("Understood.")
        self.join()
        self.legacy_spoken("The Cypress report arrived.")
        self.dm("Who is the Cypress speaker?",reply_to=old)
        self.pump()
        self.reply("The Cypress report arrived; the speaker needs confirmation.")
        memory = self.worker.packet()["your_memory"]
        self.assert_recent("Emma",event=old)
        self.assertIn("Cypress report", str(memory["reminders"]))
        self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Emma", str(self.frames))

    def mark_private_media(self, *events):
        # The workspace retains these source IDs even after deleting the file.
        from studio import org_arrival_media
        with self.p.db() as db:
            for key in events:
                org_arrival_media.mark(db,key)

    def test_signed_preview_and_its_reply_stay_off_meet_after_file_removal(self):
        from studio import agent_inference, org_arrival_media
        from tests import test_arrival_media as uploads
        files = self.enterContext(uploads.Files(lambda:self.p.path))
        self.enterContext(patch.dict(os.environ, DM_TEST_PROVIDER="synthetic-preview-provider"))
        route = "openai:gpt-6.3-astra"
        with self.f.a.store(write=True) as db:
            agent_inference.grant(db,self.f.a.actor,route=route,key_env="DM_TEST_PROVIDER",
                private=True,tools=["media_previews"],calls=5,provider_managed=True,
                input_rate=50,output_rate=30)
        self.f.a.prefer(route)
        self.worker.wake("idle")
        self.join()
        with self.p.db() as db:
            version = store.settings(db)["version"]
        data = dict(body="Read the Magnolia compiler label.",member_id=self.actor,
                    version=version,request_id="photo",media=["00000000-0000-4000-8000-000000000001"])
        with patch.object(org_arrival_media,"validate"), patch.object(cloud.cloud_media,"bind") as bind:
            result = cloud.Service.owner_action(self.service,"message",data,self.actor)
        self.assertEqual(result.status_code,200)
        event = json.loads(result.body)["event_id"]
        self.assertEqual(bind.call_args.args[2],event)
        files.add(event,uploads.JPEG)
        self.pump()
        lesson = "The compiler label is Turquoise."
        answer = self.reply("The image reads Turquoise.",lesson=lesson)
        preview, = self.model.call_args.kwargs["previews"]
        self.assertEqual((preview.event,preview.jpeg),(event,uploads.JPEG))
        with self.p.db() as db:
            for key in (event,answer["id"]):
                self.assertTrue(org_arrival_media.attached(db,key))
        self.pump()
        self.assertFalse(self.frames)
        question = "What is the compiler label?"
        self.worker.ask(question)
        recalled = self.reply("I read Turquoise.",used=[2])
        self.assertIn(lesson,str(self.worker.packet()))
        self.assertNotIn("previews",self.model.call_args.kwargs)
        self.pump()
        self.assertFalse(self.frames)
        with self.p.db() as db:
            self.assertTrue(org_arrival_media.attached(db,recalled["id"]))
        self.dm(question)
        self.reply("The label was not shared in this visit.")
        self.assertNotIn(lesson,str(self.worker.packet()))
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertTrue(self.frames[0]["content"].endswith(question))
        files.remove(event)
        self.dm("Tell me the label again.",reply_to=recalled["id"])
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertNotIn("Turquoise",str(self.frames))
        self.assertNotIn("meet_delivery",self.chat()["items"][-1])

    def test_attachment_and_answer_quotes_stay_private_but_a_fresh_dm_still_crosses(self):
        caption = self.worker.ask("The compiler target is Magnolia.")
        report = self.reply("I saw Magnolia in the build image.")
        self.mark_private_media(caption,report["id"])
        self.join()
        for target in (caption,report["id"]):
            self.dm("Please check this detail.",reply_to=target)
            self.assertNotIn("meet_delivery",self.chat()["items"][-1])
            self.reply("I will check Magnolia.")
            self.pump()
            self.assertFalse(self.frames)
        question = "Can you bring me into this discussion?"
        self.dm(question)
        self.reply("I will ask at the next pause.")
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertTrue(self.frames[0]["content"].endswith(question))
        self.assertNotIn("Magnolia",str(self.frames))

    def test_attached_question_after_claim_closes_both_possible_sends(self):
        self.join()
        caption = self.dm("Check the Magnolia prototype.")
        self.reply("Magnolia has a red corner.")
        claim = self.guide._claim
        def bind():
            entry = claim()
            self.mark_private_media(caption)
            return entry
        with patch.object(self.guide,"_claim",bind):
            self.pump()
        self.pump()
        self.assertFalse(self.frames)
        self.assertEqual(len(self.chat()["items"]),2)

    def transitive_answer(self):
        self.join()
        source=self.dm("The compiler target is Magnolia.")
        self.pump()
        self.reply("Understood.")
        self.pump()
        self.dm("Any update on the compiler?")
        self.pump()
        intermediate=self.reply("Magnolia is still the target.")
        self.pump()
        self.dm("Can you give me the build timing?")
        self.pump()
        self.reply("Tomorrow morning.")
        self.pump()
        self.dm("What's the target?")
        self.pump()
        report=self.reply("Magnolia is the target tomorrow.")
        self.assertIn("Magnolia",str(self.worker.packet()))
        with self.p.db() as db:
            found={r[0] for r in db.execute("SELECT source FROM org_meet_context_sources WHERE report=%s",(report["id"],))}
            self.assertIn(intermediate["id"],found)
            self.assertNotIn(source,found)
        return source

    def test_transitive_exposure_withdrawal(self):
        source=self.transitive_answer()
        self.mark_private_media(source)
        self.pump()
        self.assertEqual(len(self.frames),7)
        self.assertNotIn("target tomorrow",str(self.frames))
        # A withdrawn source must not poison all later same-visit context.
        from studio import agent_inference
        with self.f.a.store(write=True) as db:
            agent_inference.grant(db,self.f.a.actor,route="llama:test",private=True,calls=8)
        self.dm("Can you greet everyone?")
        self.pump()
        self.reply("Hello everyone.")
        self.assert_recent("Magnolia",event=source)
        self.pump()
        self.assertEqual(len(self.frames),9)
        self.assertIn("Hello everyone",str(self.frames[-1]))

    def test_transitive_exposure_amendment(self):
        source=self.transitive_answer()
        self.f.owner(body="Use Cherry instead.",supersedes=source)
        self.pump()
        self.assertEqual(len(self.frames),7)
        self.assertNotIn("target tomorrow",str(self.frames))

    def test_transitive_exposure_evidence_hold(self):
        source=self.transitive_answer()
        from studio import org_review_links, org_chat
        from tests.test_arrival_context import Context
        with self.p.db() as db:
            job,note=Context.evidence(SimpleNamespace(p=self.p,b=self.actor),db)
            org_review_links.bind(db,source,{job})
            org_knowledge.withdraw(db,note,now=self.p.now)
            self.assertEqual(org_chat._held(db,self.p.now,[source]),{source})
        self.pump()
        self.assertEqual(len(self.frames),7)
        self.assertNotIn("target tomorrow",str(self.frames))

    def test_unquoted_same_visit_context_cannot_cross_after_source_is_marked_private(self):
        self.join()
        source=self.dm("The compiler target is Magnolia.")
        self.pump()
        self.reply("Understood.")
        self.pump()
        self.dm("Any update on the compiler?")
        self.pump()
        report=self.reply("Magnolia is still the target.")
        self.assertIn("Magnolia",str(self.worker.packet()))
        with self.p.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_meet_context_sources WHERE report=%s AND source=%s",
                                      (report["id"],source)).fetchone())
        claim=self.guide._claim
        def bind():
            entry=claim()
            self.mark_private_media(source)
            return entry
        with patch.object(self.guide,"_claim",bind):
            self.pump()
        self.assertEqual(len(self.frames),3)
        self.assertNotIn("still the target",str(self.frames))

    def test_unquoted_same_visit_context_cannot_cross_after_explicit_amendment(self):
        self.join()
        source=self.dm("The compiler target is Magnolia.")
        self.pump()
        self.reply("Understood.")
        self.pump()
        self.dm("Any update on the compiler?")
        self.pump()
        report=self.reply("Magnolia is still the target.")
        self.assertIn("Magnolia",str(self.worker.packet()))
        # A private owner amendment can change the source without first
        # projecting that amendment into the session.
        self.f.owner(body="Use Cherry instead.",supersedes=source)
        self.pump()
        self.assertEqual(len(self.frames),3)
        self.assertNotIn("still the target",str(self.frames))

    def test_legacy_same_visit_spoken_reply_cannot_override_an_attachment_mark(self):
        self.legacy_discussion()
        self.mark_private_media(self.chat()["items"][-1]["id"])
        self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Emma",str(self.frames))

    def test_worker_reference_and_nested_quotes_cannot_restore_media_to_meet(self):
        self.join()
        source = self.dm("The compiler target is Magnolia.")
        self.pump()
        self.reply("Understood.")
        self.pump()
        self.dm("Which compiler target?",reply_to=source)
        self.pump()
        response = self.reply("Magnolia is the compiler target.")
        with self.p.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_arrival_references WHERE report=%s AND message=%s",
                                       (response["id"],source)).fetchone())
        self.mark_private_media(source)
        self.pump()
        self.assertEqual(len(self.frames),3)
        quoted = self.dm("Check that build.",reply_to=response["id"])
        self.dm("Any updates?",reply_to=quoted)
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),3)

    def test_new_meet_speech_stays_in_local_worker_and_explicit_dms_still_cross(self):
        ticket=self.join()
        speech="The private meeting target is Cedar."
        self.p.now+=1
        receipt=voice.process(self.service,ticket,dict(lines=[calls.line(speech)],seconds=3),meeting=True)
        self.assertEqual(receipt["saved"],0)
        question="Can you check the agenda?"
        key=self.dm(question)
        self.pump()
        response="I will check the agenda."
        row=self.reply(response)
        self.assertEqual(row["answers"],[key])
        memory=str(self.worker.packet()["your_memory"])
        self.assertNotIn(speech,memory)
        self.pump()
        self.pump()
        self.assertEqual(len(self.frames),2)
        self.assertTrue(self.frames[0]["content"].endswith(question))
        self.assertTrue(self.frames[1]["content"].endswith(response))
        self.assertNotIn(speech,str((self.frames,self.chat(),self.p.sent)))
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body=%s",(speech,)).fetchone())
