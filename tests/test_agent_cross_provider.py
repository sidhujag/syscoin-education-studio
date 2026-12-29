"""Signed owner DMs across Claude, operator-funded Live and a local worker. No network."""
import asyncio
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import client_live
from studio import agent_arrival, agent_cloud, agent_hiring, agent_history, agent_inference, agent_live
from studio import agent_live_sdk, agent_models, agent_arrival_mail, cloud_meet, cloud_operator_live, cloud_voice
from studio import org_knowledge, org_spoken, org_store, org_voice_access, organization
from tests import test_agent_hiring as hire, test_agent_live_recall as recall, test_agent_live_sdk as sdk
from tests import test_agent_memory_mail as mail, test_agent_model_pool as pool, provider_fixtures as http
from tests import test_independent_voice as calls, test_live_connection as live, meet_fixtures


CLAUDE = "anthropic:claude-sonnet-5-5"
KEY = "fixture-for-anthropic-only"
PROFILE = "Prefer a concise release checklist."
QUESTION = "The compiler release uses Magnolia."
ANSWER = "I'll test the Magnolia release."
SPOKEN = "The compiler now needs a Juniper build."
SPOKEN_REPLY = "I will check the Juniper logs first."
LOCAL_LESSON = "Check Azalea first on compiler builds."


class CrossProvider(TestCase):
    # The Live SDK sees actual WebSocket frames and correlates private append acknowledgements.
    recv, close = sdk.Live.recv, sdk.Live.close

    def setUp(self):
        factory, personalize = client_live.meeting_sdk, agent_live_sdk._append_context
        c = self.call = live.Connection()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.f = c.f
        self.enterContext(patch.object(client_live, "meeting_sdk", factory))
        self.enterContext(patch.object(agent_live_sdk, "_append_context", personalize))
        self.enterContext(patch.dict(os.environ, TEST_PERSONAL_CLAUDE=KEY))
        self.claude = self.enterContext(patch.object(agent_models, "HTTPSConnection")).return_value
        self.local = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        self.enterContext(patch("openai.lib._websocket._WebSocketConnect", self.connect))
        self.new_peer("session_7")
        self.f.agent.memory(profile=PROFILE)
        self.approve(self.f.agent)

    def new_peer(self, sid):
        self.sid = sid
        self.call.wire.clear()
        self.posts, self.commands, self.urls, self.live_keys = [], [], [], []
        self.grant = SimpleNamespace(context="private")
        self.ws = asyncio.Queue()

    async def send(self,data):
        command=json.loads(data)
        self.commands.append(command)
        kind=command["type"]
        if kind=="session.start":
            if self.grant.context=="private":
                self.posts.append(command["session"])
            self.ws.put_nowait(sdk.event("session.started",session=dict(id=self.sid,model=cloud_voice.MODEL)))
        elif kind=="session.thinking.append":
            self.ws.put_nowait(sdk.event("session.thinking.appended",client_event_id=command["event_id"],start_ms=1,end_ms=1))
        elif kind=="session.close":
            self.ws.put_nowait(sdk.event("session.closed",reason="remote_hangup",
                session=dict(id=self.sid,model=cloud_voice.MODEL),usage={"seconds":2 if self.grant.context=="private" else 9}))

    def approve(self, agent):
        with agent.store(write=True) as db:
            agent_inference.grant(db, agent.actor, route=CLAUDE, payer="claude",
                private=True, calls=8, efforts=["low"], provider_managed=True,
                input_rate=2, output_rate=4, key_env="TEST_PERSONAL_CLAUDE")
        agent.prefer(CLAUDE, effort="low")

    async def connect(self, url, **options):
        self.assertTrue(url.startswith("wss://api.openai.com/v1/live"))
        self.assertIsNone(options["proxy"])
        self.urls.append(url)
        headers = {k.lower():v for k, v in options["additional_headers"].items()}
        self.live_keys.append(headers["authorization"])
        return self

    def ask(self, body, member="coordinator", **fields):
        with self.f.db() as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.call.service.swarm, dict(action="message", version=version,
            request_id=uuid4().hex, member_id=member, body=body, **fields), now=self.call.clock)["event_id"]

    def reply(self, text, *, lesson="", slot=hire.PARENT, local=False, expected="completed", action="answer"):
        """Wake a new worker against the existing encrypted store and capture its HTTP payload."""
        content, _ = mail.offer(text, lesson=lesson,action=action)
        if local:
            client = self.local
            data = dict(model="local", choices=[dict(finish_reason="stop",
                message=dict(role="assistant", content=content))], usage=dict(prompt_tokens=21, completion_tokens=13))
        else:
            client = self.claude
            data = dict(type="message", role="assistant", model=CLAUDE.partition(":")[2],
                stop_reason="end_turn", content=[dict(type="text", text=content)],
                usage=dict(input_tokens=20, output_tokens=15))
        client.getresponse.return_value = http.reply(data)
        before = client.request.call_count
        fleet = agent_cloud.Fleet(self.f.personal, self.f.key)
        # The in-process signed endpoint and the call must use the same clock.
        with patch.object(hire, "NOW", self.call.clock):
            status = fleet.tick([slot], peers={slot:self.f.send}, mail_tools=True)
        self.assertEqual(status[slot], expected)
        self.assertEqual(client.request.call_count, before + 1)
        args, kw = client.request.call_args
        self.assertEqual(args, ("POST", "/v1/chat/completions" if local else "/v1/messages"))
        self.assertEqual(kw["headers"].get("Authorization"), None if local else "Bearer "+KEY)
        payload = json.loads(kw["body"])
        self.assertEqual(payload["model"], data["model"])
        for secret in (KEY, *pool.VALUES):
            self.assertNotIn(secret, str(payload))
        return json.loads(payload["messages"][-1]["content"])

    def teach(self):
        event = self.ask(QUESTION)
        packet = self.reply(ANSWER, lesson=recall.LESSON)
        self.assertEqual(packet["your_memory"]["profile"], self.f.agent.name + ". " + PROFILE)
        self.assertIn(self.call.secret, str(packet))
        self.assertIn(QUESTION, str(packet))
        self.assertEqual(self.f.agent.reflections("compiler")[0]["events"], [event])
        return event

    def open(self):
        event = self.teach()
        self.call.start()
        self.assertEqual(self.call.status(), ("live", "session_7"))
        profile, = self.posts
        self.assertEqual(profile["model"], "gpt-live-1.2")
        self.assertEqual(profile["delegation"]["responses"]["model"], pool.MODEL.partition(":")[2])
        # Studio does not supply historical private dialogue in a new
        # actor-owned call. The separate worker can supply its own hints.
        for line in (QUESTION, ANSWER):
            self.assertNotIn(line, str(profile))
        url, = self.urls
        self.assertNotIn("/attach",url)
        self.assertIn(self.live_keys[0], ["Bearer "+key for key in pool.VALUES])
        self.assertEqual(self.live_keys, [self.live_keys[0]])
        # Without a typed startup query there is no authority to select a
        # source-linked reflection or send a central history query on open.
        self.assertFalse([p for p in self.call.wire if p["type"]=="recall"])
        context = "".join(cmd["content"].removeprefix("Private context. Do not quote or forward. ")
                          for cmd in self.commands if cmd["type"]=="session.thinking.append")
        for secret in (self.call.secret, PROFILE):
            self.assertIn(secret, context)
        self.assertNotIn(recall.LESSON,context)
        self.separate()

    def separate(self):
        for secret in (self.call.secret, PROFILE, recall.LESSON, LOCAL_LESSON, KEY, *pool.VALUES):
            self.assertNotIn(secret, str((self.f.sent, self.call.wire, self.posts)))

    def finish(self, *lines, historical=False, cursors=None):
        service = self.call.service
        self.call.clock += 2
        lines = list(lines) or [calls.line(SPOKEN), dict(calls.line(SPOKEN_REPLY, 500), role="assistant")]
        result = cloud_voice.process(service, live.TICKET, dict(lines=lines, seconds=2))
        # Private browser frames cannot create an agent-local archive;
        # only the worker's exact sideband supplies one. Usage still settles normally.
        self.assertEqual(result["saved"], 0)
        cloud_voice.end(service, live.TICKET)
        with self.f.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(live.TICKET,)).fetchone()
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken WHERE call=%s",(call["id"],)).fetchone())
            if historical:
                # Explicitly seed previously archived (pre-private-policy) data
                # for the existing authorized read/withdraw tests. No provider,
                # no current operator grant and no new central call admission.
                who=org_store.member(db,call["actor"])
                old,=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                    remote,finished,deployment,dm_cursor) VALUES(%s,%s, 'Studio call',%s,%s,%s, 'ended',%s,%s,%s,%s,%s) RETURNING id""",
                    ("historical-"+live.TICKET,call["actor"],call["sector"],call["start"],self.call.clock,
                     call["revision"],"historic-central-receipt",self.call.clock,call["deployment"],call["dm_cursor"])).fetchone()
                # Historical central records were still pinned to the exact
                # worker's signed placement. Preserve that legacy read scope,
                # not an operator/private marker or any new dispatch right.
                pin=org_voice_access.pinned(db,call)
                self.assertTrue(pin)
                org_voice_access.bind(db,old,pin,operator=False)
                archived=db.execute("SELECT * FROM org_calls WHERE id=%s",(old,)).fetchone()
                self.assertEqual(org_spoken.write(db,archived,who,lines,self.call.clock,cursors=cursors),len(lines))
        # An active-call worker may have already checked this 30-second interval.
        self.call.clock += 30
        with patch.object(hire, "NOW", self.call.clock):
            agent_live.reconcile(self.f.agent, self.f.send)
        with self.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()), (2,1))

    def later(self, *, local=False, historical=False):
        event = self.ask("What did we agree to for the compiler?")
        packet = self.reply("Check the Juniper build.", local=local, lesson=LOCAL_LESSON if local else "")
        self.assertEqual(packet["your_memory"]["profile"], self.f.agent.name + ". " + PROFILE)
        reminders = packet["your_memory"]["reminders"]
        for part in (self.call.secret, recall.LESSON):
            self.assertIn(part, [r["thought"] for r in reminders])
        speech = [(s["via"], s["sender"], s["text"]) for r in reminders
                  if r["kind"]=="speech" for s in r["sources"]]
        self.assertCountEqual(speech, [("Studio call","owner",SPOKEN), ("Studio call","you",SPOKEN_REPLY)] if historical else [])
        with self.f.agent.store() as db:
            records = [tuple(row) for row in db.execute(
                "SELECT route,payer,state FROM agent_model_runs ORDER BY rowid")]
        self.assertEqual(records, [(CLAUDE, "claude", "completed"), (pool.MODEL, "self", "completed"),
            ("llama:local", "local", "completed") if local else (CLAUDE, "claude", "completed")])
        self.separate()
        return event

    def test_claude_to_openai_voice_back_to_claude_after_restart(self):
        self.open()
        self.finish()
        self.later()
        self.assertEqual(self.claude.request.call_count, 2)
        self.local.request.assert_not_called()

    def test_local_after_restart_keeps_the_same_agent_context_and_historical_withdrawal(self):
        self.open()
        self.finish(historical=True)
        with self.f.agent.store(write=True) as db:
            agent_inference.grant(db, self.f.agent.actor, private=True, payer="local", **hire.LOCAL)
        self.f.agent.prefer("llama:local")
        event = self.later(local=True,historical=True)
        self.assertEqual(self.claude.request.call_count, 1)
        recent = next(r for r in self.f.agent.reflections("compiler") if r["insight"]==LOCAL_LESSON)
        self.assertIn(event, recent["events"])
        self.f.agent.prefer(CLAUDE, effort="low")
        self.ask("Any further compiler tips?")
        current = self.reply("I'll review the notes.")
        self.assertIn(LOCAL_LESSON, str(current))
        self.withdraw_reply()
        self.ask("What compiler tips remain?")
        after = self.reply("I'll check what remains.")
        self.assertNotIn(LOCAL_LESSON, str(after))
        self.assertNotIn(SPOKEN_REPLY, str(after))
        self.assertIn(recall.LESSON, str(after))
        self.separate()

    def speech(self, query):
        self.ask(query)
        packet = self.reply("I will check.")
        return [source["text"] for r in packet["your_memory"]["reminders"] if r["kind"]=="speech"
                for source in r["sources"]]

    def test_owner_context_for_immediate_reply_but_no_expansion_in_signed_search(self):
        self.open()
        self.finish(historical=True)
        with patch.object(hire, "NOW", self.call.clock):
            result = agent_arrival.call(self.f.agent, "history", agent_history.selector("logs"), self.f.send)
        self.assertEqual([s["text"] for s in result["result"]["speech"]], [SPOKEN_REPLY])
        self.assertEqual(self.speech("Which logs were discussed?"), [SPOKEN_REPLY, SPOKEN])

    def test_explicit_call_reference_can_find_a_word_that_usually_describes_the_channel(self):
        self.open()
        self.finish(calls.line("Which action?"), dict(calls.line("I chose to send it.",500),role="assistant"),historical=True)
        self.assertIn("I chose to send it.", self.speech("Did we discuss send in the Studio call?"))
        self.withdraw_reply()
        self.assertNotIn("I chose to send it.", self.speech("Did we discuss send in the Studio call?"))

    def test_a_long_pause_does_not_link_unrelated_remarks(self):
        self.open()
        self.finish(calls.line(SPOKEN), dict(calls.line(SPOKEN_REPLY, 1301), role="assistant"),historical=True)
        self.assertEqual(self.speech("What about the compiler?"), [SPOKEN])

    def test_acknowledged_dm_between_utterances_breaks_the_pair(self):
        self.open()
        update = cloud_voice.process(self.call.service, live.TICKET, dict(lines=[calls.line(SPOKEN)]))
        self.assertEqual(update["saved"], 0)
        with self.f.db() as db:
            before=db.execute("SELECT dm_cursor FROM org_calls WHERE ticket=%s",(live.TICKET,)).fetchone()[0]
        key = self.ask("Pause for a moment.")
        inbox = cloud_voice.process(self.call.service, live.TICKET, {})
        self.assertEqual(inbox["through"], key)
        cloud_voice.process(self.call.service, live.TICKET, dict(through=key))
        self.reply("Paused.")
        self.finish(calls.line(SPOKEN),dict(calls.line(SPOKEN_REPLY,500),role="assistant"),
                    historical=True,cursors={0:before,1:key})
        self.assertEqual(self.speech("What about the compiler?"), [SPOKEN])

    def withdraw_reply(self):
        with self.f.db() as db:
            note, = db.execute("SELECT note FROM org_spoken WHERE start_ms=500").fetchone()
            org_knowledge.withdraw(db, note, now=self.call.clock)

    def test_withdrawn_turn_cannot_be_skipped_to_find_another_reply(self):
        self.open()
        self.finish(calls.line(SPOKEN), dict(calls.line(SPOKEN_REPLY, 500), role="assistant"),
                    dict(calls.line("Blueberry release.", 1000), role="assistant"),historical=True)
        self.withdraw_reply()
        self.assertEqual(self.speech("What about the compiler?"), [SPOKEN])

    def test_withdrawal_of_companion_during_generation_prevents_stale_delivery(self):
        self.open()
        self.finish(historical=True)
        self.ask("What about the compiler?")
        start = len(self.f.sent)
        def withdraw():
            self.withdraw_reply()
            return self.claude.getresponse.return_value
        self.claude.getresponse.side_effect = withdraw
        packet = self.reply("Check the Juniper logs.", expected="held")
        self.assertIn(SPOKEN_REPLY, str(packet))
        self.assertFalse([p for p in self.f.sent[start:] if p["action"]=="deliver"])

    def test_a_nearby_answer_cannot_displace_a_direct_match(self):
        self.open()
        words = ("Compiler enabled.", "Compiler version ready.", SPOKEN)
        self.finish(*(calls.line(text, i*500) for i, text in enumerate(words)),
                    dict(calls.line(SPOKEN_REPLY, 1500), role="assistant"),historical=True)
        self.assertCountEqual(self.speech("What about the compiler?"), words)

    def test_spoken_request_stays_private_and_explicit_typed_request_returns_to_live_once(self):
        self.open()
        self.call.clock += 2
        question = "Check the Juniper compiler."
        answer = "Juniper compiled successfully."
        packet = dict(lines=[calls.line(question)], tools=[calls.tool("studio_work", request=question)])
        service = self.call.service
        denied = cloud_voice.process(service, live.TICKET, packet)
        self.assertEqual(denied["saved"],0)
        self.assertNotIn("message_id",denied)
        self.assertIn("own worker",str(denied["events"]))
        self.assertEqual(self.claude.request.call_count,1)
        event=self.ask(question)
        queued=cloud_voice.process(service,live.TICKET,{})
        self.assertEqual(queued["through"],event)
        self.assertIn(question,str(queued["events"]))
        cloud_voice.process(service,live.TICKET,dict(through=event))
        text = self.reply(answer)
        self.assertEqual(text["message"], question)
        self.assertIn(recall.LESSON, str(text["your_memory"]))
        result = cloud_voice.process(service, live.TICKET, dict(through=event))
        # The reflection-backed private reply is visible to the owner, not
        # automatically replayed into a second model context by Studio.
        self.assertFalse(result["events"])
        self.assertGreater(result["through"],event)
        from studio import org_chat
        with self.f.db() as db:
            self.assertIn(answer,[m["body"] for m in org_chat.history(db,self.call.clock,"dm:coordinator")["items"]])
        cloud_voice.process(service,live.TICKET,dict(through=result["through"]))
        # An ordinary explicit typed reply without isolated source context
        # remains available to this call; no implicit private-memory relay.
        question2=self.ask("Can you send a short status update?")
        queued2=cloud_voice.process(service,live.TICKET,{})
        self.assertEqual(queued2["through"],question2)
        cloud_voice.process(service,live.TICKET,dict(through=question2))
        update_text="Build check complete."
        with patch.object(hire,"NOW",self.call.clock):
            item,=agent_arrival_mail.poll(self.f.agent,self.f.send)["result"]["messages"]
            self.assertEqual(item["id"],question2)
            agent_arrival_mail.deliver(self.f.agent,question2,update_text,self.f.send)
        notice=cloud_voice.process(service,live.TICKET,{})
        update,=notice["events"]
        self.assertIn(update_text,update["content"])
        self.assertFalse(cloud_voice.process(service,live.TICKET,dict(through=notice["through"]))["events"])
        self.assertEqual(self.claude.request.call_count, 2)
        self.separate()

    def test_same_host_sibling_receives_only_its_own_memory(self):
        self.open()
        self.finish()
        with patch.object(hire, "NOW", self.call.clock):
            child = self.f.invite(self.call.cfg)
            self.f.place()
            self.f.sweep(self.call.cfg)
        self.assertTrue(agent_arrival.voice(child, self.f.send,enabled=True,worker=True,meet=True)["enabled"])
        slot, = agent_hiring.summary(self.f.agent, self.call.cfg)["slots"]
        own = "Prefer concise notes on Granite."
        child.memory(enabled=True, core=[child.remember(own)])
        self.approve(child)
        member = agent_arrival.receipt(child)["member"]
        self.ask("What did we agree to for the compiler?", member=member)
        packet = self.reply("I have no record of an agreement.", slot=slot["slot"])
        self.assertIn(own, str(packet))
        self.new_peer("session_child")
        self.call.start_ticket("second_private_call_07",member)
        self.assertIn(own, str(self.commands))
        self.assertNotIn(own, str((self.call.wire, self.posts)))
        for word in ("Juniper", "Magnolia", self.call.secret, PROFILE, recall.LESSON):
            self.assertNotIn(word, str((packet, self.commands, self.posts, self.call.wire)))
        self.assertEqual(child.reflections("compiler"), [])
        self.separate()

    async def meeting(self):
        self.grant.context = "meet"
        session = dict(id=self.sid, model=cloud_voice.MODEL)
        self.server_event = sdk.event("session.started", session=session)
        self.terminal = sdk.event("session.closed", reason="remote_hangup", session=session, usage={"seconds":9})
        service, actor = self.call.service, "coordinator"
        invite = meet_fixtures.event(actor, self.call.clock)
        with self.f.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""", (actor, actor, invite.address, self.call.clock))
        cloud_voice.reserve(service, actor, invite.ticket, room=invite.room, expiry=invite.end, invitation=invite)
        cloud_meet._name(service, invite)
        cloud_meet._bot(service, invite.ticket, "bot_synthetic")
        identity = cloud_voice.credential(service, invite.ticket, address=invite.address)
        # session.started confirms the connection. The signed history
        # read can still be in flight and hangup cancels further appends.
        from threading import Event
        opened=Event()
        refresh=agent_live_sdk._Relay.refresh_context
        async def observe(relay):
            await refresh(relay)
            opened.set()
        self.enterContext(patch.object(agent_live_sdk._Relay,"refresh_context",observe))
        async with cloud_operator_live.meeting(identity) as stream:
            profile = cloud_voice.preflight(service, invite.ticket, address=invite.address,
                                             admitted=True, expected=identity)
            await stream.send(dict(type="session.start", session=profile))
            first = await stream.recv()
            self.assertEqual(first.type, "session.started")
            cloud_voice.mark_live(service, invite.ticket, first.session.id)
            self.assertTrue(await asyncio.to_thread(opened.wait,10), "opening context did not finish")
            await stream.send(dict(type="session.close"))
            terminal = await stream.recv()
            self.assertEqual((terminal.type, terminal.usage.seconds), ("session.closed",9))

    def test_same_person_in_meet_reopens_history_only_in_its_own_reasoning(self):
        self.open()
        self.finish()
        self.new_peer("meeting_7")
        asyncio.run(self.meeting())
        start,*hints,stop=self.commands
        self.assertEqual((start["type"],stop["type"]),("session.start","session.close"))
        self.assertTrue(hints)
        self.assertTrue(all(cmd["type"]=="session.thinking.append" and
                            cmd["event_id"].startswith("hint-") for cmd in hints))
        private="".join(cmd["content"] for cmd in hints)
        self.assertIn(QUESTION,private)
        self.assertIn('"audience":"direct"',private)
        for secret in (self.call.secret,PROFILE,KEY,*pool.VALUES):
            self.assertNotIn(secret,private)
        self.assertFalse(self.posts)
        key, = self.live_keys
        self.assertIn(key, ["Bearer "+key for key in pool.VALUES])
        for secret in (self.call.secret, PROFILE, recall.LESSON, "Magnolia", "Juniper", KEY, *pool.VALUES):
            self.assertNotIn(secret, str((start, stop, self.call.wire)))
        with self.f.agent.store() as db:
            rows = db.execute("SELECT channel,seconds,final FROM agent_live_calls ORDER BY rowid")
            self.assertEqual(list(map(tuple, rows)), [("Studio call",2,1), ("Meet",9,1)])
