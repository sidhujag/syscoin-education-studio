"""PCM drives playback even if the optional face stalls or drops out."""
import asyncio
from types import SimpleNamespace as NS
from importlib.util import find_spec
import time
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import Mock

from studio.agent_render import Playback

WORD = b'\x04\x20' * 480
NEXT = b'\x04\x15' * 480
QUIET = bytes(960)
NOISE = b'\x01\x00' * 480    # Opus silence need not be digital zero.


class Renderer:
    def __init__(self):
        self.echo = asyncio.Queue()
        self.frames = asyncio.Queue()
        self.operations = []

    async def write(self, data):
        self.operations.append(data)

    async def end(self):
        self.operations.append("end")

    async def cue(self,tag):
        self.operations.append(("cue",tag))
        return True

    async def interrupt(self):
        self.operations.append("cut")

    async def audio(self):
        while (block := await self.echo.get()) is not None:
            yield block, 1000.0  # The renderer has its own clock.

    async def video(self):
        while (frame := await self.frames.get()) is not None:
            yield frame


@skipUnless(find_spec("webrtcvad"),"Install the media dependencies")
class Output(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.face = Renderer()
        self.received = []
        self.speaker = Mock()
        self.active = True
        self.play = Playback(self.face,self.speaker,None,time.monotonic(),lambda:self.active)
        self.play.camera = True
        self.speaker.audio.side_effect = lambda packet, when:self.received.append((packet,when))
        task = asyncio.create_task(self.play.run())
        self.addAsyncCleanup(self.stop, task)

    async def stop(self,task):
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        if not task.cancelled():
            task.result()

    async def wait(self,verify):
        async with asyncio.timeout(1):
            while not verify():
                await asyncio.sleep(.002)

    async def test_interrupt_then_noise_never_blocks_new_speech(self):
        self.play.near.active = Mock(side_effect=[True, True, False])
        await self.play.speak(WORD*4)
        await self.face.echo.put(WORD)
        await self.wait(lambda:self.received)
        await self.play.listen(WORD)
        await self.play.listen(WORD)
        await self.play.speak(WORD)
        await self.face.frames.put("listening")
        await self.wait(lambda:self.speaker.video.called)
        self.assertTrue(self.play.cut)
        await self.play.speak(QUIET)
        await self.play.listen(QUIET)
        await self.play.speak(NEXT)
        for _ in range(6):
            await self.face.echo.put(NOISE)
        await asyncio.sleep(.03)
        self.assertEqual([p for p,_ in self.received],[WORD])
        await self.face.echo.put(WORD)
        await self.wait(lambda:len(self.received)==2)
        self.assertEqual([p for p,_ in self.received],[WORD,NEXT])
        self.assertEqual(self.face.operations,[WORD*4,"cut",NEXT])
        self.speaker.discard_playback.assert_called_once()
        self.speaker.video.assert_called_once_with("listening")

    async def test_voice_survives_renderer_disconnect_without_replay(self):
        await self.play.speak(WORD + NEXT)
        await self.face.echo.put(NEXT)
        await self.wait(lambda:self.received)
        await self.face.frames.put(None)
        await asyncio.wait_for(self.play.failed.wait(),1)
        await self.play.speak(QUIET)
        await self.play.speak(WORD)
        await self.wait(lambda:len(self.received)==3)
        self.assertEqual([p for p,_ in self.received],[WORD,NEXT,WORD])
        self.assertEqual(self.face.operations,[WORD+NEXT])
        self.assertFalse(self.play.camera)
        times=[when for _,when in self.received]
        self.assertTrue(0<=times[0]<500)
        self.assertTrue(all(b-a>=20 for a,b in zip(times,times[1:])))

    async def test_silent_renderer_falls_back_once(self):
        self.play.MAX_WAIT=.04
        await self.play.speak(WORD)
        await self.face.echo.put(NOISE)
        await self.wait(lambda:self.received)
        self.assertTrue(self.play.failed.is_set())
        await self.face.echo.put(WORD)
        await self.play.speak(NEXT)
        await self.wait(lambda:len(self.received)==2)
        self.assertEqual([p for p,_ in self.received],[WORD,NEXT])

    async def test_stop_blocks_waiting_audio_and_video(self):
        await self.play.speak(WORD)
        self.active=False
        await self.face.echo.put(WORD)
        await self.face.frames.put("late")
        await asyncio.sleep(.03)
        self.speaker.video.assert_not_called()
        self.assertEqual(self.received,[])


    def begin(self):
        self.play.direction.observe(NS(type="session.delegation.created",
            delegation=NS(target="responses",id="current")))

    def delta(self,part,origin="current"):
        self.play.direction.observe(NS(type="response.event",delegation_id=origin,
            event=dict(type="response.output_text.delta",delta=part,item_id="msg-a",content_index=0)))

    async def test_silent_direction_is_single_use_and_tied_to_current_model(self):
        self.begin()
        self.delta("[sad]",origin="other")
        self.delta("[cur")
        self.delta("ious] What would change?")
        await self.play.speak(WORD)
        await self.play.speak(NEXT)
        self.assertEqual(self.face.operations,[("cue","curious"),WORD,NEXT])

    async def test_missing_late_and_interrupted_directions_do_not_shift_to_following_speech(self):
        self.begin()
        await self.play.speak(WORD)
        self.delta("[surprised]")
        self.play.direction.observe(NS(type="session.output_transcript.delta",delta="[sad]"))
        self.assertIsNone(self.play.direction.tag)
        self.begin()
        self.delta("A quoted [curious] tag")
        self.assertIsNone(self.play.direction.tag)
        self.begin()
        self.delta("[warm]")
        self.play.near.active=Mock(side_effect=[True,False])
        await self.play.listen(WORD)
        await self.play.listen(QUIET)
        await asyncio.sleep(0)
        await self.play.speak(QUIET)
        await self.play.speak(NEXT)
        await self.wait(lambda:"cut" in self.face.operations)
        self.assertEqual(self.face.operations,[WORD,"cut",NEXT])

    async def test_expired_and_failed_decisions_are_discarded(self):
        self.begin()
        self.delta("[warm]")
        self.play.direction.expires=0
        self.assertIsNone(self.play.direction.take())
        self.begin()
        self.delta("[playful]")
        self.play.direction.observe(NS(type="response.event",delegation_id="current",event=dict(type="response.failed")))
        await self.play.speak(WORD)
        self.assertEqual(self.face.operations,[WORD])

    async def test_interruption_is_independent_of_packet_boundaries(self):
        self.play.near.active=Mock(side_effect=[True,False])
        await self.play.speak(WORD)
        await self.play.listen(WORD)
        await self.play.speak(QUIET+WORD)
        await self.play.listen(QUIET)
        await self.play.speak(QUIET+NEXT)
        await self.face.echo.put(WORD)   # stale echo cannot reopen playback
        await asyncio.sleep(.02)
        self.assertFalse(self.received)
        await self.face.echo.put(NOISE)
        await self.face.echo.put(NEXT)
        await self.wait(lambda:self.received)
        self.assertEqual([p for p,_ in self.received],[NEXT])

    async def test_timed_restart_without_a_silence_packet(self):
        self.play.near.active=Mock(side_effect=[True,False])
        await self.play.speak(WORD,start_ms=10,end_ms=30)
        await self.play.listen(WORD)
        await self.play.listen(QUIET)
        await asyncio.sleep(0)
        await self.play.speak(WORD,start_ms=30,end_ms=50)
        await self.play.speak(NEXT,start_ms=600,end_ms=620)
        self.assertEqual(self.face.operations,[WORD,"cut",NEXT])

    async def test_direction_cannot_cross_backend_messages(self):
        self.begin()
        self.delta("[war")
        self.play.direction.observe(NS(type="response.event",delegation_id="current",
            event=dict(type="response.output_text.delta",item_id="msg-b",content_index=0,delta="m] Hello")))
        self.assertIsNone(self.play.direction.take())

    async def test_pending_interrupt_cannot_cut_next_speech_or_open_its_gate(self):
        started, finish = asyncio.Event(), asyncio.Event()
        async def interrupt():
            started.set()
            await finish.wait()
            self.face.operations.append("cut")
        self.face.interrupt = interrupt
        self.play.near.active = Mock(side_effect=[True,False])
        await self.play.speak(WORD)
        await self.play.listen(WORD)
        await self.play.listen(QUIET)
        next_turn = asyncio.create_task(self.play.speak(QUIET + NEXT))
        await started.wait()
        await self.face.echo.put(NOISE)
        await self.face.echo.put(WORD)
        await asyncio.sleep(.02)
        self.assertFalse(self.received)
        finish.set()
        await next_turn
        self.assertEqual(self.face.operations,[WORD,"cut",NEXT])
        await self.face.echo.put(WORD)
        await asyncio.sleep(.02)
        self.assertFalse(self.received)
        await self.face.echo.put(NOISE)
        await self.face.echo.put(NEXT)
        await self.wait(lambda:self.received)
        self.assertEqual([p for p,_ in self.received],[NEXT])

    async def test_cut_tracks_samples_across_misaligned_packets_and_suppressed_words(self):
        self.play.near.active = Mock(side_effect=[True,False])
        await self.play.speak(WORD,start_ms=0,end_ms=20)
        await self.play.listen(WORD)
        await self.play.speak(QUIET+WORD,start_ms=20,end_ms=60)
        await self.play.listen(QUIET)
        await self.play.speak(WORD,start_ms=60,end_ms=80)
        await self.play.speak(WORD[:2]+QUIET[:170])
        await self.play.speak(QUIET[170:]+NEXT)
        self.assertEqual(self.face.operations,[WORD,"cut",NEXT])
