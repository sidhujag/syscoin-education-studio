"""Independent signed shared-source context, slow transport and coalesced wake."""
import asyncio
from threading import Event
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from studio import agent_arrival, agent_call_memory, agent_live, agent_live_sdk
from tests import test_live_context_private as fixture


class SlowShared(TestCase):
    def setUp(self):
        fixture.Context.setUp(self)
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        self.grant.live_context=MethodType(agent_live.Grant.live_context,self.grant)

    def _run(self,stop):
        room=self.f.room()
        self.f.post(room,"A genuinely authorized group update.")
        checks=[]
        read_started=Event()
        release_read=Event()
        validate_started=Event()
        release_validate=Event()
        real_read=self.grant.live_context
        real_validate=self.grant.context_fresh

        def read(query,seen):
            checks.append("read")
            value=real_read(query,seen)
            read_started.set()
            if not release_read.wait(5):
                raise TimeoutError("test did not release read")
            return value

        def validate(pins):
            checks.append("check")
            validate_started.set()
            if not release_validate.wait(5):
                raise TimeoutError("test did not release validation")
            return real_validate(pins)

        calls=[]
        def transport(request):
            calls.append(request["action"])
            return self.f.team.exchange(request)

        self.grant.live_context=read
        self.grant.context_fresh=validate

        async def scenario():
            provider=SimpleNamespace(send=AsyncMock())
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            # Emulate an interrupted optional admission wait: the first
            # signed shared page already exists but cannot yet be consumed.
            initial=asyncio.create_task(relay.refresh_context())
            self.assertTrue(await asyncio.to_thread(read_started.wait,3))
            initial.cancel()
            await asyncio.gather(initial,return_exceptions=True)
            provider.send.assert_not_awaited()
            self.assertFalse(relay.context_seen)

            wake=asyncio.Event()
            refresh = relay.refresh_context
            finished = asyncio.Event()
            completions = []
            async def observe_refresh():
                await refresh()
                completions.append(True)
                if len(completions) == 2:
                    finished.set()
            relay.refresh_context = observe_refresh
            worker=asyncio.create_task(relay._context_updates(wake))
            try:
                wake.set()
                release_read.set()
                self.assertTrue(await asyncio.to_thread(validate_started.wait,3))
                # An entire optional context deadline and several hints can
                # elapse while checking the *same* authorized shared source.
                for _ in range(3):
                    wake.set()
                    await asyncio.sleep(.03)
                self.assertEqual(checks,["read","check"])
                self.assertFalse(relay.context_seen)
                provider.send.assert_not_awaited()
                if stop:
                    worker.cancel()
                    await asyncio.gather(worker,return_exceptions=True)
                    await relay.abort()
                    release_validate.set()
                    await asyncio.sleep(.1)
                    self.assertFalse(relay.context_seen)
                    self.assertFalse(any(call.args[0]["type"]=="session.thinking.append"
                                         for call in provider.send.await_args_list))
                    self.assertEqual(checks,["read","check"])
                else:
                    release_validate.set()
                    async with asyncio.timeout(3):
                        await finished.wait()
                    # Observe the actual second refresh completing, not
                    # merely the signed read starting. It may reread once,
                    # but must never append the body a second time.
                    self.assertTrue(relay.context_seen)
                    self.assertEqual(len(completions),2)
                    self.assertFalse(wake.is_set())
                    self.assertFalse(worker.done())
                    await asyncio.sleep(.15)
                    frames=[call.args[0] for call in provider.send.await_args_list]
                    self.assertEqual("".join(f["content"] for f in frames).count(
                                     "A genuinely authorized group update."),1)
                    self.assertEqual(checks,["read","check","read"])
                    self.assertLessEqual(calls.count("events"),5)
                    self.assertEqual(len({f["event_id"] for f in frames}),len(frames))
                    self.assertIsNone(relay._context_read)
            finally:
                release_read.set()
                release_validate.set()
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
                await relay.abort()

        with patch.object(agent_arrival,"https",return_value=transport):
            asyncio.run(scenario())

    def test_slow_shared_validation_is_single_and_still_current_source_delivered(self):
        self._run(False)

    def test_aborted_slow_shared_validation_never_appends_or_restarts(self):
        self._run(True)
