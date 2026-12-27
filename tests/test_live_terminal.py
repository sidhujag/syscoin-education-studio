"""Exercise the installed voice SDK with a real loopback socket and a synthetic grant."""
import asyncio
import json
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, SkipTest

from studio.agent_live_sdk import _Relay

try:
    from openai.resources.live.live import AsyncLiveConnection
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve
    from websockets.exceptions import ConnectionClosedOK
except ImportError:
    raise SkipTest("Install the voice worker SDK to exercise loopback streaming.")


class BufferedTerminal(IsolatedAsyncioTestCase):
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
