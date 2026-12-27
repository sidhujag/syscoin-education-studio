"""Exercise the installed voice SDK with a real loopback socket and a synthetic grant."""
import asyncio
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, SkipTest

from studio import agent_live, client_live
from studio.agent_live_sdk import _native_started, _PCM, _Relay

try:
    from openai.resources.live.live import AsyncLiveConnection
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve
    from websockets.exceptions import ConnectionClosedOK
except ImportError:
    raise SkipTest("Install the voice worker SDK to exercise loopback streaming.")


class BufferedTerminal(IsolatedAsyncioTestCase):
    async def test_pending_tool_cannot_hide_a_remote_end_behind_media(self):
        # The ordinary burst fits the relay. The larger one exceeds its
        # budget. Neither may stall receipt handling or replay queued work.
        for size in (960,48000):
            with self.subTest(bytes_per_chunk=size):
                await self.media_backlog(size)

    async def media_backlog(self,size):
        from base64 import b64encode
        started,release=Event(),Event()
        acknowledged=asyncio.Event()
        calls=[]; receipts=[]; notices=[]; sent=[]; readers=set()
        def tool(name,call,arguments):
            calls.append(call)
            started.set()
            if not release.wait(5):
                raise TimeoutError("Receipt blocked by the first action")
            return {"result":"ok"}
        def request(call):
            item=dict(type="function_call",name="studio_status",call_id=call,arguments="{}")
            return dict(type="response.event",event_id=call,event=dict(type="response.output_item.done",item=item))
        async def remote(ws):
            await ws.send(json.dumps(request("first")))
            if not await asyncio.to_thread(started.wait,3):
                return
            await ws.send(json.dumps(dict(type="session.usage.updated",event_id="u",usage={"seconds":3})))
            await ws.send(json.dumps(request("next")))
            audio=b64encode(bytes(size)).decode()
            for i in range(64):
                await ws.send(json.dumps(dict(type="session.output_audio.delta",event_id=f"a{i}",delta=audio)))
            await ws.send(json.dumps(dict(type="session.closed",event_id="end",session={"id":"s1"},
                                          reason="remote_hangup",usage={"seconds":7})))
            await acknowledged.wait()

        class Connection(AsyncLiveConnection):
            async def recv_bytes(self):
                readers.add(asyncio.current_task())
                return await super().recv_bytes()
            async def send(self,event):
                sent.append(event)
                await super().send(event)
        async def notify(event):
            notices.append(event["type"])
            if event["type"]=="session.closed":
                acknowledged.set()
        grant=SimpleNamespace(context="private",api_key="offline",current=lambda:True,live_tool=tool,
                              settle=lambda data,final:receipts.append((data,final)))
        async with serve(remote,"127.0.0.1",0) as server:
            port=server.sockets[0].getsockname()[1]
            async with connect(f"ws://127.0.0.1:{port}",proxy=None) as ws:
                relay=_Relay(grant,_PCM(Connection(ws,max_retries=0)),notify,{"studio_status"},"s1",worker=object())
                running=asyncio.create_task(relay.outgoing())
                try:
                    await asyncio.wait_for(acknowledged.wait(),3)
                    self.assertFalse(running.done())
                    self.assertEqual(receipts,[({"seconds":3},False),({"seconds":7},True)])
                finally:
                    release.set()
                    acknowledged.set()
                    await asyncio.wait_for(asyncio.gather(running,return_exceptions=True),3)
                if size==960:
                    running.result()
                    self.assertEqual(sent,[])
                else:
                    with self.assertRaises(BufferError):
                        running.result()
                    self.assertEqual(sent,[{"type":"session.close"}])
        self.assertEqual(len(readers),1)
        self.assertEqual(calls,["first"])
        self.assertEqual(notices,["session.usage.updated","session.closed"])

    async def exchange(self, terminal, error=None):
        # Keep the reader in the first local write until the remote has closed
        # and the local close write has failed. Only the original reader may
        # drain the buffered final. No timing assumptions about socket delivery.
        started, release, closed = Event(), Event(), asyncio.Event()
        writes, receipts, sent, observers = [], [], [], []

        def settle(usage, *, final):
            if not final:
                started.set()
                self.assertTrue(release.wait(5))
            receipts.append((usage, final))

        async def remote(ws):
            await ws.send(json.dumps(dict(type="session.usage.updated", event_id="u", usage={"seconds": 3})))
            if not await asyncio.to_thread(started.wait, 5):
                return
            if terminal:
                session, reason = terminal
                await ws.send(json.dumps(dict(type="session.closed", event_id="t", session={"id": session},
                                              reason=reason, usage={"seconds": 7})))
            await ws.close()
            closed.set()

        class Connection(AsyncLiveConnection):
            async def send(self, event):
                try:
                    await super().send(event)
                except ConnectionClosedOK:
                    writes.append(event)
                    raise
                finally:
                    release.set()

        async def receive():
            await closed.wait()
            return {"type": "session.close"}

        async def notify(event):
            sent.append(event)

        grant = SimpleNamespace(context="meet", api_key="synthetic-loopback-only", current=lambda: True,
                                settle=settle, observer_current=lambda **kw: True,
                                end_observer=lambda sid, closed: observers.append((sid, closed)))
        async with serve(remote, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f"ws://127.0.0.1:{port}", proxy=None) as ws:
                relay = _Relay(grant, Connection(ws, max_retries=0), notify, set(), "session1")
                try:
                    async with asyncio.timeout(8):
                        if error:
                            with self.assertRaises(error):
                                await relay.pump(receive)
                        else:
                            await relay.pump(receive)
                finally:
                    release.set()
                    await relay.finish_observer()

        self.assertEqual(writes, [{"type": "session.close"}])
        self.assertEqual(observers, [("session1", error is None)])
        expected = [({"seconds": 3}, False)]
        notifications = [{"type": "session.usage.updated", "usage": {"seconds": 3}}]
        if error is None:
            expected.append(({"seconds": 7}, True))
            notifications.append({"type": "session.closed", "reason": "remote_hangup", "usage": {"seconds": 7}})
        self.assertEqual(receipts, expected)
        self.assertEqual(sent, notifications)

    async def test_valid_receipt_behind_an_interim_write(self):
        await self.exchange(("session1", "remote_hangup"))

    async def test_other_session(self):
        await self.exchange(("other", "remote_hangup"), ValueError)

    async def test_invalid_reason(self):
        await self.exchange(("session1", "unexpected"), ValueError)

    async def test_missing_receipt(self):
        await self.exchange(None, RuntimeError)


class MeteredReceipts(IsolatedAsyncioTestCase):
    """Read the committed local row through a fresh connection after SDK teardown."""

    session = dict(id="123", model=client_live.MODEL, expires_at=2_000_000_000, status="active")
    terminal = dict(type="session.closed", event_id="end", reason="close_requested", session=session)

    async def exchange(self, private, *events, invalid=False, after_close=False):
        path = Path(self.enterContext(TemporaryDirectory())) / "calls.sqlite"

        @contextmanager
        def store(*, write=False):
            with closing(sqlite3.connect(path)) as db, db:
                db.row_factory = sqlite3.Row
                yield db

        # Seed only the already admitted call. Grant.settle still checks its binding.
        actor = SimpleNamespace(actor="fixture", store=store)
        record = dict(ticket="ticket", channel="Studio call" if private else "Meet")
        context = "private" if private else "meet"
        grant = agent_live.Grant("synthetic-loopback", "local", "", context, "ticket", actor, actor, None, record)
        with store(write=True) as db:
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,channel,binding,expires,state,session)
                          VALUES('ticket',?,?,?,'open',?)""",
                       (record["channel"], agent_live.digest(record), int(time.time()) + 300,
                        agent_live.digest(self.session["id"])))

        requests = []
        commands = asyncio.Queue()
        if after_close:
            commands.put_nowait({"type": "session.close"})

        async def remote(ws):
            await ws.send(json.dumps(dict(type="session.started", event_id="start", session=self.session)))
            if after_close:
                requests.append(json.loads(await ws.recv()))
            for event in events:
                await ws.send(event if isinstance(event, str) else json.dumps(event))

        observers, sent = [], []

        async def notify(event):
            sent.append(event)

        admission = SimpleNamespace(context=context, api_key=grant.api_key, current=lambda: True,
                                    settle=grant.settle, observer_current=lambda **kw: True,
                                    end_observer=lambda sid, closed: observers.append((sid, closed)))
        async with serve(remote, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f"ws://127.0.0.1:{port}", proxy=None) as ws:
                live = AsyncLiveConnection(ws, max_retries=2, initial_delay=.25, max_delay=1)
                sid = await _native_started(grant, await live.recv())
                relay = _Relay(admission, _PCM(live) if private else live, notify, set(), sid,
                               worker=object() if private else None)
                try:
                    async with asyncio.timeout(5):
                        if invalid:
                            with self.assertRaises(ValueError):
                                await relay.pump(commands.get)
                        else:
                            await relay.pump(commands.get)
                finally:
                    await relay.finish_observer()
        if after_close:
            self.assertEqual(requests, [{"type": "session.close"}])
        with store() as db:
            row = tuple(db.execute("SELECT state,seconds,final FROM agent_live_calls").fetchone())
        return row, observers, sent

    async def test_preserve_numeric_type_and_exact_identity_in_both_native_routes(self):
        for private in (False, True):
            for value in (0, 1.0, 86400):
                with self.subTest(private=private, seconds=value):
                    event = dict(self.terminal, usage={"seconds": value, "active_seconds": int(value)})
                    row, observers, sent = await self.exchange(private, event)
                    self.assertEqual(row, ("ended", value, 1))
                    self.assertEqual(observers, [("123", True)])
                    self.assertEqual(sent, [dict(type="session.closed", reason="close_requested",
                                                 usage={"seconds": value})])
            matched = dict(self.terminal, usage={"seconds": 12})
            missing = {key: value for key, value in matched.items() if key != "session"}
            fractional = json.dumps(matched).replace('"seconds": 12', '"seconds": 12.0000000000000001')
            bad = [missing, dict(matched, session=None), dict(matched, session={"id": 123}),
                   dict(matched, usage=None), dict(matched, usage={}), fractional]
            bad.extend(dict(matched, usage={"seconds": value}) for value in (True, False, "12", None))
            for event in bad:
                with self.subTest(private=private, event=event):
                    result = await self.exchange(private, event, invalid=True)
                    self.assertEqual(result, (("open", None, 0), [("123", False)], []))

    async def test_missing_meter_only_records_closure(self):
        interim = dict(type="session.usage.updated", event_id="u", usage={"seconds": 4})
        row, observers, sent = await self.exchange(False, interim, self.terminal)
        self.assertEqual(row, ("ended", 4, 0))
        self.assertEqual(observers, [("123", False)])
        self.assertEqual(sent[-1], dict(type="session.closed", reason="close_requested"))

    async def test_invalid_interim_does_not_hide_the_buffered_terminal(self):
        interim = dict(type="session.usage.updated", event_id="u", usage={"seconds": "9"})
        final = dict(self.terminal, session={"id": "123"}, usage={"seconds": 7})
        row, _, sent = await self.exchange(True, interim, final, invalid=True)
        self.assertEqual(row, ("ended", 7, 1))
        self.assertEqual(sent, [])

    async def test_rejected_updates_on_either_side_of_close_keep_the_same_terminal(self):
        bad = dict(type="session.usage.updated", event_id="fraction", usage={"seconds": 8.25})
        another = dict(bad, event_id="flag", usage={"seconds": True})
        good = dict(bad, event_id="meter", usage={"seconds": 9})
        final = dict(self.terminal, usage={"seconds": 15})
        for private in (False, True):
            for closing in (False, True):
                with self.subTest(private=private, closing=closing):
                    result = await self.exchange(private, bad, another, good, final,
                                                 invalid=True, after_close=closing)
                    self.assertEqual(result, (("ended", 15, 1), [("123", True)], []))

    async def test_rejected_update_does_not_authorize_a_foreign_final_or_skip_a_failed_write(self):
        bad = dict(type="session.usage.updated", event_id="text", usage={"seconds": "4"})
        good = dict(bad, event_id="meter", usage={"seconds": 10})
        final = dict(self.terminal, usage={"seconds": 14})
        foreign = dict(final, session=dict(self.session, id="other"))
        for private in (False, True):
            with self.subTest(private=private):
                result = await self.exchange(private, bad, good, foreign, final,
                                             invalid=True, after_close=True)
                self.assertEqual(result, (("open", 10, 0), [("123", False)], []))
                # Out-of-order provisional updates retain the high-water
                # mark. The store must still reject a lower final.
                older = dict(good, event_id="previous", usage={"seconds": 8})
                lower = dict(final, event_id="lower", usage={"seconds": 9})
                result = await self.exchange(private, bad, good, older, lower, final,
                                             invalid=True, after_close=True)
                self.assertEqual(result, (("open", 10, 0), [("123", False)], []))
