"""Same actor-owned delivery direction in the actual native and Anam paths."""
import asyncio
import json
import os
from unittest import TestCase, IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_memory, client_dialogue, client_live
from studio.agent_store import digest, encode
from tests import test_agent_live, test_agent_live_sdk, test_live_connection, test_agent_anam_transport
from tests.anam_local import local_camera_peer


MOOD=dict(feeling="curious",minutes_ago=1,weight=.98)
STYLE=dict(speaking="Warm, expressive, gentle head nods",listening="Thoughtful, relaxed gaze",expressivity=.73)


def declared(agent, style=STYLE):
    # The signed declaration itself has its independent authority tests.
    # Reproduce the exact persisted actor-owned style, not a remote hint.
    style=client_dialogue.performance_style(style)
    with agent.store(write=True) as db:
        link=agent_arrival._link(db)
        db.execute("""CREATE TABLE IF NOT EXISTS agent_public_performance(
            workspace TEXT,reference TEXT,revision INTEGER,style TEXT,through_turn INTEGER,
            PRIMARY KEY(workspace,reference))""")
        db.execute("""INSERT INTO agent_public_performance VALUES(?,?,?,?,0)
                    ON CONFLICT(workspace,reference) DO UPDATE SET style=excluded.style""",
                   (link["workspace"],link["reference"],1,encode(style)))
        assert agent_memory.performance(db)==style


class Native(TestCase):
    def verify(self, config):
        self.assertNotIn("performance",config)
        self.assertNotIn("delivery",config)
        for instructions in (config["instructions"],config["delegation"]["responses"]["instructions"]):
            self.assertEqual(instructions.count(encode(STYLE)),1)
            self.assertEqual(instructions.count("Your own preferred speaking/listening performance"),1)
            self.assertIn("audio-only",instructions)
            self.assertIn("never claim visible gestures",instructions)
            self.assertNotIn("[happy]",instructions)

    def test_private_native_worker_uses_own_current_style_on_single_provider_start(self):
        call=test_live_connection.Connection()
        self.addCleanup(call.doCleanups)
        call.setUp()
        declared(call.f.agent)
        with patch.object(agent_memory,"recent_mood",return_value=MOOD):
            self.assertEqual(call.start()["sdp"],test_live_connection.audio_sdp(answer=True))
        config=call.sdk.create.call_args.kwargs["session"]
        self.verify(config)
        self.assertEqual(config["instructions"].count(encode(MOOD)),1)
        self.assertEqual(call.sdk.create.call_count,1)
        for secret in (*test_live_connection.pool.VALUES,STYLE["speaking"],STYLE["listening"]):
            self.assertNotIn(secret,str(call.wire))
            self.assertNotIn(secret,str(call.provider_events))

    def test_meet_native_worker_uses_same_style_and_delegation_model_without_second_call(self):
        helper=test_agent_live_sdk.Live()
        self.addCleanup(helper.doCleanups)
        helper.setUpClass()
        helper.setUp()
        worker=test_agent_live.Live()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        declared(worker.agent)
        packet=helper.packet(True)
        helper.grant=worker.reserve("Meet",content=digest(packet))
        async def emit(data):
            await helper.studio(data)
            if data["type"]=="session.started":
                helper.ws.put_nowait(helper.terminal)
        helper.exercise(packet,emit=emit,worker=worker)
        self.verify(helper.commands[0]["session"])
        self.assertEqual(len(helper.urls),1)
        self.assertEqual(len([c for c in helper.commands if c["type"]=="session.start"]),1)
        run,=worker.rows("agent_model_runs")
        self.assertEqual((run["dispatches"],run["state"]),(1,"completed"))
        self.assertNotIn(helper.grant.api_key,str(helper.commands)+str(helper.out))
        for value in (STYLE["speaking"],STYLE["listening"]):
            self.assertNotIn(value,str(helper.out))

    def test_credential_like_persisted_style_never_crosses_any_provider_boundary(self):
        call=test_live_connection.Connection()
        self.addCleanup(call.doCleanups)
        call.setUp()
        # Inject the exact synthetically stored account key, not a fake regex
        # match, to prove the dispatch boundary also screens active credentials.
        with call.f.agent.store(write=True) as db:
            link=agent_arrival._link(db)
            db.execute("""CREATE TABLE agent_public_performance(
                workspace TEXT,reference TEXT,revision INTEGER,style TEXT,through_turn INTEGER,
                PRIMARY KEY(workspace,reference))""")
            db.execute("INSERT INTO agent_public_performance VALUES(?,?,?,?,0)",
                (link["workspace"],link["reference"],1,encode(dict(STYLE,speaking=test_live_connection.pool.VALUES[0]))))
        self.assertEqual(call.start()["sdp"],test_live_connection.audio_sdp(answer=True))
        profile=call.sdk.create.call_args.kwargs["session"]
        self.assertNotIn(test_live_connection.pool.VALUES[0],str(profile)+str(call.wire))
        self.assertNotIn("Your own preferred speaking/listening performance",profile["instructions"])
        self.assertEqual(call.sdk.create.call_count,1)


@skipUnless(test_agent_anam_transport.AVAILABLE, "Requires installed call media")
class Avatar(IsolatedAsyncioTestCase):
    asyncSetUp=test_agent_anam_transport.SignedMedia.asyncSetUp
    open=test_agent_anam_transport.SignedMedia.open
    stop=test_agent_anam_transport.SignedMedia.stop
    ledger=test_agent_anam_transport.SignedMedia.ledger

    def verify(self):
        profile=self.peer.client.get_persona_config().to_dict()
        self.assertEqual(profile["directorNotes"],dict(customStylePrompt=STYLE["speaking"],
                customIdlingStylePrompt=STYLE["listening"],expressivity=STYLE["expressivity"]))
        self.assertEqual(self.live.config["instructions"].count(encode(STYLE)),1)
        self.assertNotIn(self.anam_key,str(self.external))
        self.assertNotIn(self.grant.api_key,str(self.external))

    async def test_meet_avatar_director_receives_same_local_style(self):
        declared(self.worker.agent)
        self.assertEqual((await self.open())["type"],"session.started")
        self.verify()
        await self.commands.put(dict(type="session.close"))
        await self.ledger()

    @skipUnless(os.getenv("STUDIO_TEST_RTC")=="1","Requires local WebRTC")
    async def test_private_avatar_director_receives_same_local_style(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack
        from tests.test_client_turn import DATA
        declared(self.worker.agent)
        # This style-only call uses a natural reply, not the display tool
        # scripted by SignedMedia's separate tool/receipt fixture. Qualify
        # the actual private observer instead of racing a tool refusal.
        self.responses[:]=[["Hello."]]
        self.current_private=True
        self.assertTrue(agent_arrival.voice(self.worker.agent,self.worker.f.send,
                                            enabled=True,worker=True)["worker"])
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.enterContext(patch.dict(os.environ,ANAM_TURN=json.dumps(DATA)))
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        messages=[]
        channel=browser.createDataChannel("oai-events")
        channel.on("message",lambda raw:messages.append(json.loads(raw)))
        browser.addTrack(AudioStreamTrack())
        browser.addTrack(VideoStreamTrack())
        async with asyncio.timeout(10):
            await browser.setLocalDescription(await browser.createOffer())
            result=await self.open(browser.localDescription.sdp)
            self.assertEqual(result["type"],"private")
            await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=result["sdp"]))
            self.verify()
            talk=await self.peer.sent.get()
            await talk.done.wait()
            self.assertEqual(talk.sent,["Hello."])
            self.assertEqual(len(self.requests),1)
            await self.peer.mic.get()
            self.assertFalse(self.pump.done())
            self.assertTrue(await asyncio.to_thread(self.grant.observer_current))
            channel.send(json.dumps(dict(type="session.close")))
            await self.pump
        await browser.close()
        for value in (STYLE["speaking"],STYLE["listening"],self.anam_key,self.grant.api_key):
            self.assertNotIn(value,str(messages))
        await self.ledger()
