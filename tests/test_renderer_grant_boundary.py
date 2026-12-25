"""Every actual rendered model request has current actor-owned call consent."""
import asyncio
from contextlib import asynccontextmanager
from importlib.util import find_spec
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase,skipUnless
from unittest.mock import AsyncMock,Mock,patch

from studio import agent_anam,agent_anam_account,agent_arrival,agent_cloud
from studio import agent_inference,agent_live,agent_live_sdk,agent_store,client_live,org_arrivals
from tests import test_agent_live as fixture
from tests.anam_local import MEDIA,Session,profile,text_client,until

AVAILABLE=all(find_spec(name) for name in ("anam","av","aiortc","openai","webrtcvad","PIL"))


@skipUnless(AVAILABLE,"Install optional call media dependencies")
class RendererBoundary(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.prepare_store()
        f=self.f=fixture.Live()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.agent=f.agent
        agent_anam_account.configure(self.agent,"renderer","test-org",
            value="synthetic-local-renderer-key",media=MEDIA)
        self.session=Session()
        self.replies,self.requests=[],[]
        self.text=await self.enterAsyncContext(text_client(self.replies,self.requests))
        self.live=agent_anam.Conversation(self.text,self.session.client,MEDIA)
        self.addAsyncCleanup(self.live.close)

    def prepare_store(self):
        pass

    async def hear(self,text,key):
        await self.session.data("userSpeechStarted")
        await self.session.data("userSpeechEnded")
        await self.session.words(key,text)
        await until(lambda:self.live.reply.done())

    def retired(self,kind):
        if kind=="pause":
            self.agent.pause()
        elif kind=="renderer":
            self.assertTrue(agent_cloud.forget_secret(self.agent,"renderer","anam"))
        else:
            with self.agent.store(write=True) as db:
                agent_inference.revoke(db,self.agent.actor,fixture.ROUTE)

    async def exercise(self,channel,retire,*,cached=False):
        f=self.f
        private=channel=="Studio call"
        config=profile()
        packet=dict(type="private" if private else "session.start",session=config)
        if private:
            packet["sdp"]="synthetic local RTC setup"
        record=f.record(channel=channel,content=agent_store.digest(packet))
        grant=agent_live.reserve(f.f.fleet,f.cfg,record,packet=packet)
        inbox=asyncio.Queue()
        async def send(data):
            if data["type"]=="dispatch":
                with f.f.db() as db:
                    proof=agent_arrival._signed(org_arrivals._signer(db),client_live.DISPATCH,
                        dict(binding=agent_store.digest(grant._record),nonce=data["nonce"]))
                await inbox.put(dict(type="dispatch",authorization=proof))
        @asynccontextmanager
        async def connected(*args,**kwargs):
            # Installed SDK callbacks and synthetic Responses HTTP transport;
            # never open a real renderer account or paid model connection.
            self.live.speaker=kwargs.get("speaker")
            yield self.live
        async def dispatch():
            grant.dispatch()
        async def between_watchdog_ticks(relay,receive=None):
            # Run an utterance immediately before and another immediately
            # after a real durable revocation, between independent 1s checks.
            self.assertIsNone(relay.native)
            self.assertIsNone(relay.renderer_context)
            self.assertTrue(callable(self.live.private_input_context))
            self.replies.append(["Healthy original answer."])
            await self.hear("First legitimate private utterance.","before")
            self.assertEqual(len(self.requests),1)
            self.assertFalse(self.requests[0]["store"])
            self.retired(retire)
            self.assertFalse(grant.current())
            if cached:
                relay.renderer_context=("Synthetic previously checked context.",set(),{}, {})
            self.replies.append(["Must never start another response."])
            await self.hear("A new synthetic utterance after withdrawal.","after")
            await until(lambda:self.live.closing)
            self.assertEqual(len(self.requests),1)
            self.assertEqual(len(self.session.speech),1)
            self.assertNotIn("A new synthetic utterance after withdrawal.",str(self.requests))
        speaker=SimpleNamespace(send=AsyncMock(),view=AsyncMock(return_value=None),
            run=lambda _live,relay:between_watchdog_ticks(relay))
        @asynccontextmanager
        async def peer(*args,**kwargs):
            yield speaker,"synthetic answer"
        # Same real _avatar startup/wiring on both branches. The test
        # controls the interval between periodic watchdog checks; the common
        # synchronous per-response authority gate must prevent dispatch.
        from studio import agent_camera
        with (patch.object(agent_anam,"connect",connected),patch.object(agent_camera,"answer",peer),
              patch.object(agent_live_sdk._Relay,"pump",between_watchdog_ticks),
              patch.object(agent_live_sdk._Relay,"refresh_context",AsyncMock()),
              patch.object(agent_live_sdk._Relay,"finish_observer",AsyncMock()),
              patch.object(agent_live.Grant,"source_snapshot",side_effect=AssertionError("No remote source check for empty context.")),
              patch.object(agent_live.Grant,"observer_current",side_effect=AssertionError("No remote observer check for empty context."))):
            await agent_live_sdk._avatar(grant,config,packet,set(),inbox.get,send,dispatch,native=None)

    async def test_provider_utterance_before_ready_keeps_current_startup_consent(self):
        f=self.f
        config=profile()
        packet=dict(type="session.start",session=config)
        record=f.record(channel="Meet",content=agent_store.digest(packet))
        grant=agent_live.reserve(f.f.fleet,f.cfg,record,packet=packet)
        # Installed SDK returns a Session separately from the ready callback.
        self.session.client.connect_async=AsyncMock(return_value=self.session)
        inbox=asyncio.Queue()
        async def send(data):
            if data["type"]=="dispatch":
                with f.f.db() as db:
                    proof=agent_arrival._signed(org_arrivals._signer(db),client_live.DISPATCH,
                        dict(binding=agent_store.digest(grant._record),nonce=data["nonce"]))
                await inbox.put(dict(type="dispatch",authorization=proof))
        @asynccontextmanager
        async def connected(*args,**kwargs):
            yield self.live
        async def dispatch():
            grant.dispatch()
        with patch.object(agent_anam,"connect",connected):
            task=asyncio.create_task(agent_live_sdk._avatar(grant,config,packet,set(),inbox.get,send,dispatch,native=None))
            try:
                await until(lambda:self.live.session is not None)
                self.assertIsNone(self.live.session_id)
                self.assertFalse(self.live.ready.is_set())
                self.assertTrue(callable(self.live.private_input_context))
                self.agent.pause()
                self.assertFalse(grant.current())
                self.replies.append(["Do not make a startup response."])
                await self.hear("Synthetic startup provider USER event.","startup")
                await until(lambda:self.live.closing)
                with self.assertRaises(RuntimeError):
                    await task
                self.assertFalse(self.requests)
                self.assertFalse(self.session.speech)
                [call]=f.rows()
                self.assertEqual(call["state"],"unknown")  # renderer start may have occurred
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)

    async def preconnect(self,renderer):
        from studio import agent_camera,client_turn
        packet=dict(type="private",sdp="synthetic RTC setup",
                    turn={"expires":int(client_turn.time.time())+30})
        config=profile() if renderer else {"audio":{}}
        if renderer:
            packet["session"]=config
            record=self.f.record(content=agent_store.digest(packet))
            grant=agent_live.reserve(self.f.f.fleet,self.f.cfg,record,packet=packet)
        else:
            grant=self.f.reserve()
        self.assertTrue(grant.current())
        @asynccontextmanager
        async def peer(*args,**kwargs):
            self.agent.pause()
            self.assertFalse(grant.current())
            yield SimpleNamespace(),"synthetic answer"
        received, sent, dispatch = AsyncMock(),AsyncMock(),AsyncMock()
        options=dict(transport=object())
        adapter=agent_live_sdk._avatar if renderer else agent_live_sdk._worker_audio
        with (patch.object(agent_camera,"answer",peer),
              patch.object(agent_anam,"connect",Mock(side_effect=AssertionError("Do not use retired renderer credential."))) as avatar,
              patch.object(client_live,"meeting_sdk",Mock(side_effect=AssertionError("Do not open retired bearer socket."))) as native,
              self.assertRaises(ValueError)):
            await adapter(grant,config,packet,set(),received,sent,dispatch,**options)
        avatar.assert_not_called()
        native.assert_not_called()
        dispatch.assert_not_awaited()
        received.assert_not_awaited()
        self.assertFalse(self.f.rows("agent_model_runs"))
        # The existing unused-admission path, not a fabricated paid receipt.
        grant.unstarted()
        self.assertEqual([r["state"] for r in self.f.rows()],["refused"])

    async def test_native_audio_rechecks_local_consent_after_turn_before_provider_socket(self):
        await self.preconnect(False)

    async def test_rendered_audio_video_rechecks_local_consent_after_turn_before_adapter(self):
        await self.preconnect(True)

    async def test_private_empty_context_pause_prevents_new_response(self):
        await self.exercise("Studio call","pause")

    async def test_private_cached_context_retired_renderer_key_prevents_new_response(self):
        await self.exercise("Studio call","renderer",cached=True)

    async def test_meet_without_native_reader_pause_prevents_new_response(self):
        await self.exercise("Meet","pause")

    async def test_meet_without_native_reader_retired_model_grant_prevents_new_response(self):
        await self.exercise("Meet","model")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresRendererBoundary(RendererBoundary):
    def prepare_store(self):
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        class FixturePool:
            db=SimpleNamespace(close=lambda:None)
            connection=pool.connection
        self.enterContext(patch("tests.test_agent_hiring._Pool",return_value=FixturePool()))
