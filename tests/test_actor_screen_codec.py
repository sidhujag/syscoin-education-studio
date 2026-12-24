"""Actual local actor RTP H264 decode; no TURN claim, provider or browser controls."""
import asyncio,json,unittest
from unittest.mock import patch
from studio import agent_camera
from tests.anam_local import local_camera_peer,until
from tests.test_agent_anam import AVAILABLE

@unittest.skipUnless(AVAILABLE,"Use worker avatar/media dependencies.")
class ScreenCodec(unittest.IsolatedAsyncioTestCase):
    async def test_actor_audio_peer_decodes_h264_screen_without_return_video(self):
        from aiortc import AudioStreamTrack,RTCPeerConnection,RTCConfiguration,RTCSessionDescription,RTCRtpSender,VideoStreamTrack
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        caller=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(caller.close)
        caller.addTrack(AudioStreamTrack())
        tx=caller.addTransceiver(VideoStreamTrack(),direction="sendonly")
        h264=[c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType.lower()=="video/h264"]
        self.assertTrue(h264)
        tx.setCodecPreferences(h264)
        events=caller.createDataChannel("oai-events")
        state=asyncio.Queue()
        events.on("message",lambda e:state.put_nowait(json.loads(e)))
        await caller.setLocalDescription(await caller.createOffer())
        peer,sdp=await self.enterAsyncContext(agent_camera.answer(caller.localDescription.sdp,camera=False))
        self.assertIsNone(peer.picture)
        self.assertIn("H264/90000",sdp)
        self.assertIn("a=recvonly",sdp[sdp.index("m=video"):sdp.index("m=application")])
        class Live:
            async def input(self,data): pass
            def answer(self): pass
        class Relay:
            session="h264-local"
            async def pump(self,receive):
                assert await receive()=={"type":"session.close"}
            async def abort(self): pass
        runner=asyncio.create_task(peer.run(Live(),Relay()))
        async def clean():
            runner.cancel();await asyncio.gather(runner,return_exceptions=True)
        self.addAsyncCleanup(clean)
        await caller.setRemoteDescription(RTCSessionDescription(type="answer",sdp=sdp))
        async with asyncio.timeout(8):
            self.assertEqual(await state.get(),{"type":"session.started"})
            events.send(json.dumps({"type":"session.input_video","active":True}))
            await until(lambda:peer.frame is not None)
            self.assertGreater(peer.frame.width,0)
            self.assertGreater(peer.frame.height,0)
            self.assertTrue(await peer.view())
            events.send(json.dumps({"type":"session.input_video","active":False}))
            await until(lambda:not peer.sharing)
            self.assertIsNone(await peer.view())
            events.send(json.dumps({"type":"session.close"}))
            await caller.close()
            await runner
