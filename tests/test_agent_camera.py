"""Two loopback-only WebRTC peers. No browser, microphone, external ICE or provider."""
import asyncio
import json
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from studio import agent_anam, agent_camera, agent_live_sdk, client_live
from tests.anam_local import local_camera_peer, MEDIA, Session, profile, text_client, tool, until
from tests.test_agent_anam import AVAILABLE


@unittest.skipUnless(AVAILABLE and os.environ.get("STUDIO_TEST_RTC")=="1",
                     "Run with the avatar extra and STUDIO_TEST_RTC=1 for local WebRTC")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, VideoStreamTrack
        self.enterContext(patch.dict(os.environ, {"ANAM_TURN":""}))
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.browser = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(self.browser.close)
        self.events = self.browser.createDataChannel("oai-events")
        self.incoming = asyncio.Queue()
        self.tracks = {}
        self.events.on("message",lambda value:self.incoming.put_nowait(json.loads(value)))
        self.browser.on("track",lambda track:self.tracks.update({track.kind:track}))
        self.browser.addTrack(AudioStreamTrack())
        self.browser.addTrack(VideoStreamTrack())
        self.s = Session()
        self.requests, self.answers = [], [[tool()],["Here I am."]]
        self.text = await self.enterAsyncContext(text_client(self.answers,self.requests))

    async def stop(self, runner):
        runner.cancel()
        await asyncio.gather(runner,return_exceptions=True)

    async def open(self):
        from aiortc import RTCSessionDescription
        await self.browser.setLocalDescription(await self.browser.createOffer())
        offer = self.browser.localDescription.sdp
        self.assertTrue(client_live._offer(offer,True,camera=True))
        self.assertFalse(client_live._offer(offer,False,camera=True))
        peer, sdp = await self.enterAsyncContext(agent_camera.answer(offer))
        self.assertIn("a=sendrecv",sdp)
        self.assertIn("127.0.0.1",sdp)
        self.live = agent_anam.Conversation(self.text,self.s.client,MEDIA,speaker=peer)
        self.addAsyncCleanup(self.live.close)
        await self.live.send(dict(type="session.start",session=profile()))
        sid = (await self.live.recv()).session.id
        grant = NS(api_key="private-token",current=lambda:True,context="private",media=MEDIA,settle=Mock())
        self.relay = agent_live_sdk._Relay(grant,self.live,peer.send,{"present_steps"},sid)
        self.run_task = asyncio.create_task(peer.run(self.live,self.relay))
        self.addAsyncCleanup(self.stop,self.run_task)
        await self.browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=sdp))
        async with asyncio.timeout(6):
            self.assertEqual((await self.incoming.get())["session"]["id"],sid)
            self.assertEqual((await self.incoming.get())["event"]["type"],"response.completed")
            self.assertEqual((await self.incoming.get())["event"]["item"]["name"],"present_steps")
        return peer

    async def test_both_directions_and_stop_share_keep_identity_and_audio(self):
        peer = await self.open()
        self.assertFalse(self.live.camera)
        self.assertIsNone(await peer.view())
        async with asyncio.timeout(6):
            data, spec = await self.s.mic.get()
            self.assertEqual((spec["sample_rate"], len(data)),(24000,960))
            self.events.send(json.dumps(dict(type="session.input_video",active=True)))
            await until(lambda:peer.frame is not None)
            self.events.send(json.dumps(dict(type="response.item.create",item=dict(type="function_call_output",
                    call_id="t0",output='{"visual":"camera","visual_order":1}'))))
            self.events.send(json.dumps(dict(type="response.create")))
            await until(lambda:self.live.camera and len(self.s.speech)==1)
            latest = self.requests[-1]["input"][-1]["content"][-1]
            self.assertTrue(latest["image_url"].startswith("data:image/jpeg;base64,"))
            for i in range(9):
                self.s.tone(2)
                self.s.frame(i)
                await asyncio.sleep(.04)
            picture = await self.tracks["video"].recv()
            self.assertEqual((picture.width,picture.height),(320,180))
            sound = await self.tracks["audio"].recv()
            self.assertTrue(any(bytes(sound.planes[0])))
            self.events.send(json.dumps(dict(type="session.input_video",active=False)))
            await until(lambda:not peer.sharing)
            self.assertIsNone(await peer.view())
            self.answers.append(["Can still hear you."])
            await self.s.words("after","Are we still connected?")
            await until(lambda:len(self.requests)==3)
            self.assertNotIn("image_url",json.dumps(self.requests[-1]))
            self.assertEqual(self.s.client.connect_async.await_count,1)
            self.events.send(json.dumps(dict(type="session.close")))
            while (packet:=await self.incoming.get())["type"]!="session.closed":
                pass
            self.assertEqual(packet["reason"],"close_requested")
            await self.browser.close()
            await self.run_task

    async def test_peer_disappearance_releases_media(self):
        peer = await self.open()
        await self.browser.close()
        await asyncio.wait_for(self.run_task,4)
        self.assertTrue(self.live.closing)
        self.assertTrue(peer.stopped.is_set())

@unittest.skipUnless(AVAILABLE and os.environ.get("STUDIO_TEST_RTC")=="1",
                     "Run with the avatar extra and STUDIO_TEST_RTC=1 for local WebRTC")
class AudioTransport(unittest.IsolatedAsyncioTestCase):
    async def test_audio_only_carries_pcm_both_directions_and_no_cognition(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription
        from struct import pack
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        class Mic(AudioStreamTrack):
            async def recv(self):
                frame=await super().recv()
                frame.planes[0].update(pack("<h",1400)*frame.samples)
                return frame
        browser.addTrack(Mic())
        channel=browser.createDataChannel("oai-events")
        incoming=asyncio.Queue()
        received=asyncio.Queue()
        mic=asyncio.Queue()
        channel.on("message",lambda value:incoming.put_nowait(json.loads(value)))
        browser.on("track",lambda track:received.put_nowait(track))
        await browser.setLocalDescription(await browser.createOffer())
        offer=browser.localDescription.sdp
        peer,sdp=await self.enterAsyncContext(agent_camera.answer(offer,camera=False))
        self.assertNotIn("m=video",sdp)
        self.assertIsNone(peer.picture)
        class Live:
            async def input(self,data):
                mic.put_nowait(data)
            def answer(self):
                pass
        class Relay:
            session="one-local-session"
            async def pump(self,receive):
                for event in (dict(type="session.output_transcript.delta",delta="Private transcript"),
                              dict(type="response.event",event={"tool":"private args"}),
                              dict(type="session.output_audio.delta",delta="private pcm")):
                    self_result=await peer.send(event)
                    assert self_result is False
                await peer.output_pcm(pack("<h",1200)*4800,start_ms=86400000)
                assert await receive()==dict(type="session.close")
                await peer.send(dict(type="session.closed",reason="close_requested",usage=dict(seconds=1),
                                     secret="private metadata"))
            async def abort(self):
                pass
        run=asyncio.create_task(peer.run(Live(),Relay()))
        self.addAsyncCleanup(self._cancel,run)
        await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=sdp))
        async with asyncio.timeout(10):
            self.assertEqual(await incoming.get(),dict(type="session.started"))
            chunk=await mic.get()
            self.assertEqual(len(chunk),960)
            self.assertTrue(any(chunk))
            track=await received.get()
            self.assertEqual(track.kind,"audio")
            frames=[]
            for _ in range(5):
                frames.append(await track.recv())
            self.assertTrue(any(any(bytes(f.planes[0])) for f in frames))
            self.assertEqual(len({f.pts for f in frames}),5)
            channel.send(json.dumps(dict(type="session.close")))
            self.assertEqual(await incoming.get(),dict(type="session.closed",reason="close_requested",usage=dict(seconds=1)))
            self.assertTrue(incoming.empty())
            await browser.close()
            await run

    async def test_audio_only_screen_is_receive_only_and_browser_cannot_send_tools(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, VideoStreamTrack
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        browser.addTrack(AudioStreamTrack())
        browser.addTransceiver(VideoStreamTrack(),direction="sendonly")
        browser.createDataChannel("oai-events")
        await browser.setLocalDescription(await browser.createOffer())
        offer=browser.localDescription.sdp
        peer,sdp=await self.enterAsyncContext(agent_camera.answer(offer,camera=False))
        self.assertTrue(peer.video_expected)
        self.assertIsNone(peer.picture)
        video=sdp[sdp.index("m=video"):sdp.index("m=application")]
        self.assertIn("a=recvonly",video)
        self.assertNotIn("a=sendrecv",video)
        await peer.inbox.put(json.dumps(dict(type="session.input_video",active=True)))
        await peer.inbox.put(json.dumps(dict(type="response.item.create",item={"private":"malicious"})))
        with self.assertRaises(ValueError):
            await peer.receive()
        self.assertTrue(peer.sharing)
        await peer.inbox.put(json.dumps(dict(type="session.input_video",active=False)))
        await peer.inbox.put(json.dumps(dict(type="session.close")))
        self.assertEqual(await peer.receive(),dict(type="session.close"))
        self.assertFalse(peer.sharing)
        self.assertIsNone(await peer.view())

    async def _cancel(self,task):
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
