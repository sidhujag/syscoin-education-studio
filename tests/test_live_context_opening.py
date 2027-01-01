"""A renderer's opening read can overlap the first authority poll."""
import asyncio
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from studio import agent_live_sdk, agent_stream


class Opening(IsolatedAsyncioTestCase):
    async def test_completed_private_renderer_opening_is_reused_until_joined(self):
        grant = SimpleNamespace(context="private", media=True, current=lambda:True,
                                live_context=Mock(return_value="Opening"))
        relay = agent_live_sdk._Relay(grant, SimpleNamespace(), None, {"local_recall"}, "sid", worker=object())
        await relay.prime_context()
        opening, until = relay._opening_context, relay._opening_until
        self.assertTrue(opening.done())
        await relay.prime_context()
        self.assertIs(relay._opening_context, opening)
        self.assertEqual(relay._opening_until, until)
        grant.live_context.assert_called_once()
        await relay._discard_context()

    async def test_private_pump_keeps_slow_opening_and_appends_once(self):
        release = Event()
        source = "personal_mail:1:opaque"
        sent, owners = [], []

        def read(query, seen):
            if source in seen:
                return ""
            if not release.wait(5):
                raise TimeoutError("Pump did not start")
            seen[source] = "stamp"
            return "One private update."

        class Socket:
            async def send(self, frame):
                sent.append(frame)

            async def __aiter__(self):
                # The private worker admitted audio before the read finished.
                # Allow every opening waiter to finish before closing the call.
                owners.append(relay._opening_context)
                release.set()
                await asyncio.gather(opening, owners[0])
                yield SimpleNamespace(type="session.closed", session=SimpleNamespace(id="sid"),
                                      reason="remote_hangup", usage=SimpleNamespace(seconds=1))

        grant = SimpleNamespace(context="private", api_key="fixture-key", current=lambda:True,
                                observer_current=lambda:True, settle=Mock(), live_context=read,
                                context_access=lambda sources, pins=None:sources == {"personal_mail"})
        relay = agent_live_sdk._Relay(grant, Socket(), AsyncMock(), {"local_recall"}, "sid", worker=object())
        try:
            await relay.prime_context()
            opening = relay._opening_context
            self.assertFalse(opening.done())
            await asyncio.wait_for(relay.pump(asyncio.Queue().get), 4)
        finally:
            release.set()
        self.assertEqual([(frame["type"], frame["content"]) for frame in sent],
                         [("session.thinking.append", "One private update.")])
        self.assertEqual(owners, [opening])
        self.assertIsNone(relay._opening_context)
        self.assertIsNone(relay._context_read)
        grant.settle.assert_called_once_with({"seconds":1}, final=True)

    async def check_opening(self, first="opening", *, pending=False, hinted=False, expired=False, omitted=False):
        release = Event()
        reads = []

        def read(query, seen):
            reads.append(query)
            if len(reads) == 1:
                if pending:
                    release.wait(3)
                if isinstance(first, Exception):
                    raise first
                seen.omitted = omitted
                return first
            return "updated"

        grant = SimpleNamespace(media=True, current=lambda:True, live_context=read,
                                observer_current=Mock(return_value=True))
        relay = agent_live_sdk._Relay(grant, SimpleNamespace(), None, set(), "sid", worker=object())
        await relay.prime_context()
        self.assertEqual(relay._opening_context.done(), not pending)
        if omitted and not first and not pending:
            from studio.agent_context import HISTORY_HINT
            self.assertEqual(relay.renderer_context[0], "\n"+HISTORY_HINT)
        if expired:
            relay._opening_until = asyncio.get_running_loop().time() - 1
        hint, wake = asyncio.Event(), asyncio.Event()
        if hinted:
            hint.set()
        with patch.object(agent_stream, "context_changed", return_value=hint):
            watch = asyncio.create_task(relay._remote_authority(float("inf"), wake))
            try:
                await asyncio.wait_for(wake.wait(), 1)
                grant.observer_current.assert_called_once_with()
                self.assertFalse(hint.is_set())
            finally:
                release.set()
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)

        worker = asyncio.create_task(relay._context_updates(wake))
        try:
            async def consumed():
                async with asyncio.timeout(1):
                    while wake.is_set() or relay._context_read:
                        await asyncio.sleep(.001)
            await consumed()
            reused = first == "opening" and not (hinted or expired)
            self.assertEqual(len(reads), 1 if reused else 2)
            self.assertEqual(relay.renderer_context[0], "opening" if reused else "updated")
            wake.set()
            await consumed()
            self.assertEqual(len(reads), 2 if reused else 3)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_first_poll_joins_or_reuses_opening_once(self):
        await self.check_opening()
        await self.check_opening(pending=True)

    async def test_real_hint_or_expired_opening_refreshes(self):
        await self.check_opening(hinted=True)
        await self.check_opening(expired=True)

    async def test_empty_or_failed_opening_retries(self):
        await self.check_opening("")
        await self.check_opening(OSError())

    async def test_gap_notice_alone_cannot_skip_the_first_update(self):
        await self.check_opening("", omitted=True)
        await self.check_opening("", omitted=True, pending=True)
