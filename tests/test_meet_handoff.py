"""Two admitted workers, no live providers or external meetings."""
import asyncio
from contextlib import asynccontextmanager
from importlib.util import find_spec
import json
from types import SimpleNamespace as Event
import time
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from studio import agent_live_sdk, cloud_meet, cloud_meet_handoff as handoff
from tests.anam_local import MEDIA, Session, profile, text_client, until


def question(member="right", message="Which finding do you disagree with?", invite=True):
    return dict(type="function_call", id="fn", name=handoff.NAME, status="completed",
                call_id="ask_1", arguments=json.dumps(dict(member=member, message=message, invite=invite)))


class Handoff(IsolatedAsyncioTestCase):
    def setUp(self):
        self.floor = cloud_meet.Floor()
        self.left = self.join("left")
        self.right = self.join("right")

    def join(self, actor, room="session"):
        self.floor.appointments[actor] = room
        # Even identical names must address different members.
        return handoff.Seat(self.floor, actor, "Alex", AsyncMock(), lambda: True)

    def ack(self, event):
        if event["type"] == "session.thinking.append":
            self.right.observe(Event(type="session.thinking.appended", client_event_id=event["event_id"]))

    async def result(self, item):
        result = await self.left.answer(self.left.request(item))
        self.assertEqual(result["item"]["call_id"], "ask_1")
        return json.loads(result["item"]["output"])

    async def test_membership_and_same_link_different_appointments(self):
        unrelated = self.join("other", "later")
        self.assertEqual(await self.result(question("", "", False)),
                         {"members": [{"member": "right", "name": "Alex"}]})
        for target in ("other", "unlisted", "Alex", "left"):
            self.assertEqual((await self.result(question(target)))["status"], "unavailable")
        for bad in ("", "one" * 300, "join1_synthetic", "password=0123456789abcdefghij",
                    "https://user:synthetic@example.com/path"):
            self.assertEqual((await self.result(question(message=bad)))["status"], "unavailable")
        self.right.live.send.assert_not_awaited()
        unrelated.live.send.assert_not_awaited()

    async def test_ordinary_technical_discussion_accepts_public_links(self):
        self.right.live.send.side_effect = self.ack
        message = "Review the API key handling documented at https://github.com/example/repo."
        result = await self.result(question(message=message, invite=False))
        self.assertEqual(result, dict(status="acknowledged", invited=False))
        event = self.right.live.send.await_args.args[0]
        self.assertEqual(event["type"], "session.thinking.append")
        self.assertEqual(json.loads(event["content"].removeprefix("Meet handoff "))["message"], message)

    async def test_neither_rejoin_nor_revocation_can_inherit_a_pending_question(self):
        request = self.left.request(question())
        replacement = self.join("right")
        self.right.close()
        self.assertEqual((await self.left.answer(request))["item"]["output"], '{"status":"unavailable"}')
        replacement.authorized = lambda: False
        self.assertEqual((await self.result(question()))["status"], "unavailable")
        replacement.authorized = lambda: True
        self.left.authorized = lambda: False
        self.assertEqual((await self.result(question()))["status"], "unavailable")
        self.right.live.send.assert_not_awaited()
        replacement.live.send.assert_not_awaited()

    async def test_wrong_ack_and_disconnect_never_invite_a_turn(self):
        task = asyncio.create_task(self.result(question()))
        await until(lambda: self.right.pending)
        self.right.observe(Event(type="session.thinking.appended", client_event_id="different"))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.right.close()
        self.assertEqual(await task, {"status": "unconfirmed"})
        self.assertEqual(self.right.live.send.await_count, 1)

    async def test_yield_to_new_speech_or_withdrawal_after_acceptance(self):
        def interrupt(event):
            self.ack(event)
            self.right.observe(Event(type="session.input_transcript.delta"))
        self.right.live.send.side_effect = interrupt
        self.assertEqual(await self.result(question()), dict(status="acknowledged", invited=False))
        self.left.observe(Event(type="session.input_transcript.delta"))
        def revoke(event):
            self.ack(event)
            self.left.authorized = lambda: False
        self.right.live.send.side_effect = revoke
        self.assertEqual(await self.result(question()), dict(status="acknowledged", invited=False))
        self.assertEqual(self.right.live.send.await_count, 2)

    async def test_message_only_and_one_turn_without_ping_pong(self):
        self.right.live.send.side_effect = self.ack
        self.assertEqual(await self.result(question(invite=False)), dict(status="acknowledged", invited=False))
        self.assertEqual(await self.result(question()), dict(status="acknowledged", invited=True))
        self.assertEqual((await self.result(question()))["status"], "unavailable")
        reverse = self.right.request(question("left"))
        self.assertIn("unavailable", (await self.right.answer(reverse))["item"]["output"])
        self.left.live.send.assert_not_awaited()
        events = [call.args[0] for call in self.right.live.send.await_args_list]
        self.assertEqual([e["type"] for e in events],
                         ["session.thinking.append"] * 2 + ["session.instructions.append"])
        self.assertIn("Which finding", events[1]["content"])
        self.assertNotIn("Which finding", events[2]["content"])
        self.assertIsNone(self.right.pending)

    async def test_other_sender_cannot_offer_a_second_turn_to_same_member(self):
        third = self.join("third")
        self.right.live.send.side_effect = self.ack
        self.assertEqual(await self.result(question()), dict(status="acknowledged", invited=True))
        request = third.request(question())
        denied = await third.answer(request)
        self.assertEqual(json.loads(denied["item"]["output"]), dict(status="unavailable"))
        self.assertEqual(self.right.live.send.await_count, 2)
        self.right.observe(Event(type="session.input_transcript.delta"))
        request = third.request(question())
        self.assertEqual(json.loads((await third.answer(request))["item"]["output"]),
                         dict(status="acknowledged", invited=True))

    async def test_backlogged_request_never_opens_an_old_turn(self):
        self.right.live.send.side_effect = self.ack
        request = self.left.request(question())
        self.right.observe(Event(type="session.input_transcript.delta"))
        result = await self.left.answer(request)
        self.assertEqual(json.loads(result["item"]["output"]), dict(status="acknowledged", invited=False))
        self.assertEqual(self.right.live.send.await_count, 1)
        with patch.object(handoff, "_WINDOW", .01):
            request = self.left.request(question())
        await asyncio.sleep(.02)
        result = await self.left.answer(request)
        self.assertEqual(json.loads(result["item"]["output"]), dict(status="unavailable"))
        self.assertEqual(self.right.live.send.await_count, 1)

    async def test_discovery_omits_revoked_or_unavailable_seats_independently(self):
        other = self.join("other")
        revoked = self.join("revoked")
        def unavailable():
            raise RuntimeError("Not reachable")
        other.authorized = unavailable
        revoked.authorized = lambda: False
        self.assertEqual(await self.result(question("", "", False)),
                         dict(members=[dict(member="right", name="Alex")]))
        self.right.active = lambda: False
        request = self.left.request(question("right"))
        self.assertEqual(json.loads((await self.left.answer(request))["item"]["output"]),
                         dict(status="unavailable"))
        self.right.close()
        self.assertNotIn("right", self.floor.seats)

    async def test_new_speaker_before_invitation_yields_even_if_now_quiet(self):
        def interrupt(event):
            self.ack(event)
            self.floor.claim_frame("third", b"\x01\x00")
            self.floor.until = time.monotonic() - .01
        self.right.live.send.side_effect = interrupt
        self.assertEqual(await self.result(question()), dict(status="acknowledged", invited=False))
        self.assertEqual(self.right.live.send.await_count, 1)

    async def test_operator_rechecks_grant_before_context_and_turn_notices(self):
        for kind in ("session.thinking.append", "session.instructions.append"):
            with self.subTest(kind=kind):
                grant = Event(api_key="sentinel-not-in-content", context="meet", current=lambda: False)
                live = Event(send=AsyncMock(return_value=None))
                relay = agent_live_sdk._Relay(grant, live, None, [], "test")
                incoming = AsyncMock(return_value=dict(type=kind, delegation_id=None,
                                      content="A colleague's handoff", event_id="a"))
                with self.assertRaises(ValueError):
                    await relay.incoming(incoming)
                live.send.assert_not_awaited()

    async def test_worker_refuses_optional_invalid_handoff_without_ending_call(self):
        for bad in ("x" * 9000, "password=0123456789abcdefghij", "sentinel-not-in-content"):
            with self.subTest(bad=bad[:16]):
                grant = Event(api_key="sentinel-not-in-content", context="meet", current=lambda: True)
                live = Event(send=AsyncMock(return_value=None))
                relay = agent_live_sdk._Relay(grant, live, None, [handoff.NAME], "test")
                routed = await relay.delegation(dict(type="response.output_item.done",
                                                     item=question(message=bad)))
                self.assertEqual(routed["item"]["call_id"], "ask_1")
                self.assertEqual(routed["item"]["arguments"], "{}")
                result = await self.left.answer(self.left.request(routed["item"]))
                self.assertEqual(json.loads(result["item"]["output"]), dict(status="unavailable"))
                incoming = AsyncMock(side_effect=[result, dict(type="response.create"),
                                                    dict(type="session.close")])
                await relay.incoming(incoming)
                self.assertEqual([call.args[0] for call in live.send.await_args_list],
                                 [result, dict(type="response.create")])
                self.assertFalse(relay.pending)
        self.right.live.send.assert_not_awaited()

    async def test_capability_is_optional_and_private_ring_handshake_unchanged(self):
        from studio import agent_live_command, cloud_operator_live
        for flags, expected in (({}, False), ({"handoffs": True}, True),
                                ({"handoffs": "true"}, False)):
            @asynccontextmanager
            async def channel():
                yield AsyncMock(return_value=dict(type="ready", nonce="a"*64, **flags)), AsyncMock()
            async with cloud_operator_live.meeting(Event(route=cloud_operator_live.WORKER),
                                                    channel=channel()) as stream:
                self.assertIs(stream.handoffs, expected)
        for binding in (None, "private-ring"):
            send = AsyncMock()
            with patch.object(agent_live_command, "_admit", side_effect=ValueError):
                await agent_live_command.session(None, None, AsyncMock(), send, binding=binding)
            ready = send.await_args_list[0].args[0]
            self.assertEqual(ready["type"], "ready")
            self.assertIs(ready["displays"], True)
            self.assertIs(ready.get("handoffs", False), binding is None)

    def test_meet_only_tool_contract(self):
        config = profile()
        handoff.offer(config)
        tools = config["delegation"]["responses"]["tools"]
        self.assertEqual(agent_live_sdk._tools(tools, True), {handoff.NAME})
        with self.assertRaises(ValueError):
            agent_live_sdk._tools(tools, False)


class Socket:
    def __init__(self):
        self.stop = asyncio.Event()

    async def __aiter__(self):
        await self.stop.wait()
        return
        yield

    async def send(self, packet):
        pass


@skipUnless(all(find_spec(x) for x in ("anam","av","aiortc","openai","webrtcvad","PIL")),
                                   "Install the optional call media dependencies")
class MeetPair(IsolatedAsyncioTestCase):
    async def stop_worker(self, worker):
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    async def test_busy_anam_retains_text_but_not_an_expired_invitation(self):
        from studio.agent_anam import Conversation
        observed = []
        model = await self.enterAsyncContext(text_client([[]], observed))
        media = Session()
        agent = Conversation(model, media.client, MEDIA)
        self.addAsyncCleanup(agent.close)
        await agent.send(dict(type="session.start", session=profile()))
        self.assertEqual((await agent.recv()).type, "session.started")
        agent.heard = 0
        await agent.send(dict(type="session.thinking.append", delegation_id=None,
                              event_id="text", content="A colleague's question"))
        self.assertEqual((await agent.recv()).client_event_id, "text")
        await agent.send(dict(type="session.instructions.append", delegation_id=None,
                              event_id="turn", content=handoff._TURN))
        self.assertEqual((await agent.recv()).client_event_id, "turn")
        self.assertFalse(observed)
        await media.words("human", "Let's check the result")
        await until(lambda: observed)
        self.assertIn("A colleague's question", str(observed[0]["input"]))
        self.assertNotIn(handoff._TURN, str(observed[0]["input"]))

    async def test_anam_invitation_cannot_interrupt_pending_tool_continuation(self):
        from studio.agent_anam import Conversation
        observed = []
        model = await self.enterAsyncContext(text_client([[question()], [], []], observed))
        media = Session()
        agent = Conversation(model, media.client, MEDIA)
        self.addAsyncCleanup(agent.close)
        config = profile()
        handoff.offer(config)
        await agent.send(dict(type="session.start", session=config))
        self.assertEqual((await agent.recv()).type, "session.started")
        await media.words("human", "Ask the other reviewer to weigh in.")
        await until(lambda: agent.calls and agent.reply.done())
        await agent.send(dict(type="response.item.create", item=dict(type="function_call_output",
                              call_id="ask_1", output="A completed tool result.")))
        self.assertEqual(agent.continue_turn, agent.turn)
        self.assertFalse(agent.calls)
        # Another visit can append between these two separate Studio events.
        await agent.send(dict(type="session.thinking.append", delegation_id=None,
                              event_id="text", content="A colleague's question"))
        await agent.send(dict(type="session.instructions.append", delegation_id=None,
                              event_id="turn", content=handoff._TURN))
        self.assertTrue(agent.reply.done())
        self.assertEqual(len(observed), 1)
        await agent.send(dict(type="response.create"))
        await until(lambda: agent.reply.done() and len(observed) >= 2)
        self.assertEqual(len(observed), 2)
        self.assertIn("A completed tool result.", str(observed[1]["input"]))
        self.assertIn("A colleague's question", str(observed[1]["input"]))
        self.assertNotIn(handoff._TURN, str(observed[1]["input"]))

    async def test_two_anam_workers_exchange_once_and_can_decline(self):
        from studio.agent_anam import Conversation
        floor = cloud_meet.Floor()
        sockets, tasks, agents, requests, batches, spoken = [], [], [], [], [], []
        workers = []
        def record(batch):
            self.assertNotIn("lines",batch)
            batches.append(batch)
            return dict(events=[],saved=0,relay_until=86400000)
        async def join(actor, replies):
            floor.appointments[actor] = "review"
            observed = []
            requests.append(observed)
            model = await self.enterAsyncContext(text_client(replies, observed))
            media = Session()
            agent = Conversation(model, media.client, MEDIA)
            self.addAsyncCleanup(agent.close)
            config = profile()
            handoff.offer(config)
            await agent.send(dict(type="session.start", session=config))
            self.assertEqual((await agent.recv()).type, "session.started")
            socket = Socket()
            sockets.append(socket)
            agents.append(agent)
            # Exercise the real worker wire normalization: private completed
            # Anam input is captured, then mapped to the existing Meet stream.
            from studio.cloud_operator_live import _event
            from tests.test_agent_live_sdk import Grant
            grant = Grant()
            grant.context, grant.media = "meet", MEDIA
            wire = asyncio.Queue()
            relay = agent_live_sdk._Relay(grant, agent, wire.put, [handoff.NAME], media.session_id)
            writer = asyncio.create_task(relay._remember())
            async def outgoing():
                try:
                    await relay.outgoing()
                finally:
                    await relay.captions.put(None)
                    await writer
                    await wire.put(None)
            worker = asyncio.create_task(outgoing())
            self.addAsyncCleanup(self.stop_worker, worker)
            workers.append(worker)
            async def frames():
                while (item:=await wire.get()) is not None:
                    yield _event(item)
            class Wire:
                def __aiter__(self):
                    return frames()
                async def send(self, data):
                    return await agent.send(data)
            tasks.append(asyncio.create_task(cloud_meet.relay(socket, Wire(), "bot_"+actor, actor, floor,
                         record, name=actor.title(), permitted=lambda: True, handoff=lambda: True,
                         observe=spoken.extend)))
            return media, grant

        try:
            left, left_grant = await join("left", [[question()], []])
            right, right_grant = await join("right", [[]])
            await until(lambda: len(floor.seats) == 2)
            await left.words("human", "Ask the other reviewer to weigh in.")
            await until(lambda: len(requests[0]) == 2 and len(requests[1]) == 1)
            reply = requests[0][-1]["input"][-1]
            self.assertEqual(json.loads(reply["output"]), dict(status="acknowledged", invited=True))
            self.assertIn("Which finding", requests[1][0]["input"][0]["content"])
            self.assertNotIn("Ask the other reviewer", str(requests[1]))
            # Same function ID cannot issue another invitation or trigger a second response.
            await agents[0]._event("response.output_item.done", origin_turn=agents[0].turn, item=question())
            await agents[0]._event("response.completed", origin_turn=agents[0].turn, response=dict(id="following", usage={}))
            await until(lambda: any(b.get("responses") and b["responses"][0]["id"]=="following" for b in batches))
            self.assertEqual([len(rows) for rows in requests], [2, 1])
            self.assertFalse(right.speech)
        finally:
            for socket in sockets:
                socket.stop.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 6)
            await asyncio.wait_for(asyncio.gather(*workers), 2)
        self.assertEqual([line["text"] for line in spoken],["Ask the other reviewer to weigh in."])
        from studio import agent_call_memory
        self.assertEqual([line["delta"] for line in left_grant.observations
                          if line["type"]==agent_call_memory.INPUT_COMPLETE],
                         ["Ask the other reviewer to weigh in."])
        self.assertFalse(any(line.get("delta")=="Ask the other reviewer to weigh in." for line in right_grant.observations))
        self.assertNotIn("Ask the other reviewer",str(batches))
        self.assertFalse(floor.seats)
