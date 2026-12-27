"""Offline exercise of Anam's actual PCM stream, callback and frame formats."""
import asyncio
import json
from base64 import b64decode
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, Mock, call, patch

from studio import agent_anam, client_live
from tests.anam_local import MEDIA, Session, profile


@skipUnless(all(find_spec(name) for name in ("anam", "av", "numpy")), "Install the optional avatar dependencies")
class Passthrough(IsolatedAsyncioTestCase):
    def setUp(self):
        import anam
        self.events = anam.AnamEvent
        self.session = Session()
        self.client = self.session.client
        self.factory = self.enterContext(patch("anam.AnamClient", return_value=self.client))
        self.session.create_agent_audio_input_stream = lambda fmt: anam.AgentAudioInputStream(fmt, self)
        self.wire = []
        self.account = SimpleNamespace(key="synthetic")
        self.media = dict(MEDIA, speech_model=client_live.MODEL, voice_id="marin")
        self.config = dict(profile(), delivery="warm",
                           audio=dict(output=dict(voice=client_live.media_id(self.media))))
        self.receipt = Mock()
        self.current = Mock(return_value=True)
        self.duration = self.enterContext(patch("studio.agent_personas.duration", return_value=12))

    def renderer(self):
        return agent_anam.render_audio(self.media, self.config, account=self.account,
            duration_current=self.current, receipt=self.receipt)

    async def send_agent_audio_input(self, chunk, admitted):
        self.wire.append((chunk.sequence_number, b64decode(chunk.audio_data), chunk.sample_rate,
                          chunk.encoding, chunk.channels))
        admitted()

    async def send_agent_audio_input_end(self, admitted):
        self.wire.append("end")
        admitted()

    async def test_voice_sends_only_pcm_and_plays_only_returned_tracks(self):
        sid = self.session.session_id
        async with self.renderer() as face:
            self.receipt.assert_called_once_with(sid)
            self.assertFalse(self.client.connect_async.call_args.args[0].enable_session_replay)
            persona = self.factory.call_args.kwargs["persona_config"].to_dict()
            self.assertEqual(persona, dict(avatarId=MEDIA["avatar_id"], avatarModel=MEDIA["avatar_model"],
                                         enableAudioPassthrough=True, directorNotes={"presetStyle":"warm"}))
            for invalid in (b"", b"odd", "text"):
                with self.assertRaises(ValueError):
                    await face.write(invalid)
            await face.end()
            await face.write(b"ab")
            await face.write(b"cd")
            await face.end()
            await face.interrupt()
            await face.write(b"ef")
            await face.interrupt()
            self.assertEqual(self.session.interrupt.await_count, 2)
            self.assertEqual(self.wire, [(0,b"ab",24000,"pcm_s16le",1),(1,b"cd",24000,"pcm_s16le",1),
                                         "end",(0,b"ef",24000,"pcm_s16le",1),"end"])
            self.assertFalse(self.session.speech)
            self.assertTrue(self.session.mic.empty())
            self.session.tone()
            self.session.frame(3)
            audio = face.audio()
            first, second = await anext(audio), await anext(audio)
            self.assertEqual(len(first[0]), 960)
            self.assertAlmostEqual(second[1]-first[1], .02)
            self.assertEqual((await anext(face.video())).pts, 10800)
        self.client.close.assert_awaited_once()
        self.duration.assert_called_once_with(sid, key=self.account.key, before_send=self.current)
        self.assertEqual(self.receipt.call_args_list, [call(sid), call(sid,12)])
        with self.assertRaises(ConnectionError):
            await face.write(b"no")

    async def test_immediate_cue_uses_sdk_and_never_holds_up_speech(self):
        from anam.client import Session as AnamSession
        async def unavailable(timeout):
            await asyncio.Event().wait()
        channel = SimpleNamespace(_data_channel_open=True, send_data_message=Mock(return_value=True),
                                  wait_for_data_channel=AsyncMock(side_effect=unavailable))
        self.client._streaming_client = channel
        self.session.send_director_note_cue = AnamSession(self.client).send_director_note_cue
        self.config.pop("delivery")
        async with self.renderer() as face:
            self.assertTrue(await face.cue("curious"))
            self.assertEqual(json.loads(channel.send_data_message.call_args.args[0]),
                             dict(message_type="director_note_cue", cue=dict(tag="curious")))
            for invalid in ("[curious]", "private feedback", None):
                self.assertFalse(await face.cue(invalid))
            channel.send_data_message.assert_called_once()
            channel.send_data_message.return_value = False
            self.assertFalse(await face.cue("concerned"))
            channel._data_channel_open = False
            async with asyncio.timeout(.5):
                self.assertFalse(await face.cue("surprised"))
                await face.write(b"ab")
            channel._data_channel_open = True
        self.assertFalse(await face.cue("warm"))
        self.assertEqual(channel.send_data_message.call_count, 2)
        channel.wait_for_data_channel.assert_awaited_once()
        self.assertEqual(self.wire, [(0,b"ab",24000,"pcm_s16le",1)])

    async def test_unsupported_avatar_skips_cues(self):
        self.media["avatar_model"] = "cara-3"
        self.config["audio"]["output"]["voice"] = client_live.media_id(self.media)
        self.session.send_director_note_cue = AsyncMock()
        async with self.renderer() as face:
            self.assertFalse(await face.cue("warm"))
        self.session.send_director_note_cue.assert_not_awaited()

    async def test_media_mismatch_never_starts_another_path(self):
        with self.assertRaises(ValueError):
            async with agent_anam.connect("synthetic", self.media, account=self.account, duration_current=self.current):
                self.fail()
        self.config["audio"]["output"]["voice"] = client_live.media_id(MEDIA)
        with self.assertRaises(ValueError):
            async with self.renderer():
                self.fail()
        self.media = MEDIA
        with self.assertRaises(ValueError):
            async with self.renderer():
                self.fail()
        self.factory.assert_not_called()

    async def test_error_before_ready(self):
        async def connect(options):
            await self.client._emit(self.events.ERROR, "unavailable")
            return self.session
        self.client.connect_async.side_effect = connect
        with self.assertRaises(ConnectionError):
            async with self.renderer():
                self.fail()
        self.receipt.assert_not_called()
        self.client.close.assert_awaited_once()
        self.duration.assert_not_called()

    async def test_rejected_binding_releases_session_before_any_speech(self):
        self.receipt.side_effect = ValueError("different call")
        with self.assertRaisesRegex(ValueError, "different call"):
            async with self.renderer():
                self.fail()
        self.assertFalse(self.wire)
        self.client.close.assert_awaited_once()
        self.duration.assert_not_called()

    async def test_loss_unblocks_both_tracks_and_no_estimated_seconds(self):
        self.duration.return_value = None
        async with self.renderer() as face:
            readers = [asyncio.create_task(anext(track, None)) for track in (face.audio(), face.video())]
            await asyncio.sleep(0)
            await self.client._emit(self.events.CONNECTION_CLOSED, "lost", None)
            async with asyncio.timeout(1):
                self.assertEqual(await asyncio.gather(*readers), [None,None])
            with self.assertRaises(ConnectionError):
                await face.write(b"no")
        self.receipt.assert_called_once_with(self.session.session_id)

    async def test_cancel_while_waiting_for_frames_closes_once(self):
        started = asyncio.Event()
        self.duration.side_effect = ValueError("retired")
        async def consume():
            async with self.renderer() as face:
                started.set()
                await anext(face.audio())
        task = asyncio.create_task(consume())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.client.close.assert_awaited_once()
        self.receipt.assert_called_once_with(self.session.session_id)

    async def test_cancel_during_binding_still_matches_final_receipt(self):
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), Event()
        def bind(sid, seconds=None):
            if seconds is None:
                loop.call_soon_threadsafe(started.set)
                if not release.wait(2):
                    raise TimeoutError()
        self.receipt.side_effect = bind
        async def open_session():
            async with self.renderer():
                self.fail()
        task = asyncio.create_task(open_session())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.client.close.assert_awaited_once()
        sid = self.session.session_id
        self.assertEqual(self.receipt.call_args_list, [call(sid), call(sid,12)])
        self.assertFalse(self.wire)
