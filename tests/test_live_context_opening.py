"""A renderer's opening read can overlap the first authority poll."""
import asyncio
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from studio import agent_live_sdk, agent_stream


class Opening(IsolatedAsyncioTestCase):
    async def check_opening(self, first="opening", *, pending=False, hinted=False, expired=False):
        release = Event()
        reads = []

        def read(query, seen):
            reads.append(query)
            if len(reads) == 1:
                if pending:
                    release.wait(3)
                if isinstance(first, Exception):
                    raise first
                return first
            return "updated"

        grant = SimpleNamespace(media=True, current=lambda:True, live_context=read,
                                observer_current=Mock(return_value=True))
        relay = agent_live_sdk._Relay(grant, SimpleNamespace(), None, set(), "sid", worker=object())
        await relay.prime_context()
        self.assertEqual(relay._opening_context.done(), not pending)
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
