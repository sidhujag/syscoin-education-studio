"""The worker must admit a signed tool reply before its own next event sweep."""
import asyncio
import json
from functools import partial
from threading import Event
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, agent_live_sdk, agent_messages, org_arrival_mail, org_arrivals, org_store
from tests import test_agent_live
from tests.borrowed_fixture import setup_fixture


def command(name="present_steps", arguments=None, call="one"):
    return NS(type="response.event", event=dict(type="response.output_item.done",
        item=dict(type="function_call", name=name, call_id=call,
                  arguments=json.dumps(arguments or {"deck":json.dumps({"camera":False})}))))


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.continued = asyncio.Event()

    async def __aiter__(self):
        while True:
            yield await self.events.get()

    async def send(self, event):
        self.sent.append(event)
        if event["type"] == "response.create":
            self.continued.set()
        if event["type"] == "session.close":
            self.end()

    def end(self, reason="close_requested"):
        self.events.put_nowait(NS(type="session.closed", session=NS(id="sid"),
                                  reason=reason, usage=NS(seconds=7)))


class Signed(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = f = setup_fixture(self, test_agent_live.Live())
        agent_arrival.voice(f.agent, f.f.send, enabled=True, worker=True)
        f.agent.memory(enabled=True, profile="Private call context")
        self.grant = f.reserve()
        self.grant.dispatch()
        self.grant.settle({"session_id":"sid"}, final=False)
        f.outside(self.grant.ticket, state="live", seconds=0, remote="sid")
        with f.f.db() as db:
            db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s", (self.grant.ticket,))
            db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",
                       (org_store.member(db,self.grant._record["member"])["sector"],self.grant.ticket))
        service = NS(config=NS(deployment="test-build"), vault=NS(metadata=lambda:dict(revision=1)))
        self.entered, self.release, self.signed = Event(), Event(), []
        self.hold = "tool"

        def exchange(packet):
            action = "tool" if "tool" in packet["data"] else packet["action"]
            self.signed.append((action,packet["serial"]))
            with org_store.database(f.f.path, write=not org_arrivals.read_only(packet)) as db:
                reply = org_arrivals.exchange(db, f.now, packet, deployment="test-build",
                    handler=partial(org_arrival_mail.handle, service=service))
            if action == self.hold:
                self.entered.set()  # Committed at Studio, still in flight on the worker.
                if not self.release.wait(5):
                    raise TimeoutError("Signed response not released")
            return reply

        exchange.studio_origin = f.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival, "https", return_value=exchange))
        self.browser = []
        self.terminal = asyncio.Event()
        async def deliver(event):
            self.browser.append(event)
            if event["type"] == "session.closed":
                self.terminal.set()
            return True
        self.socket = Socket()
        self.relay = agent_live_sdk._Relay(self.grant, self.socket, deliver, {"present_steps"}, "sid", worker=object())
        self.reader = asyncio.create_task(self.relay.outgoing())
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.release.set()
        self.socket.end()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.relay.abort()

    async def test_refresh_during_committed_tool(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        refresh = asyncio.create_task(self.relay.refresh_context())
        try:
            # A concurrent observer is read-only and can return right away.
            self.assertTrue(await asyncio.wait_for(asyncio.to_thread(self.grant.observer_current), 2))
            await asyncio.wait([refresh], timeout=.3)
        finally:
            self.release.set()
        await asyncio.wait_for(refresh, 3)
        await asyncio.wait_for(self.socket.continued.wait(), 3)
        self.socket.end()
        await asyncio.wait_for(self.reader, 3)
        self.assertEqual([e["type"] for e in self.socket.sent if e["type"]!="session.thinking.append"],
                         ["response.item.create","response.create"])
        self.assertEqual(self.browser[0], dict(type="studio.display", agent_camera=False, agent_camera_id="one"))
        self.assertEqual([k for k,_ in self.signed if k!="voice"], ["tool","events"])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_superseded_recall_observer_checks_current_approval_again(self):
        self.hold = "voice"
        self.relay.names.add("local_recall")
        self.socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
        self.assertTrue(await asyncio.to_thread(self.entered.wait,3))
        try:
            # Another signed event page can advance the serial of a
            # read-only approval check without changing the approval.
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
        finally:
            self.release.set()
        await asyncio.wait_for(self.socket.continued.wait(), 3)
        self.socket.end()
        await asyncio.wait_for(self.reader,3)
        self.assertEqual([k for k,_ in self.signed], ["voice","events","voice"])
        initial=self.signed[0][1]
        self.assertEqual([serial for _,serial in self.signed], [initial,initial+1,initial+1])
        self.assertEqual([e["type"] for e in self.socket.sent], ["response.item.create","response.create"])

    async def test_hangup_during_committed_tool_never_repeats_or_delivers_it(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            self.socket.end("remote_hangup")
            # The terminal must settle before the already committed reply returns.
            await asyncio.wait_for(self.terminal.wait(), 2)
            self.assertTrue(self.relay.closed)
            self.assertFalse(self.reader.done())
        finally:
            self.release.set()
        await asyncio.wait_for(self.reader, 3)
        self.assertEqual(self.browser,[dict(type="session.closed",reason="remote_hangup",usage=dict(seconds=7))])
        self.assertEqual(self.socket.sent,[])
        self.assertEqual([k for k,_ in self.signed], ["tool"])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_hangup_during_superseded_read(self):
        self.hold = "voice"
        self.relay.names.add("local_recall")
        self.socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
            self.socket.end("remote_hangup")
            await asyncio.wait_for(self.terminal.wait(), 2)
            self.assertTrue(self.relay.closed)
            self.assertFalse(self.reader.done())
            row, = self.fixture.rows()
            self.assertEqual((row["state"],row["seconds"],row["final"]), ("ended",7,1))
            self.assertEqual(self.browser,[dict(type="session.closed", reason="remote_hangup", usage=dict(seconds=7))])
        finally:
            self.release.set()
        await asyncio.wait_for(self.reader,3)
        self.assertEqual([a for a,_ in self.signed],["voice","events"])
        self.assertEqual(self.socket.sent,[])
        self.assertEqual(self.browser,[dict(type="session.closed", reason="remote_hangup", usage=dict(seconds=7))])

    async def test_hangup_cannot_hide_superseded_committed_tool(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
            self.socket.end("remote_hangup")
            await asyncio.wait_for(self.terminal.wait(), 2)
        finally:
            self.release.set()
        with self.assertRaises(agent_arrival.Superseded):
            await asyncio.wait_for(self.reader, 3)
        self.assertEqual([a for a,_ in self.signed], ["tool","events"])
        self.assertEqual(self.socket.sent, [])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_close_while_waiting_for_signed_read(self):
        self.hold = "events"
        status = await asyncio.to_thread(self.grant.self_status)
        refresh = asyncio.create_task(self.relay.refresh_context())
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
            # Private activity was sent before the signed read began.
            opening = list(self.socket.sent)
            self.assertTrue(all(e["type"] == "session.thinking.append" for e in opening))
            self.assertEqual("".join(e["content"] for e in opening), status)
            self.socket.events.put_nowait(command())
            async with asyncio.timeout(2):
                while "one" not in self.relay.pending:
                    await asyncio.sleep(.005)
            self.relay._request_close()
            await asyncio.wait_for(self.reader, 2)
            self.assertEqual(self.browser,[dict(type="session.closed",reason="close_requested",usage=dict(seconds=7))])
        finally:
            self.release.set()
            await asyncio.wait_for(refresh,3)
        self.assertNotIn("tool",[k for k,_ in self.signed])
        self.assertEqual(self.socket.sent, [*opening, dict(type="session.close")])


class ReadFailure(IsolatedAsyncioTestCase):
    async def test_only_abandoned_sequence_conflicts_can_be_discarded(self):
        for failure in (agent_arrival.StaleSequence, agent_arrival.SequenceRejected,
                        agent_arrival.ResponseRejected, OSError, ValueError, RuntimeError):
            with self.subTest(failure=failure):
                socket = Socket()
                release, entered = Event(), Event()
                def read(*args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Read not released")
                    raise failure("Late read")
                async def notice(event):
                    self.assertEqual(event["type"],"session.closed")
                    release.set()
                grant = NS(context="private", api_key="fixture", current=lambda:True,
                           settle=lambda *a, **kw:None, live_tool=read)
                relay = agent_live_sdk._Relay(grant, socket, notice, {"local_recall"}, "sid", worker=object())
                socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
                reader = asyncio.create_task(relay.outgoing())
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    socket.end("remote_hangup")
                    if failure in (agent_arrival.StaleSequence,agent_arrival.SequenceRejected):
                        await asyncio.wait_for(reader,3)
                    else:
                        with self.assertRaisesRegex(failure,"Late read"):
                            await asyncio.wait_for(reader,3)
                finally:
                    release.set()
                    reader.cancel()
                    await asyncio.gather(reader,return_exceptions=True)
                self.assertTrue(relay.closed)
                self.assertEqual(socket.sent,[])


class Native(IsolatedAsyncioTestCase):
    async def test_untagged_read_cannot_dispatch_after_cancellation(self):
        for reason in ("replacement", "response.failed", "response.incomplete"):
            with self.subTest(reason=reason):
                entered, release = Event(), Event()
                admitted = []

                def choose(choice, call, selection):
                    current = relay._admit_tool(lambda: True, call_id=call, current=lambda db: True)
                    if call == "old":
                        entered.set()
                        if not release.wait(5):
                            raise TimeoutError("Read not released")
                    if current and current():
                        admitted.append(call)

                grant = NS(context="private", api_key="fixture", current=lambda: True,
                           settle=lambda *a, **kw: None)
                relay = agent_live_sdk._Relay(grant, Socket(), None, {"studio_native"}, "sid",
                                              worker=object(), native=NS(choose=choose, close=lambda: None))
                args = {"choice":"catalog", "arguments":""}

                async def events():
                    yield command("studio_native", args, "old")
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    if reason != "replacement":
                        yield NS(type="response.event", event=dict(type=reason, response=dict(id="first")))
                        self.assertNotIn("old", relay.pending)
                    yield command("studio_native", args, "fresh")
                    self.assertNotIn("old", relay.pending)
                    release.set()

                try:
                    await relay._read(events(), None)
                    await asyncio.wait_for(relay._native_task, 3)
                finally:
                    release.set()
                self.assertEqual(admitted, ["fresh"])
                self.assertFalse(relay.pending)

    async def test_cancelled_native_read_finishes_before_next_signed_tool(self):
        await self.cancelled_read(hangup=False)

    async def test_hangup_during_cancelled_native_read_blocks_queued_tool(self):
        await self.cancelled_read(hangup=True)

    async def cancelled_read(self, *, hangup):
        reading, release, called = Event(), Event(), Event()
        stopped = asyncio.Event()
        order = []
        def choose(choice, call, selection):
            reading.set()
            if not release.wait(5):
                raise TimeoutError("Read not released")
            order.append("read finished")
            return dict(state="unavailable")
        def tool(*args):
            order.append("tool")
            called.set()
            return dict(result="ok")
        native = NS(choose=choose, close=stopped.set)
        grant = NS(context="private", api_key="fixture", current=lambda:True,
                   settle=lambda *a, **kw:None, live_tool=tool)
        socket = Socket()
        async def deliver(event):
            pass
        relay = agent_live_sdk._Relay(grant, socket, deliver, {"studio_native","present_steps"},
                                      "sid", worker=object(), native=native)
        reader = asyncio.create_task(relay.outgoing())
        try:
            socket.events.put_nowait(command("studio_native", {"choice":"catalog","arguments":""}))
            self.assertTrue(await asyncio.to_thread(reading.wait, 2))
            first = relay._native_task
            socket.events.put_nowait(command(call="two"))
            done, _ = await asyncio.wait({first}, timeout=2)
            self.assertIn(first, done)
            self.assertNotIn("one", relay.pending)
            self.assertFalse(stopped.is_set())
            self.assertFalse(await asyncio.to_thread(called.wait,.2))
            if hangup:
                socket.end("remote_hangup")
                await asyncio.wait_for(reader, 2)
                self.assertTrue(relay.closed)
            else:
                release.set()
                await asyncio.wait_for(socket.continued.wait(), 3)
        finally:
            release.set()
            if not reader.done():
                socket.end()
            await asyncio.wait_for(reader, 3)
        self.assertTrue(stopped.is_set())
        if hangup:
            # Join the admitted thread even though its reader has already ended.
            async with asyncio.timeout(2), relay._serial:
                pass
            self.assertEqual(order, ["read finished"])
            self.assertEqual(socket.sent, [])
            return
        self.assertEqual(order, ["read finished","tool"])
        self.assertEqual([e["item"]["call_id"] for e in socket.sent if "item" in e],["two"])
