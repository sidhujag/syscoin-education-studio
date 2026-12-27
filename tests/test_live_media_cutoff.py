"""A validated peer hang-up cuts off input before ordered control delivery."""
import asyncio
from threading import Event
import time
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, Mock, patch
from importlib.util import find_spec

from studio import agent_anam
from tests import test_live_output_withdrawal as fixture


@skipUnless(find_spec("aiortc") and find_spec("av"), "Install the optional media dependencies")
class MediaCutoff(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from pyee import EventEmitter
        self.peer, _, _ = await fixture.Output._playing_peer(self)
        self.channel = EventEmitter()
        self.channel.label = "oai-events"
        self.channel.readyState = "open"
        self.channel.send = Mock()
        self.peer.pc.emit("datachannel", self.channel)

    def hang_up(self):
        self.channel.emit("message", '{"type":"session.close"}')
        self.assertFalse(self.peer.stopped.is_set())  # Ordered controls still need to drain.

    async def test_hangup_during_start_skips_greeting_but_delivers_control(self):
        self.peer.pc.getReceivers = lambda:[]
        self.channel.send.side_effect = lambda _:self.hang_up()
        live = NS(answer=Mock())
        received = []

        async def pump(receive):
            received.append(await receive())
            self.peer.stopped.set()

        relay = NS(session="call", pump=pump, abort=AsyncMock())
        await asyncio.wait_for(self.peer.run(live, relay), 3)
        live.answer.assert_not_called()
        self.assertEqual(received, [{"type":"session.close"}])

    async def test_microphone_frame_already_awaited_when_close_arrives(self):
        peer = self.peer
        frames, inputs = asyncio.Queue(), []
        waiting, delivered, read_close = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def recv():
            if inputs:
                waiting.set()
            frame = await frames.get()
            if inputs:
                delivered.set()
            return frame

        async def record(data):
            inputs.append(data)

        async def pump(receive):
            await read_close.wait()
            self.assertEqual(await receive(), {"type":"session.close"})
            peer.stopped.set()

        peer.pc.getReceivers = lambda:[NS(track=NS(kind="audio", recv=recv))]
        live = NS(answer=Mock(), input=record)
        relay = NS(session="call", pump=pump, abort=AsyncMock(), draining=False)
        frames.put_nowait(peer._audio_frame(fixture.PCM, 0))
        call = asyncio.create_task(peer.run(live, relay))
        try:
            await asyncio.wait_for(waiting.wait(), 2)
            self.assertEqual(inputs, [fixture.PCM])
            self.hang_up()
            frames.put_nowait(peer._audio_frame(b"\x02\x15" * 480, 480))
            await asyncio.wait_for(delivered.wait(), 2)
            self.assertEqual(inputs, [fixture.PCM])
        finally:
            read_close.set()
            await asyncio.wait_for(call, 2)

    def share(self):
        self.peer.video_expected = True
        self.peer.sharing = object()
        self.peer.frame, self.peer.last = object(), time.monotonic()

    async def test_cached_frame_and_queued_screen_on_cannot_outlive_close(self):
        self.share()
        with patch.object(agent_anam, "jpeg", return_value="visible"):
            self.assertEqual(await self.peer.view(), "visible")
            self.channel.emit("message", '{"type":"session.input_video","active":true}')
            self.hang_up()
            cached = await self.peer.view()
            self.assertEqual(await self.peer.receive(), {"type":"session.close"})
            self.assertEqual((cached, bool(self.peer.sharing)), (None, False))

    async def test_close_during_screen_encoding_discards_the_result(self):
        self.share()
        started, release = Event(), Event()

        def encode(frame):
            started.set()
            self.assertTrue(release.wait(4))
            return "late"

        with patch.object(agent_anam, "jpeg", encode):
            reading = asyncio.create_task(self.peer.view())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.hang_up()
            finally:
                release.set()
            self.assertIsNone(await asyncio.wait_for(reading, 2))
