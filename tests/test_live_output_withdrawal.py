"""Worker output after a grant ends. No sockets, provider or account required."""
import asyncio
import json
from base64 import b64encode
from importlib.util import find_spec
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from studio import agent_camera, agent_live_sdk, client_live


PCM = b"\x01\x14" * 480


class Peer(agent_camera.Peer):
    def _connection(self):
        return NS(getReceivers=lambda:[])

    def qualified(self):
        return True


@skipUnless(find_spec("aiortc") and find_spec("av"), "Install the optional media dependencies")
class Output(IsolatedAsyncioTestCase):
    async def _playing_peer(self, *, hold=False):
        from aiortc import RTCRtpSender
        from pyee import EventEmitter
        from aiortc.rtp import RtpPacket, is_rtcp
        from aiortc.rtcrtpparameters import RTCRtpCodecParameters, RTCRtpSendParameters

        class Sink:
            state = "connected"
            _max_rtp_length = 1200

            def __init__(self):
                self.packets = []
                self.control = []
                self.entered = asyncio.Event()
                self.cancelled = False

            def _register_rtp_sender(self, sender, parameters):
                self.sender = sender

            def _unregister_rtp_sender(self, sender):
                self.sender = None

            async def _send_rtp(self, data):
                if is_rtcp(data):
                    self.control.append(data)
                    return
                self.packets.append(RtpPacket.parse(data))
                self.entered.set()
                if hold and len(self.packets) == 1:
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        self.cancelled = True
                        raise

        sink = Sink()
        peer = Peer(camera=False)
        pc = EventEmitter()
        peer.pc = NS(on=pc.on, emit=pc.emit, setRemoteDescription=AsyncMock(),
                     addTrack=lambda track:RTCRtpSender(track, sink), createAnswer=AsyncMock(),
                     setLocalDescription=AsyncMock())
        with patch.object(peer, "_remote", side_effect=lambda offer:offer), \
                patch.object(peer, "_guard"), patch.object(peer, "_answer"):
            await peer.prepare("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\n")
        peer.connected.set()
        sender, = peer._senders
        codec = RTCRtpCodecParameters(mimeType="audio/opus", clockRate=48000, channels=2, payloadType=111)
        await sender.send(RTCRtpSendParameters(codecs=[codec]))
        self.assertIs(sink.sender, sender)

        async def close():
            peer.stop_output()
            await asyncio.wait_for(peer._stopping, 2)
        self.addAsyncCleanup(close)
        return peer, sender, sink

    async def test_withdrawal_after_encoding_stops_packet_and_retry_only_for_that_peer(self):
        async with asyncio.timeout(3):
            other, _, live = await self._playing_peer()
            peer, sender, sink = await self._playing_peer()
            encoded = sender._next_encoded_frame
            withdrawn = asyncio.Event()

            async def withdraw(*args):
                frame = await encoded(*args)
                if frame and sink.packets:
                    # A failed check off the loop blocks before shutdown is scheduled.
                    await asyncio.to_thread(peer.block_output)
                    withdrawn.set()
                return frame

            with patch.object(sender, "_next_encoded_frame", withdraw):
                await peer.output_pcm(PCM * 6)
                await withdrawn.wait()
                self.assertEqual(len(sink.packets), 1)
                await sender._retransmit(sink.packets[0].sequence_number)
                await other.output_pcm(PCM * 3)
                await live.entered.wait()
            peer.stop_output()
            await peer._stopping
            self.assertEqual(len(sink.packets), 1)
            self.assertTrue(sink.packets[0].payload)
            self.assertTrue(sink.control)
            self.assertTrue(peer.sound.frames.empty())
            self.assertTrue(live.packets[0].payload)

    async def test_close_arrival_fences_ready_packets_before_consuming_prior_controls(self):
        from pyee import EventEmitter
        async with asyncio.timeout(3):
            peer, sender, sink = await self._playing_peer()
            channel = EventEmitter()
            channel.label = "oai-events"
            peer.pc.emit("datachannel", channel)
            await peer.output_pcm(PCM * 6)
            await sink.entered.wait()
            count = len(sink.packets)
            peer.display_pending.add("example")
            channel.emit("message", json.dumps(dict(type="studio.display.ack", id="example")))
            self.assertFalse(peer.sound.blocked.is_set())
            channel.emit("message", r' { "type" : "session\u002eclose" } ')
            await sender._retransmit(sink.packets[0].sequence_number)
            self.assertEqual(len(sink.packets), count)
            self.assertTrue(peer.sound.blocked.is_set())
            self.assertFalse(peer.stopped.is_set())
            self.assertIn("example", peer.display_pending)
            self.assertEqual(await peer.receive(), dict(type="session.close"))
            self.assertIn("example", peer.display_acked)

    async def test_invalid_close_cannot_withdraw_output_ahead_of_the_reader(self):
        from pyee import EventEmitter
        peer, _, _ = await self._playing_peer()
        channel = EventEmitter()
        channel.label = "oai-events"
        peer.pc.emit("datachannel", channel)
        for raw in ('[{"type":"session.close"}]', '{"type":"session.close","extra":1}', 'not json'):
            with self.subTest(raw=raw):
                channel.emit("message", raw)
                self.assertFalse(peer.sound.blocked.is_set())
                with self.assertRaises(ValueError):
                    await peer.receive()

    async def test_stop_cancels_a_transport_write_already_in_progress(self):
        async with asyncio.timeout(3):
            peer, sender, sink = await self._playing_peer(hold=True)
            await peer.output_pcm(PCM * 6)
            await sink.entered.wait()
            self.assertFalse(peer.sound.frames.empty())
            peer.stop_output()
            await sender._retransmit(sink.packets[0].sequence_number)
            await peer._stopping
            self.assertTrue(sink.cancelled)
            self.assertEqual(len(sink.packets), 1)
            self.assertIsNone(sink.sender)
            self.assertTrue(peer.sound.frames.empty())

    async def test_stopping_a_full_track_discards_the_waiter_without_advancing_the_clock(self):
        peer = Peer(camera=False)
        peer.connected.set()
        queue = peer.sound.frames
        pending = asyncio.create_task(peer.output_pcm(PCM * (queue.maxsize + 1)))
        async with asyncio.timeout(2):
            while not pending.done() and (not queue.full() or peer.audio_cursor < 480 * queue.maxsize):
                await asyncio.sleep(0)
            self.assertFalse(pending.done())
            peer.stop_output()
            await pending
        self.assertTrue(queue.empty())
        self.assertEqual(peer.audio_cursor, 480 * queue.maxsize)

    async def test_terminal_accepted_as_the_peer_closes_still_finishes_the_observer(self):
        stopped=asyncio.Event()
        sent,receipts,ended=[],[],[]
        class Caller(Peer):
            def stop_output(self):
                super().stop_output()
                stopped.set()
        peer=Caller(camera=False)
        peer.connected.set()
        class Channel:
            readyState="open"
            def send(self,text):
                sent.append(json.loads(text)["type"])
                if sent[-1]=="session.closed":
                    self.readyState="closed"
                    peer.stopped.set()
        peer.channel=Channel()
        class Socket:
            async def __aiter__(self):
                yield NS(type="session.closed", session=NS(id="one"), reason="remote_hangup",
                         usage=NS(seconds=7))
        async def deliver(event):
            accepted=await peer.send(event)
            # Keep the notifier busy until the media shutdown path has run.
            if event["type"]=="session.closed":
                await stopped.wait()
            return accepted
        live=agent_live_sdk._PCM(Socket())
        grant=NS(context="private",api_key="unused",current=lambda:True,observer_current=lambda **kw:True,
                 settle=lambda data,final:receipts.append((data,final)),
                 end_observer=lambda sid,closed:ended.append(closed))
        relay=agent_live_sdk._Relay(grant,live,deliver,set(),"one",worker=peer)
        try:
            await asyncio.wait_for(peer.run(live,relay),3)
        finally:
            await relay.finish_observer()
        self.assertEqual(sent,["session.started","session.closed"])
        self.assertEqual(receipts,[({"seconds":7},True)])
        self.assertEqual(ended,[True])

    async def test_local_hangup_stops_media_before_the_provider_answers(self):
        for camera in (False,True):
            with self.subTest(camera=camera):
                peer=Peer(camera=camera)
                peer.connected.set()
                if camera:
                    peer.audio(PCM,0)
                    peer.video(object())
                else:
                    await peer.output_pcm(PCM)
                self.assertTrue(all(track.frames.qsize() for track in peer._outputs))
                writes,receipts,notices,ended=[],[],[],[]
                closing,release=asyncio.Event(),asyncio.Event()
                class Socket:
                    async def __aiter__(self):
                        await release.wait()
                        yield NS(type="session.closed",session=NS(id="one"),
                                 reason="close_requested",usage=NS(seconds=7))
                    async def send(self,event):
                        writes.append(event)
                        closing.set()
                async def notify(event):
                    notices.append(event["type"])
                grant=NS(context="private",api_key="unused",current=lambda:True,
                         observer_current=lambda **kw:True,
                         settle=lambda data,final:receipts.append((data,final)),
                         end_observer=lambda sid,closed:ended.append(closed))
                relay=agent_live_sdk._Relay(grant,Socket(),notify,set(),"one",worker=peer)
                peer.inbox.put_nowait(json.dumps({"type":"session.close"}))
                task=asyncio.create_task(relay.pump(peer.receive))
                try:
                    await asyncio.wait_for(closing.wait(),2)
                    self.assertEqual(receipts,[])
                    for track in peer._outputs:
                        self.assertEqual(track.readyState,"ended")
                        self.assertTrue(track.frames.empty())
                finally:
                    release.set()
                    await asyncio.wait_for(task,3)
                    await relay.finish_observer()
                self.assertEqual(writes,[{"type":"session.close"}])
                self.assertEqual(receipts,[({"seconds":7},True)])
                self.assertEqual(notices,["session.closed"])
                self.assertEqual(ended,[True])

    async def test_withdrawal_during_backpressure_keeps_the_exact_receipt(self):
        import threading
        peer = Peer(camera=False)
        peer.connected.set()
        writes, receipts, ended = [], [], []
        withdraw = threading.Event()
        close = asyncio.Event()

        def observer(*, ended=False):
            if ended:
                return True
            withdraw.wait(3)
            return False

        class Socket:
            async def __aiter__(self):
                yield NS(type="session.usage.updated", usage=NS(seconds=3))
                yield NS(type="session.output_audio.delta", delta=b64encode(PCM*16).decode())
                await close.wait()
                yield NS(type="session.closed", session=NS(id="one"), reason="close_requested",
                         usage=NS(seconds=8))

            async def send(self, event):
                writes.append(event)
                close.set()

        grant = NS(context="private", api_key="unused", current=lambda:True, observer_current=observer,
                   settle=lambda data, final:receipts.append((data, final)),
                   end_observer=lambda sid, closed:ended.append(closed))
        async def send(event):
            pass
        relay = agent_live_sdk._Relay(grant, Socket(), send, set(), "one", worker=peer)
        async with asyncio.timeout(3):
            call = asyncio.create_task(relay.pump(asyncio.Queue().get))
            try:
                while not peer.sound.frames.full():
                    await asyncio.sleep(.001)
                withdraw.set()
                await call
            finally:
                withdraw.set()
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)
                await relay.finish_observer()
        self.assertEqual(writes, [{"type":"session.close"}])
        self.assertEqual(receipts, [({"seconds":3}, False), ({"seconds":8}, True)])
        self.assertEqual(ended, [False])
        self.assertTrue(peer.sound.frames.empty())
        self.assertEqual(peer.sound.readyState, "ended")

    async def test_paced_frame_is_rechecked_and_a_second_call_keeps_playing(self):
        from aiortc.mediastreams import MediaStreamError
        peer, other = Peer(camera=False), Peer(camera=False)
        for p in (peer, other):
            for pos in (0, 2400, 2880):
                p.sound.push(p._audio_frame(PCM, pos))
            self.assertEqual((await p.sound.recv()).pts, 0)
        pending = asyncio.create_task(peer.sound.recv())
        await asyncio.sleep(0)
        self.assertFalse(pending.done())
        self.assertEqual(peer.sound.frames.qsize(), 1)
        peer.stop_output()
        peer.stop_output()
        with self.assertRaises(MediaStreamError):
            await asyncio.wait_for(pending, 1)
        self.assertTrue(peer.sound.frames.empty())
        self.assertEqual((await other.sound.recv()).pts, 2400)

    async def test_expiry_stops_awaited_audio_and_queued_video(self):
        from aiortc.mediastreams import MediaStreamError
        peer = Peer(camera=True)
        waiting = asyncio.create_task(peer.sound.recv())
        await asyncio.sleep(0)
        peer.video(object())
        relay = agent_live_sdk._Relay(NS(context="private", current=lambda:True), None,
                                     peer.send, set(), "expired", worker=peer)
        with patch.object(client_live, "LENGTH", 0):
            await relay._watch(relay.authorized)
        peer.audio(PCM, 20)
        peer.video(object())
        with self.assertRaises(MediaStreamError):
            await asyncio.wait_for(waiting, 1)
        with self.assertRaises(MediaStreamError):
            await asyncio.wait_for(peer.picture.recv(), 1)
        self.assertTrue(peer.sound.frames.empty())
        self.assertTrue(peer.picture.frames.empty())

    async def test_denial_after_a_committed_tool_cannot_restore_queued_audio(self):
        peer = Peer(camera=False)
        peer.sound.push(peer._audio_frame(PCM, 0))
        actions, writes, receipts, ended = [], [], [], []
        closed = asyncio.Event()

        def tool(name, call, args):
            actions.append(call)
            grant.current = lambda:False
            return {"result":"done"}

        class Socket:
            async def __aiter__(self):
                item = dict(type="function_call", name="studio_status", call_id="once", arguments="{}")
                yield NS(type="response.event", event=dict(type="response.output_item.done", item=item))
                await closed.wait()
                yield NS(type="session.closed", session=NS(id="one"), reason="close_requested",
                         usage=NS(seconds=8))

            async def send(self, event):
                writes.append(event)
                closed.set()

        grant = NS(context="private", api_key="unused", current=lambda:True, live_tool=tool,
                   observer_current=lambda **kw:True,
                   settle=lambda data, final:receipts.append((data, final)),
                   end_observer=lambda sid, closed:ended.append(closed))
        async def send(event):
            pass
        relay = agent_live_sdk._Relay(grant, Socket(), send, {"studio_status"}, "one", worker=peer)
        relay.authorized = asyncio.Event().wait  # The next periodic check has not run.
        try:
            await asyncio.wait_for(relay.pump(asyncio.Queue().get), 2)
        finally:
            await relay.finish_observer()
        self.assertEqual(actions, ["once"])
        self.assertEqual(writes, [{"type":"session.close"}])
        self.assertEqual(receipts, [({"seconds":8}, True)])
        self.assertEqual(ended, [False])
        self.assertTrue(peer.sound.frames.empty())
