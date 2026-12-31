"""Only a definitely unused owned local voice claim may be retired."""
import asyncio
from contextlib import asynccontextmanager
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from studio import agent_arrival as wire, agent_live_sdk as sdk, cloud_voice
from studio import client_live, org_arrivals, org_store
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live as fixture


class LocalDispatch(TestCase):
    def setUp(self):
        f=self.f=setup_fixture(self,fixture.Live())
        with f.f.db() as db:
            config=cloud_voice.setup(db,org_store.member(db,"coordinator"),f.now,
                                     "synthetic",shared=True,screen=False)
        self.body=dict(type="session.start",session=config)
        self.grant=f.reserve("Meet",content=digest(self.body))

    async def run_call(self,provider):
        inbox=asyncio.Queue()
        await inbox.put(self.body)
        async def send(data):
            if data["type"]=="dispatch":
                with self.f.f.db() as db:
                    proof=wire._signed(org_arrivals._signer(db),client_live.DISPATCH,
                                       dict(binding=digest(self.grant._record),nonce=data["nonce"]))
                await inbox.put(dict(type="dispatch",authorization=proof))
        @asynccontextmanager
        async def connected(*_):
            yield provider
        with patch.object(sdk.client_live,"meeting_sdk",connected):
            await sdk.run(self.grant,inbox.get,send)

    def voice_preference(self, preference):
        original=digest(self.body)
        default=self.body["session"]["audio"]["output"]["voice"]
        choice=("marin" if default!="marin" else "ash") if preference=="selected" else ""
        # Choice set after signed reservation, before the final admission lock.
        self.f.agent.preferences(voice=choice)
        commands=[]
        class Provider:
            async def send(self,packet):
                commands.append(packet)
            async def recv(self):
                return SimpleNamespace(type="session.started",
                    session=SimpleNamespace(id="synthetic-voice",model=client_live.MODEL))
            async def __aiter__(self):
                yield SimpleNamespace(type="session.closed",reason="remote_hangup",
                    session=SimpleNamespace(id="synthetic-voice"),usage=SimpleNamespace(seconds=3))
        asyncio.run(self.run_call(Provider()))
        [start]=[c for c in commands if c["type"]=="session.start"]
        self.assertEqual(start["session"]["audio"]["output"]["voice"],choice or default)
        self.assertEqual(start["session"]["audio"]["format"],self.body["session"]["audio"]["format"])
        self.assertEqual(start["session"]["delegation"]["responses"]["model"],self.grant.model)
        self.assertEqual(digest(self.body),original)
        self.assertEqual(self.grant._record["content"],original)
        [receipt],[run]=self.f.rows(),self.f.rows("agent_model_runs")
        self.assertEqual((receipt["state"],receipt["seconds"],receipt["final"]),("ended",3,1))
        self.assertEqual((run["state"],run["dispatches"],run["route"]),("completed",1,fixture.ROUTE))

    def test_meet_uses_current_actor_voice_without_changing_original_envelope(self):
        self.voice_preference("selected")

    def test_meet_empty_actor_voice_preserves_signed_default(self):
        self.voice_preference("default")

    def test_unsupported_actor_voice_refuses_before_provider_start_and_model_reservation(self):
        self.f.agent.preferences(voice="other-provider-voice")
        provider=AsyncMock()
        asyncio.run(self.run_call(provider))
        provider.send.assert_not_awaited()
        self.assertEqual([r["state"] for r in self.f.rows()],["refused"])
        self.assertEqual(self.f.rows("agent_model_runs"),[])

    def test_actor_voice_choice_does_not_resume_withdrawn_grant(self):
        self.f.agent.preferences(voice="marin")
        self.f.agent.pause()
        provider=AsyncMock()
        asyncio.run(self.run_call(provider))
        provider.send.assert_not_awaited()
        self.assertEqual(self.f.rows("agent_model_runs"),[])

    def cancel_claim(self,*,prior=False):
        entered,release=Event(),Event()
        dispatch=sdk._dispatch
        if prior:
            # Another invocation already owns the durable unknown claim.
            self.grant.dispatch()
        def delayed(*args):
            if not prior:
                dispatch(*args)
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            if prior:
                dispatch(*args)
        provider=AsyncMock()
        async def scenario():
            with patch.object(sdk,"_dispatch",side_effect=delayed):
                task=asyncio.create_task(self.run_call(provider))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait,3))
                    task.cancel()
                    await asyncio.sleep(0)
                    task.cancel()
                    release.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                finally:
                    release.set()
            provider.send.assert_not_awaited()
        asyncio.run(scenario())

    def test_double_cancel_of_exact_local_claim_before_any_provider_send(self):
        self.cancel_claim()
        self.assertEqual([r["state"] for r in self.f.rows()],["refused"])
        self.assertEqual([(r["state"],r["cost"],r["dispatches"]) for r in self.f.rows("agent_model_runs")],
                         [("failed",0,1)])
        self.grant=self.f.reserve("Meet",content=digest(self.body))
        grant=self.grant
        commands=[]
        class Provider:
            async def send(self,packet):
                commands.append(packet)
            async def recv(self):
                return SimpleNamespace(type="session.started",
                    session=SimpleNamespace(id="synthetic-next",model=client_live.MODEL))
            async def __aiter__(self):
                # Read the worker's own status while this retry is still open.
                self.status=await asyncio.to_thread(grant.self_status)
                yield SimpleNamespace(type="session.closed",reason="remote_hangup",
                    session=SimpleNamespace(id="synthetic-next"),usage=SimpleNamespace(seconds=3))
        provider=Provider()
        asyncio.run(self.run_call(provider))
        types=[c["type"] for c in commands]
        frames=[c for c in commands if c["type"]=="session.thinking.append"]
        expected=["session.start"]+["session.thinking.append"]*len(frames)
        self.assertIn(types,(expected,expected+["session.close"]))
        self.assertTrue(provider.status)
        self.assertTrue(all(c["delegation_id"] is None and c["content"] for c in frames))
        self.assertEqual("".join(c["content"] for c in frames),provider.status)
        self.assertEqual([(r["state"],r["dispatches"]) for r in self.f.rows("agent_model_runs")],
                         [("failed",1),("completed",1)])
        self.assertEqual([(r["state"],r["seconds"],r["final"]) for r in self.f.rows()],
                         [("refused",None,0),("ended",3,1)])

    def test_cancel_without_owning_the_claim_leaves_original_unknown(self):
        self.cancel_claim(prior=True)
        self.assertEqual([r["state"] for r in self.f.rows()],["unknown"])
        self.assertEqual([(r["state"],r["cost"]) for r in self.f.rows("agent_model_runs")],
                         [("unknown",None)])
        with self.assertRaises(ValueError):
            self.f.reserve("Meet")

    def test_cancel_on_an_attempted_provider_send_never_prices_or_reopens(self):
        commands=[]
        async def scenario():
            entered=asyncio.Event()
            async def send(packet):
                commands.append(packet["type"])
                entered.set()
                await asyncio.Future()
            provider=AsyncMock(send=send)
            task=asyncio.create_task(self.run_call(provider))
            await asyncio.wait_for(entered.wait(),3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        asyncio.run(scenario())
        self.assertEqual(commands,["session.start"])
        self.assertEqual([r["state"] for r in self.f.rows()],["unknown"])
        self.assertEqual([(r["state"],r["cost"]) for r in self.f.rows("agent_model_runs")],
                         [("unknown",None)])
        with self.assertRaises(ValueError):
            self.f.reserve("Meet")
