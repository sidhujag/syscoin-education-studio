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
        proof_pins=[]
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
            proof_pins.append(dict(pins))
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
                    closing=asyncio.create_task(relay.abort())
                    try:
                        await asyncio.wait([closing],timeout=.1)
                        self.assertFalse(closing.done())
                    finally:
                        release_validate.set()
                        await asyncio.wait_for(closing,3)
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
                    # One scratch read, one exact proof per emitted fragment,
                    # then the single coalesced wake; no repeated source read.
                    self.assertEqual(checks,["read"]+["check"]*len(frames)+["read"])
                    self.assertEqual(proof_pins,[proof_pins[0]]*len(frames))
                    self.assertLessEqual(calls.count("events")-len(frames)+1,5)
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

    def _opening_tail(self,stop):
        room=self.f.room()
        source="A distinctly authorized source at the tail of this current message."
        self.f.post(room,source)
        entered,release=Event(),Event()
        access=self.grant.context_access
        checks=[]
        emitted=0
        source_pins={}
        def pause():
            entered.set()
            if not release.wait(5):
                raise TimeoutError("fixture did not release second fragment")
        def held(sources,pins=None):
            allowed=access(sources,pins=pins)
            if pins:
                checks.append(allowed)
                if stop!="local" and emitted==1 and not entered.is_set():
                    pause()
            return allowed
        self.grant.context_access=held
        fresh=self.grant.context_fresh
        def held_proof(pins):
            allowed=fresh(pins)
            if stop=="local" and emitted==1 and not entered.is_set():
                source_pins.update(pins)
                pause()
            return allowed
        self.grant.context_fresh=held_proof

        async def scenario():
            async def sent(packet):
                nonlocal emitted
                if packet["type"]=="session.thinking.append":
                    emitted+=1
            provider=SimpleNamespace(send=AsyncMock(side_effect=sent))
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            prime=asyncio.create_task(relay.prime_context())
            wake=asyncio.Event()
            finished=asyncio.Event()
            release_wake=asyncio.Event()
            refresh=relay.refresh_context
            worker=None
            def frames():
                return [c.args[0] for c in provider.send.await_args_list
                        if c.args[0]["type"]=="session.thinking.append"]
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,3))
                await asyncio.wait_for(prime,2)
                self.assertEqual(len(frames()),1)
                self.assertNotIn(source,frames()[0]["content"])
                self.assertTrue(relay.context_seen)
                opening=relay._opening_context
                self.assertFalse(opening.done())
                async def observed_refresh():
                    await release_wake.wait()
                    await refresh()
                    finished.set()
                relay.refresh_context=observed_refresh
                worker=asyncio.create_task(relay._context_updates(wake))
                wake.set()
                await asyncio.sleep(.05)
                self.assertEqual(len(frames()),1)
                self.assertTrue(all(checks))
                self.assertGreaterEqual(len(checks),2)
                if stop=="terminal":
                    await relay.terminal(SimpleNamespace(reason="remote_hangup",
                        session=SimpleNamespace(id="fixture"),usage=None))
                elif stop=="revoked":
                    self.grant.current=lambda db=None:False
                elif stop=="withdrawn":
                    self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
                    self.assertTrue(self.grant.current())
                elif stop=="local":
                    self.assertTrue(source_pins)
                    self.agent.consume_observations(list(source_pins),retain=False)
                    self.assertTrue(self.grant.current())
                release.set()
                if stop=="terminal":
                    await asyncio.gather(worker,return_exceptions=True)
                    self.assertEqual(len(frames()),1)
                else:
                    async with asyncio.timeout(3):
                        await asyncio.shield(opening)
                    if stop:
                        self.assertEqual(len(frames()),1,"no unattempted opening fragment after withdrawal")
                    release_wake.set()
                    async with asyncio.timeout(3):
                        await finished.wait()
                    text="".join(f["content"] for f in frames())
                    self.assertEqual(text.count(source),0 if stop in ("revoked","withdrawn","local") else 1)
                    self.assertEqual(len({f["event_id"] for f in frames()}),len(frames()))
                    self.assertFalse(wake.is_set())
                self.assertIsNone(relay._opening_context)
            finally:
                release.set()
                release_wake.set()
                prime.cancel()
                await asyncio.gather(prime,return_exceptions=True)
                if worker:
                    worker.cancel()
                    await asyncio.gather(worker,return_exceptions=True)
                await relay.abort()

        # The source fixture's grant is synthetic; its Studio event/authority
        # exchange is real. Terminal settlement remains local to the fixture.
        self.grant.settle=lambda *args,**kw:None
        with patch.object(agent_arrival,"https",return_value=self.f.team.exchange):
            asyncio.run(scenario())

    def test_opening_tail_completes_after_voice_admission(self):
        self._opening_tail(None)

    def test_terminal_cancels_opening_tail_without_replay(self):
        self._opening_tail("terminal")

    def test_revoked_grant_cannot_send_opening_tail(self):
        self._opening_tail("revoked")

    def test_withdrawn_group_cannot_send_unattempted_opening_tail(self):
        self._opening_tail("withdrawn")

    def test_local_discard_during_signed_proof_cannot_send_tail(self):
        self._opening_tail("local")

    def _renderer_opening(self,stop):
        room=self.f.room()
        source="A genuinely current shared renderer source."
        self.f.post(room,source)
        self.grant.media=True
        self.grant.settle=lambda *args,**kwargs:None
        entered,release=Event(),Event()
        read=self.grant.live_context
        reads=[]
        def held(*args):
            value=read(*args)
            self.assertIn(source,value)
            reads.append(value)
            entered.set()
            if not release.wait(5):
                raise TimeoutError("fixture did not release rendered context")
            return value
        self.grant.live_context=held

        async def scenario():
            provider=SimpleNamespace(send=AsyncMock())
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            initial=asyncio.create_task(relay.prime_context())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,3))
                await asyncio.wait_for(initial,2)
                opening=relay._opening_context
                self.assertFalse(opening.done())
                self.assertIsNone(relay.renderer_context)
                self.assertEqual((await asyncio.to_thread(relay.current_renderer_context,"",set()))[2](),("",set()))
                if stop:
                    await relay.terminal(SimpleNamespace(reason="remote_hangup",
                        session=SimpleNamespace(id="fixture"),usage=None))
                release.set()
                if stop:
                    self.assertTrue(opening.cancelled())
                    self.assertIsNone(relay.renderer_context)
                else:
                    # Cache becomes available with no second inference or
                    # watchdog wake, then every actual request rechecks it.
                    async with asyncio.timeout(3):
                        await asyncio.shield(opening)
                    context,_=(await asyncio.to_thread(relay.current_renderer_context,"",set()))[2]()
                    self.assertEqual(context.count(source),1)
                    self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
                    self.assertTrue(self.grant.current())
                    self.assertEqual((await asyncio.to_thread(relay.current_renderer_context,"",set()))[2](),("",set()))
                self.assertEqual(len(reads),1)
                self.assertFalse(relay.context_seen)
                provider.send.assert_not_awaited()
            finally:
                release.set()
                initial.cancel()
                await asyncio.gather(initial,return_exceptions=True)
                await relay.abort()

        with patch.object(agent_arrival,"https",return_value=self.f.team.exchange):
            asyncio.run(scenario())

    def test_renderer_opening_cache_continues_without_another_wake(self):
        self._renderer_opening(False)

    def test_renderer_terminal_cancels_unpublished_opening_cache(self):
        self._renderer_opening(True)
