"""Ordering of signed private tool receipts, optional context and teardown."""
import asyncio
from functools import partial
import json
from threading import Event
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from studio import agent_arrival as wire, agent_live_sdk, org_arrival_mail, org_arrivals, org_portraits, org_store
from tests import test_agent_live as fixture
from tests.borrowed_fixture import setup_fixture


class Socket:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.sent = []

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.inbox.get()

    async def send(self, packet):
        self.sent.append(packet)

    def tool(self, name, ident, arguments):
        item = dict(type="function_call", name=name, call_id=ident, arguments=json.dumps(arguments))
        self.inbox.put_nowait(NS(type="response.event", event=dict(type="response.output_item.done", item=item)))

    def close(self):
        self.inbox.put_nowait(NS(type="session.closed", session=NS(id="s1"), reason="remote_hangup",
                                 usage=NS(seconds=7)))


class CameraOrder(IsolatedAsyncioTestCase):
    async def test_context_cannot_overtake_a_committed_display(self):
        worker = setup_fixture(self, fixture.Live())
        self.enterContext(patch.object(org_portraits, "current", return_value="p01"))
        worker.agent.memory(enabled=True)
        wire.voice(worker.agent, worker.f.send, enabled=True, worker=True)
        grant = worker.reserve()
        grant.dispatch()
        grant.settle({"session_id": "s1"}, final=False)
        worker.outside(grant.ticket, state="live", seconds=0, remote="s1")
        with worker.f.db() as db:
            db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s", (grant.ticket,))
            db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",
                       (org_store.member(db, grant._record["member"])["sector"], grant.ticket))
        service = NS(config=NS(deployment="test-build"), vault=NS(metadata=lambda:dict(revision=1)))
        committed, release = Event(), Event()
        tools, pages = [], []

        def exchange(packet):
            if packet["action"] == "events":
                pages.append(packet["serial"])
            if "tool" not in packet["data"]:
                return worker.f.send(packet)
            tools.append(packet["data"]["tool"]["call_id"])
            with worker.f.db() as db:
                reply = org_arrivals.exchange(db, worker.now, packet, deployment="test-build",
                    handler=partial(org_arrival_mail.handle, service=service))
            committed.set()
            self.assertTrue(release.wait(5))
            return reply

        exchange.studio_origin = worker.f.send.studio_origin
        socket, browser = Socket(), AsyncMock(return_value=True)
        relay = agent_live_sdk._Relay(grant, socket, browser, {"present_steps"}, "s1", worker=object())
        with patch.object(wire, "https", return_value=exchange):
            socket.tool("present_steps", "camera-1", {"deck": '{"camera":true}'})
            reader = asyncio.create_task(relay.outgoing())
            try:
                self.assertTrue(await asyncio.to_thread(committed.wait, 3))
                # Give a signed context page a chance to overtake the tool.
                # Even while that read waits, the watchdog must be independent.
                refresh = asyncio.create_task(relay.refresh_context())
                await asyncio.wait({refresh}, timeout=.1)
                self.assertFalse(pages)
                status = await asyncio.to_thread(wire.voice, worker.agent, worker.f.send)
                self.assertTrue(status["enabled"])
                for action, data in (("status", {}), ("voice", dict(ticket=grant.ticket))):
                    reply = await asyncio.to_thread(wire.call, worker.agent, action, data, worker.f.send)
                    self.assertEqual(reply["state"], "placed")
                self.assertTrue(await asyncio.to_thread(grant.observer_current))
                release.set()
                await asyncio.wait_for(refresh, 3)
                self.assertTrue(pages)
                socket.tool("present_steps", "camera-1", {"deck": '{"camera":true}'})
                socket.tool("present_steps", "camera-2", {"deck": '{"camera":false}'})
                async with asyncio.timeout(3):
                    while socket.sent.count({"type":"response.create"}) < 2:
                        await asyncio.sleep(.005)
                socket.close()
                await asyncio.wait_for(reader, 3)
            finally:
                release.set()
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                await relay.abort()
        self.assertEqual(tools, ["camera-1", "camera-2"])
        self.assertEqual([(event["agent_camera_id"], event["agent_camera"]) for (event,), _ in
                          browser.await_args_list if event["type"] == "studio.display"],
                         [("camera-1", True), ("camera-2", False)])
        with worker.f.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT request FROM org_voice_tools ORDER BY request")], tools)

    async def _close_during_context(self, *, remote):
        started, release = Event(), Event()

        def stalled(query, seen):
            started.set()
            release.wait(5)
            return "Discard this late context."

        grant = NS(context="private", api_key="test-api-key", current=lambda:True, observer_current=lambda:True,
                   live_context=stalled, live_tool=Mock(), settle=Mock())
        socket, commands = Socket(), asyncio.Queue()
        relay = agent_live_sdk._Relay(grant, socket, AsyncMock(), {"studio_status"}, "s1", worker=object())
        pump = asyncio.create_task(relay.pump(commands.get))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            socket.tool("studio_status", "status-1", {"refresh_servers": False})
            async with asyncio.timeout(2):
                while "status-1" not in relay.pending:
                    await asyncio.sleep(.005)
            if remote:
                socket.send = AsyncMock(side_effect=ConnectionError("Provider already closed"))
            else:
                await commands.put(dict(type="session.close"))
                async with asyncio.timeout(2):
                    while not socket.sent:
                        await asyncio.sleep(.005)
            socket.close()
            await asyncio.wait_for(pump, 3)
            self.assertTrue(relay.closed)
            self.assertFalse(relay.pending)
            grant.live_tool.assert_not_called()
            grant.settle.assert_called_once_with({"seconds":7}, final=True)
            if remote:
                socket.send.assert_not_awaited()
            else:
                self.assertEqual(socket.sent, [dict(type="session.close")])
        finally:
            release.set()
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
            await relay.abort()

    async def test_close_during_context_releases_waiting_tool_and_settles_terminal(self):
        await self._close_during_context(remote=False)

    async def test_remote_hangup_during_context_settles_without_writing(self):
        await self._close_during_context(remote=True)

    async def test_remote_receipt_wins_over_overlapping_close_and_late_tool(self):
        await self._close_during_tool(during_context=True)

    async def test_remote_receipt_during_an_immediate_tool(self):
        await self._close_during_tool(during_context=False)

    async def test_peer_already_gone_cannot_start_a_tool(self):
        class Buffered(Socket):
            async def __aiter__(self):
                while not self.inbox.empty():
                    yield self.inbox.get_nowait()
                if end == "error":
                    raise ConnectionResetError("Peer disconnected")

        for end in ("receipt", "eof", "error"):
            with self.subTest(end=end):
                grant = NS(context="private", api_key="synthetic", current=lambda:True,
                           live_tool=Mock(return_value=dict(result="unexpected")), settle=Mock())
                socket = Buffered()
                socket.tool("present_steps", "early", {"deck": '{"camera":true}'})
                relay = agent_live_sdk._Relay(grant, socket, AsyncMock(), {"present_steps"}, "s1", worker=object())
                if end == "receipt":
                    socket.close()
                    await relay.outgoing()
                    grant.settle.assert_called_once_with({"seconds":7}, final=True)
                else:
                    error = ConnectionResetError if end == "error" else RuntimeError
                    with self.assertRaisesRegex(error, "Peer disconnected" if end == "error" else "Missing Live receipt"):
                        await relay.outgoing()
                    grant.settle.assert_not_called()
                self.assertTrue(relay.draining)
                grant.live_tool.assert_not_called()
                self.assertFalse(socket.sent)
                self.assertFalse(relay.pending)

    async def _close_during_tool(self, *, during_context):
        dispatched, release, finished = Event(), Event(), Event()
        terminal = asyncio.Event()

        async def deliver(event):
            if event["type"] == "session.closed":
                terminal.set()

        def delayed(*args):
            dispatched.set()
            self.assertTrue(release.wait(5))
            finished.set()
            return dict(result="late", agent_camera=True, agent_camera_id="display")

        grant = NS(context="private", api_key="test-api-key", current=lambda:True, observer_current=lambda:True,
                   live_tool=Mock(side_effect=delayed), settle=Mock())
        socket, commands, browser = Socket(), asyncio.Queue(), AsyncMock(side_effect=deliver)
        relay = agent_live_sdk._Relay(grant, socket, browser, {"present_steps"}, "s1", worker=object())
        pump = asyncio.create_task(relay.pump(commands.get))
        try:
            if during_context:
                async with relay._serial:
                    socket.tool("present_steps", "display", {"deck": '{"camera":true}'})
                    async with asyncio.timeout(2):
                        while "display" not in relay.pending:
                            await asyncio.sleep(.005)
            else:
                socket.tool("present_steps", "display", {"deck": '{"camera":true}'})
            self.assertTrue(await asyncio.to_thread(dispatched.wait, 2))
            socket.send = AsyncMock(side_effect=ConnectionError("Provider already closed"))
            socket.close()
            if during_context:
                await commands.put(dict(type="session.close"))
            # The receipt settles immediately, but the admitted thread still
            # owns the signer until its operation finishes.
            await asyncio.wait_for(terminal.wait(), 2)
            self.assertTrue(relay.closed)
            self.assertFalse(pump.done())
            self.assertFalse(finished.is_set())
            grant.settle.assert_called_once_with({"seconds":7}, final=True)
            release.set()
            await asyncio.wait_for(pump, 2)
            self.assertTrue(finished.is_set())
            self.assertFalse(relay._serial.locked())
            grant.live_tool.assert_called_once()
            socket.send.assert_not_awaited()
            self.assertEqual([args[0]["type"] for args, _ in browser.await_args_list], ["session.closed"])
            self.assertFalse(relay.pending)
        finally:
            release.set()
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
            await relay.abort()
