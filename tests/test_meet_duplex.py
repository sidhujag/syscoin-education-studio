"""Meet and private Studio call context with a real worker and in-memory SDK peers."""
import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import cloud_live_chat, cloud_meet as meet, cloud_operator_live, cloud_voice as voice
from studio import agent_live_sdk, agent_observation_turn, org_attendance
from tests import test_agent_cross_provider as workers, test_agent_live_sdk as sdk
from tests import test_live_connection as connection, test_meet_receipts, meet_fixtures


def timers():
    # Only the Meet relay uses these gates. The SDK and database run normally.
    ticks = {seconds: asyncio.Queue() for seconds in (.2, 1, 2)}

    async def sleep(seconds):
        gate = asyncio.Event()
        ticks[seconds].put_nowait(gate)
        await gate.wait()

    clock = SimpleNamespace(**vars(asyncio))
    clock.sleep = sleep
    return clock, ticks


class Duplex(TestCase):
    def setUp(self):
        self.peer = p = workers.CrossProvider()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.service = p.call.service

    def test_private_start_does_not_export_history_and_quiet_update_carries_new_message_once(self):
        p = self.peer
        p.open()
        self.assertNotIn(workers.QUESTION, str(p.posts))
        fresh = "What do we need from the graphics team?"
        event = p.ask(fresh)
        self.assertNotIn(fresh, str(p.posts))
        from studio import agent_messages
        update=agent_messages.events(p.f.agent,p.f.send,after=event-1)
        frame,=update["events"]
        self.assertEqual((frame["id"],frame["text"]),(event,fresh))
        self.assertFalse(agent_messages.events(p.f.agent,p.f.send,cursor=update["cursor"])["events"])
        self.assertEqual(voice.process(self.service,connection.TICKET,{},status_only=True)["events"],[])
        p.finish()

    def test_ordinary_meet_poll_delivers_owner_and_worker_messages_without_browser_refresh(self):
        asyncio.run(self.exchange("Who is the Cypress speaker?"))

    def test_private_meet_speech_available_without_repeating_subject(self):
        asyncio.run(self.exchange("What did they just say in Meet?"))

    def test_private_meet_speech_available_without_naming_call(self):
        asyncio.run(self.exchange("Who just spoke about our work?"))

    def test_signed_replay_before_explicit_claim_delivers_each_dm_once(self):
        asyncio.run(self.exchange("Which speaker joined Cypress?",replay="before"))

    def test_signed_replay_after_explicit_ack_delivers_each_dm_once(self):
        asyncio.run(self.exchange("Which speaker joined Cypress?",replay="after"))

    def test_reserved_messages_do_not_hide_other_input_after_claim_expiry(self):
        asyncio.run(self.exchange("Read the agenda first.",replay="pending"))

    async def exchange(self, question, *, replay=None):
        # Neither a chat refresh nor a manual Guidance.ready signal participates.
        clock, ticks = timers()
        p = self.peer
        p.teach()
        p.new_peer("session_meet")
        p.grant.context = "meet"
        if replay:
            # Gate only the background wake. Exercise the actual signed read,
            # provider append and forwarding acknowledgement in either order.
            opened=asyncio.get_running_loop().create_future()
            async def gate(worker,wake):
                await worker._opening_context
                opened.set_result(worker)
                await asyncio.Future()
            self.enterContext(patch.object(agent_live_sdk._Relay,"_context_updates",gate))
            def hints():
                return "".join(c["content"] for c in p.commands if c.get("event_id","").startswith("hint-"))
        session = dict(id=p.sid, model=voice.MODEL)
        p.server_event = sdk.event("session.started", session=session)
        p.terminal = sdk.event("session.closed", reason="close_requested", session=session, usage={"seconds":9})
        service, actor, bot = self.service, "coordinator", "bot_synthetic"
        invite = meet_fixtures.event(actor, p.call.clock)
        with p.f.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""", (actor, actor, invite.address, p.call.clock))
        from tests.meet_fixtures import choose_join
        choose_join(service, invite)
        voice.reserve(service, actor, invite.ticket, room=invite.room, expiry=invite.end, invitation=invite)
        meet._name(service, invite)
        meet._bot(service, invite.ticket, bot)
        identity = voice.credential(service, invite.ticket, address=invite.address)
        async with asyncio.timeout(12 if replay else 6), cloud_operator_live.meeting(identity) as stream:
            profile = voice.preflight(service, invite.ticket, address=invite.address, admitted=True, expected=identity)
            await stream.send(dict(type="session.start", session=profile))
            first = await stream.recv()
            self.assertEqual(first.type, "session.started")
            voice.mark_live(service, invite.ticket, first.session.id)
            with p.f.db() as db:
                reference = org_attendance.view(db, actor, p.call.clock)["reference"]

            if replay=="pending":
                # Keep the signed call open without starting the forwarding
                # service. Its idle socket timeout must not drive this test.
                worker=await opened
                p.ask(question)
                pending=[f"Pending handoff [{i}]" for i in range(12)]
                for body in pending:
                    p.ask(body,meet_reference=reference)
                p.call.clock+=60
                for _ in range(3):
                    await worker.refresh_context()
                for body in [question,*pending]:
                    self.assertEqual(hints().count(body),1,body)
                self.assertFalse(any(c.get("event_id","").startswith("chat-") for c in p.commands))
                with p.f.db() as db:
                    self.assertEqual(db.execute("""SELECT count(*) FROM org_meet_chat
                        WHERE sent IS NULL AND received IS NULL""").fetchone()[0],len(pending))
                await stream.send(dict(type="session.close"))
                self.assertEqual((await stream.recv()).type,"session.closed")
                return

            def status(path, *, timeout):
                return {"state":"joined_recording"}

            guide = cloud_live_chat.Guidance(service, invite, bot,
                lambda: meet._can_view(service, status, invite, bot, None), lambda:"")
            observed, saved, frames = asyncio.Queue(), asyncio.Queue(), asyncio.Queue()
            loop = asyncio.get_running_loop()
            observe, send = guide.observe, p.send

            def notice(event):
                if event.type=="session.thinking.appended":
                    self.assertFalse(event.client_event_id.startswith("hint-"))
                observe(event)
                observed.put_nowait(event.type)

            async def sent(data):
                await send(data)
                # Observe only the explicitly addressed delivery receipts here.
                # The worker receives its local history on a separate private path.
                cmd=p.commands[-1]
                if cmd["type"]=="session.thinking.append" and not cmd["event_id"].startswith("hint-"):
                    frames.put_nowait(cmd)

            def record(batch):
                self.assertNotIn("lines",batch)
                result = voice.process(service, invite.ticket, batch, meeting=True,
                                       terminal=batch.pop("terminal",False))
                loop.call_soon_threadsafe(saved.put_nowait, result)
                return result

            guide.observe, p.send = notice, sent
            socket = test_meet_receipts.Peer()
            with patch.object(meet, "asyncio", clock):
                relay = asyncio.create_task(meet.relay(socket, stream, bot, actor, meet.Floor(), record,
                                                       guidance=guide))
                control = asyncio.create_task(meet._control(service, invite.ticket, guide.ready))
                try:
                    poll = await ticks[1].get()
                    await ticks[2].get()  # The periodic transcript heartbeat stays asleep.
                    speech = "The Cypress speaker is Emma."
                    p.ws.put_nowait(sdk.event("session.input_transcript.delta", delta=speech,
                                             start_ms=10, end_ms=150))
                    self.assertEqual(await observed.get(), "session.input_transcript.delta")
                    self.assertTrue(saved.empty())
                    (await ticks[.2].get()).set()
                    self.assertEqual((await saved.get())["saved"],0)
                    answer = "Emma is speaking on Cypress."
                    if replay:
                        worker=await opened
                        async def room_turn(text,offset):
                            # Keep the simulated conversation active while
                            # the worker processes several signed exchanges.
                            p.ws.put_nowait(dict(type="session.input_transcript.delta",
                                                event_id=f"turn_{offset}",delta=text,
                                                start_ms=offset,end_ms=offset+100))
                            self.assertEqual(await observed.get(),"session.input_transcript.delta")
                    event = p.ask(question, meet_reference=reference)
                    self.assertTrue(frames.empty())
                    if replay=="before":
                        # Even a failed delivery cannot suppress the original DM.
                        released=loop.create_future()
                        unsent=guide._unsent
                        def release(message,retry):
                            unsent(message,retry)
                            loop.call_soon_threadsafe(released.set_result,(message,retry))
                        with patch.object(guide,"_unsent",release), patch.object(guide,"authorized",
                                side_effect=cloud_live_chat.cloud_live_screen.StatusUnavailable):
                            poll.set()
                            poll=await ticks[1].get()
                            self.assertEqual(await released,(event,True))
                            self.assertTrue(frames.empty())
                    for text in (question, answer):
                        if replay=="before":
                            await worker.refresh_context()
                            self.assertEqual(hints().count(text),1)
                            with p.f.db() as db:
                                self.assertEqual(tuple(db.execute("""SELECT sent,received FROM org_meet_chat
                                    WHERE sent IS NULL ORDER BY message LIMIT 1""").fetchone()),(None,None))
                        p.call.clock += 1
                        poll.set()
                        if replay!="before":
                            frame = await frames.get()
                            self.assertTrue(frame["content"].endswith(text))
                            self.assertEqual(await observed.get(), "session.thinking.appended")
                            await guide.flush()
                        poll = await ticks[1].get()
                        if replay:
                            await worker.refresh_context()
                            self.assertEqual(hints().count(text),int(replay=="before"))
                        if text == question:
                            with p.f.db() as db:
                                receipt=db.execute("SELECT received FROM org_meet_chat WHERE message=%s",
                                                   (event,)).fetchone()[0]
                                self.assertEqual(receipt is None,replay=="before")
                            packet = p.reply(answer,action="answer_meet")
                            recent=packet["your_memory"]["recent_observations"]
                            self.assertEqual({(item["source"],item["audience"],item["text"]) for item in recent if item["source"]=="studio_chat"},
                                             {("studio_chat","direct",workers.QUESTION),("studio_chat","direct",workers.ANSWER)})
                            # A matching observation can be ranked as a reminder.
                            # Both views refer to the same private, original fragment.
                            projected=[item for item in recent if item["source"]=="meet_calls"]
                            projected.extend(item for item in packet["your_memory"]["reminders"]
                                             if item["source_kind"]=="meet_calls")
                            shown, = projected
                            with p.f.agent.store() as db:
                                source, = [item for item in agent_observation_turn.observations(db,p.f.agent,["meet_calls"])
                                           if item["id"]==shown.get("source_id",shown.get("id"))]
                            line=source["body"]
                            self.assertEqual((line["source"],line["channel"],line["speech"],line["audience"],line["text"]),
                                             ("meet_calls","Meet","fragment","meeting",speech))
                            self.assertEqual((shown["speech"],shown["audience"]),("fragment","meeting"))
                            self.assertEqual(shown.get("text",shown.get("thought")).splitlines()[-1],speech)
                            self.assertEqual(str(packet["your_memory"]).count(speech),1)
                            self.assertNotIn(speech,str(p.posts))
                        if replay and text==question:
                            await room_turn("And which session follows?",200)
                    if replay:
                        await room_turn("Let's review the agenda.",400)
                        # A distinct ordinary event may repeat the exact text.
                        # It remains eligible and its correction retires it.
                        repeated=p.ask(question)
                        await worker.refresh_context()
                        self.assertEqual(hints().count(question),1+int(replay=="before"))
                        corrected="Instead, check the Aspen speaker."
                        p.ask(corrected,supersedes=repeated)
                        await worker.refresh_context()
                        self.assertEqual(hints().count(corrected),1)
                        self.assertIn("corrected or withdrawn",hints())
                        with p.f.db() as db:
                            self.assertEqual(db.execute("""SELECT count(*) FROM org_meet_chat
                                WHERE received IS NOT NULL""").fetchone()[0],0 if replay=="before" else 2)
                        with p.f.agent.store() as db:
                            items=agent_observation_turn.observations(db,p.f.agent,["studio_chat","meet_calls"])
                            originals=[i["body"] for i in items if i["source"]=="studio_chat"
                                       and i["source_id"] in (event,repeated)]
                            self.assertEqual(len(originals),2)
                            self.assertTrue(all(i["direction"]=="incoming" for i in originals))
                            self.assertEqual([i["body"]["direction"] for i in items if i["body"].get("text")==answer],
                                             ["outgoing"])
                            self.assertFalse(any(i["source"]=="meet_calls" and
                                (question in i["body"]["text"] or answer in i["body"]["text"]) for i in items))
                    ordinary = "Read this in Studio alone."
                    p.ask(ordinary)
                    poll.set()
                    await ticks[1].get()
                    self.assertFalse(guide.ready.is_set())
                    self.assertEqual(socket.frames, [])
                finally:
                    control.cancel()
                    socket.done.set()
                    await asyncio.gather(control, return_exceptions=True)
                    await relay
        public=[cmd for cmd in p.commands if not cmd.get("event_id","").startswith("hint-")]
        self.assertEqual([c["type"] for c in public],
                         ["session.start"]+["session.thinking.append"]*(0 if replay=="before" else 2)+["session.close"])
        local="".join(c["content"] for c in p.commands if c not in public)
        self.assertIn(workers.QUESTION,local)
        self.assertNotIn(workers.PROFILE,local)
        self.assertNotIn(p.call.secret,local)
        for private in (workers.QUESTION, workers.ANSWER, workers.PROFILE, p.call.secret, ordinary):
            self.assertNotIn(private, str(public))
        while not observed.empty():
            self.assertNotEqual(observed.get_nowait(),"session.thinking.appended")


class Checkpoint(IsolatedAsyncioTestCase):
    async def run_relay(self, stream):
        clock, self.ticks = timers()
        self.elapsed = 0
        self.saved, self.meters, self.committed = [], [], asyncio.Event()
        loop = asyncio.get_running_loop()

        def record(batch):
            self.assertNotIn("lines",batch)
            self.last_meter=batch.get("seconds")
            return dict(events=[],saved=0,relay_until=86400000)

        def observe(lines):
            if lines:
                self.saved.append([row["text"] for row in lines])
                self.meters.append(self.last_meter)
                self.committed.set()

        timeline = SimpleNamespace(monotonic=lambda:self.elapsed)
        with patch.object(meet, "asyncio", clock), patch.object(meet, "time", timeline):
            async with asyncio.timeout(3):
                await meet.relay(test_meet_receipts.Peer(),stream(),"bot","member",meet.Floor(),record,observe=observe)

    async def test_pending_checkpoint_never_flushes_a_split_number(self):
        async def stream():
            yield test_meet_receipts.words("For the release.", 0, 100, "input")
            early = await self.ticks[.2].get()
            yield test_meet_receipts.words("Set the fee to 0.", 100, 200, "input")
            early.set()
            await asyncio.sleep(0)
            self.assertFalse(self.committed.is_set())
            yield test_meet_receipts.words("5 SYS.", 200, 300, "input")
            yield test_meet_receipts.words("Thanks!", 301, 400, "input")
            (await self.ticks[.2].get()).set()
            await self.committed.wait()

        await self.run_relay(stream)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual("".join(self.saved[0]), "For the release.Set the fee to 0.5 SYS.Thanks!")

    async def test_pause_without_punctuation_still_uses_the_heartbeat(self):
        async def stream():
            yield test_meet_receipts.words("A new component", 0, 300, "input")
            first = await self.ticks[2].get()
            self.elapsed = 2
            first.set()
            second = await self.ticks[2].get()
            self.assertTrue(self.ticks[.2].empty())
            self.assertFalse(self.committed.is_set())
            self.elapsed = 4
            second.set()
            await self.committed.wait()

        await self.run_relay(stream)
        self.assertEqual(self.saved, [["A new component"]])

    async def test_caption_joins_the_played_packet_at_the_next_checkpoint(self):
        async def stream():
            yield SimpleNamespace(type="session.output_audio.delta",delta=test_meet_receipts.FRAME)
            yield test_meet_receipts.words("First.",0,20)
            yield test_meet_receipts.words("Next.",20,40)
            tick=await self.ticks[.2].get()
            yield SimpleNamespace(type="session.output_audio.delta",delta=test_meet_receipts.FRAME)
            tick.set()
            await self.committed.wait()
            self.assertEqual(self.saved,[["First.","Next."]])

        await self.run_relay(stream)
        self.assertEqual(self.meters,[None])

    async def test_opening_caption_can_arrive_before_its_packets(self):
        async def stream():
            yield test_meet_receipts.words("Welcome!", 100, 180)
            for _ in range(4):
                yield SimpleNamespace(type="session.output_audio.delta", delta=test_meet_receipts.FRAME)
            self.elapsed=2
            (await self.ticks[2].get()).set()
            await self.committed.wait()
            self.assertEqual(self.saved,[["Welcome!"]])

        await self.run_relay(stream)

    async def test_checkpoint_waits_for_actual_playback(self):
        async def stream():
            # Untimed PCM keeps an open audio window. Only the first 20 ms
            # have been played when the later transcript reaches the relay.
            yield SimpleNamespace(type="session.output_audio.delta", delta=test_meet_receipts.FRAME)
            yield test_meet_receipts.words("First.", 0, 20)
            (await self.ticks[.2].get()).set()
            await self.committed.wait()
            self.committed.clear()
            yield test_meet_receipts.words("Next.", 20, 40)
            (await self.ticks[.2].get()).set()
            await asyncio.sleep(0)
            self.assertFalse(self.committed.is_set())
            yield SimpleNamespace(type="session.output_audio.delta", delta=test_meet_receipts.FRAME)
            yield SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=1))
            await self.committed.wait()

        await self.run_relay(stream)
        self.assertEqual(self.saved, [["First."], ["Next."]])
        self.assertEqual(self.meters, [None, 1])
