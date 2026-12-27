"""Signed, offline worker calls with separate Live and Anam receipts."""
import asyncio
from base64 import b64decode, b64encode
from contextlib import asynccontextmanager
from functools import partial
from importlib.util import find_spec
import json
import os
import threading
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from studio import agent_anam, agent_anam_account, agent_arrival, agent_camera
from studio import client_live, client_turn, org_appearance, org_arrival_mail, org_arrivals
from studio.agent_store import digest
from tests import test_agent_anam_transport as transport, test_agent_live as fixture
from tests.anam_local import tool, until
from tests.test_client_turn import DATA, RAW


MEDIA = dict(avatar_id="approved-face", voice_id="ash", speech_model=client_live.MODEL)
MIC = b"\x01\x02" * 480
SPEECH = b"\x03\x04" * 480
RENDERED = b"\x05\x06" * 480
PRIVATE = "A private memory about a willow orchard."


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.session = NS(id="sid-live", model=client_live.MODEL)

    async def send(self, packet):
        self.sent.append(packet)
        kind = packet["type"]
        if kind == "session.start":
            await self.events.put(NS(type="session.started", session=self.session))
        elif kind == "session.thinking.append":
            await self.events.put(NS(type="session.thinking.appended", client_event_id=packet["event_id"]))
        elif kind == "session.close":
            await self.events.put(NS(type="session.closed", session=self.session,
                                     reason="close_requested", usage=NS(seconds=11)))

    async def recv(self):
        return await self.events.get()

    def __aiter__(self):
        return self

    __anext__ = recv


class Face:
    def __init__(self):
        self.samples = []
        self.sound, self.frames = asyncio.Queue(), asyncio.Queue()

    async def write(self, pcm):
        self.samples.append(pcm)

    async def end(self):
        pass

    async def interrupt(self):
        pass

    async def audio(self):
        while True:
            yield await self.sound.get()

    async def video(self):
        while True:
            yield await self.frames.get()
            self.frames.task_done()


@skipUnless(all(find_spec(name) for name in ("agents", "webrtcvad", "numpy", "av")), "Install the voice test dependencies")
class SignedPassthrough(IsolatedAsyncioTestCase):
    # The fixture reserves the exact packet, signs each fresh dispatch and
    # background challenge, and records admission on the simulated Studio.
    open = transport.SignedMedia.open
    stop = transport.SignedMedia.stop

    async def asyncSetUp(self):
        self.worker = fixture.Live()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()
        self.member = self.worker.record()["member"]
        self.current_private = True
        self.commands, self.events = asyncio.Queue(), asyncio.Queue()
        self.external, self.browser, self.connections = [], [], []
        self.audio, self.video, self.toggles = [], [], []
        self.socket, self.face = Socket(), Face()
        self.peer = NS(session_id=self.socket.session.id)
        self.worker.agent.memory(enabled=True, profile=PRIVATE)
        agent_anam_account.configure(self.worker.agent, "renderer", "test-org",
                                     value="synthetic-renderer-secret", media=MEDIA)
        self.enterContext(patch.object(org_appearance, "persona", return_value=MEDIA))
        # Supply the real signed present_steps handler on the fixture database.
        service = NS(config=NS(deployment="test-build"), vault=NS(metadata=lambda:dict(revision=1)))
        def exchange(packet):
            if "tool" not in packet["data"]:
                return self.worker.f.send(packet)
            self.worker.f.sent.append(packet)
            with self.worker.f.db() as db:
                return org_arrivals.exchange(db, self.worker.now, packet, deployment="test-build",
                    handler=partial(org_arrival_mail.handle, service=service))
        exchange.studio_origin = self.worker.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival, "https", return_value=exchange))
        self.enterContext(patch.dict(os.environ, ANAM_TURN=json.dumps(DATA)))
        self.enterContext(patch.object(agent_anam, "connect", side_effect=AssertionError("Unexpected TTS")))
        self.enterContext(patch.object(client_live, "meeting_sdk", self.connection))
        self.enterContext(patch.object(agent_anam, "render_audio", self.renderer))
        self.enterContext(patch.object(agent_camera, "answer", self.camera))

    @asynccontextmanager
    async def connection(self, key):
        self.connections.append("live")
        self.assertEqual(key, self.grant.api_key)
        yield self.socket

    @asynccontextmanager
    async def renderer(self, media, config, *, account, duration_current, receipt):
        self.connections.append("anam")
        self.assertEqual(media, MEDIA)
        self.assertLessEqual(set(config), {"model", "audio", "performance", "delivery"})
        self.assertNotIn(PRIVATE, str(config))
        self.assertEqual(config["audio"]["output"]["voice"], client_live.media_id(media))
        self.assertEqual(account.key, "synthetic-renderer-secret")
        self.assertTrue(await asyncio.to_thread(duration_current))
        await asyncio.to_thread(receipt, "sid-anam")
        try:
            yield self.face
        finally:
            await asyncio.to_thread(receipt, "sid-anam", 8)

    @asynccontextmanager
    async def camera(self, offer, *, transport, camera=True):
        self.assertTrue(camera)
        self.assertEqual(transport[0].public(), DATA)
        async def send(event):
            self.browser.append(event)
            return True
        async def run(live, relay):
            await live.input(MIC)
            await relay.pump(self.commands.get)
        yield NS(send=send, run=run, show=self.toggles.append, video=self.video.append,
                 audio=lambda pcm, when:self.audio.append(pcm)), offer

    async def media(self, meet):
        await self.socket.events.put(NS(type="session.output_audio.delta", delta=b64encode(SPEECH).decode()))
        await until(lambda: self.face.samples)
        self.assertEqual(self.face.samples, [SPEECH])
        self.assertFalse(self.audio)
        self.assertFalse(any(p["type"] == "session.output_audio.delta" for p in self.external))
        await self.face.sound.put((RENDERED, 0.0))
        if meet:
            await until(lambda: any(p["type"] == "session.output_audio.delta" for p in self.external))
            self.assertEqual([b64decode(p["delta"]) for p in self.external
                              if p["type"] == "session.output_audio.delta"], [SPEECH])
        else:
            await until(lambda: self.audio)
            self.assertEqual(self.audio, [SPEECH])
            self.assertFalse(any(p["type"] == "session.output_audio.delta" for p in self.browser))

    async def toggle_camera(self):
        from av import VideoFrame
        first, visible, last = [VideoFrame(16, 16, "rgb24") for _ in range(3)]
        await self.face.frames.put(first)
        await asyncio.wait_for(self.face.frames.join(), 3)
        self.assertFalse(self.video)
        for i, (enabled, frame) in enumerate(((True, visible), (False, last)), 1):
            request = tool(f"camera-{i}", enabled)
            await self.socket.events.put(NS(type="response.event",
                event=dict(type="response.output_item.done", item=request)))
            await until(lambda: len(self.toggles) == i)
            self.assertIs(self.toggles[-1], enabled)
            self.assertIn(dict(type="studio.display", agent_camera=enabled,
                               agent_camera_id=request["call_id"]), self.browser)
            await self.face.frames.put(frame)
            await asyncio.wait_for(self.face.frames.join(), 3)
            self.assertEqual(self.video, [visible])
        with self.worker.f.db() as db:
            receipts = db.execute("SELECT request,result FROM org_voice_tools ORDER BY request").fetchall()
        self.assertEqual([(r[0], json.loads(r[1])["visual"]) for r in receipts],
                         [("camera-1", "camera"), ("camera-2", "camera")])
        self.assertNotIn("present_steps", str(self.browser))

    def captions(self):
        with self.worker.agent.store() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_private_captions'").fetchone():
                return []
            return list(map(tuple, db.execute(
                "SELECT role,body FROM agent_private_captions WHERE ticket=? ORDER BY rowid", (self.grant.ticket,))))

    async def call(self, *, meet, withdraw=False):
        if not meet:
            self.assertTrue(agent_arrival.voice(self.worker.agent, self.worker.f.send,
                                                enabled=True, worker=True)["worker"])
        offer = None if meet else client_turn.sanitize(RAW, client_turn.Relay.read(DATA))[0]
        opening = await self.open(offer)
        self.assertEqual(opening["type"], "session.started" if meet else "private")
        self.assertEqual((opening["session"] if meet else opening)["id"], self.socket.session.id)
        if meet:
            await self.commands.put(dict(type="session.input_audio.append", audio=b64encode(MIC).decode()))
        await until(lambda: any(p["type"] == "session.input_audio.append" for p in self.socket.sent))
        [start] = [p["session"] for p in self.socket.sent if p["type"] == "session.start"]
        self.assertEqual((start["model"], start["audio"]["output"]["voice"]), (client_live.MODEL, "ash"))
        self.assertEqual(start["delegation"]["responses"]["model"], self.grant.model)
        self.assertEqual(PRIVATE in str(self.socket.sent), not meet)
        self.assertIn(dict(type="session.input_audio.append", audio=b64encode(MIC).decode()), self.socket.sent)
        self.assertFalse(self.face.samples)
        await self.media(meet)
        if not meet and not withdraw:
            await self.toggle_camera()
        words = [("user", "Which trail "), ("user", "is open?"), ("draft", "North trail.")]
        for i, (role, text) in enumerate(words):
            kind = "session.input_transcript.delta" if role == "user" else "session.output_transcript.delta"
            await self.socket.events.put(NS(type=kind, event_id=f"part-{i}", delta=text,
                                            start_ms=100*i, end_ms=100*(i+1)))
        await until(lambda: len(self.captions()) == len(words))
        self.assertEqual(self.captions(), words)
        if withdraw:
            await asyncio.to_thread(agent_arrival.voice, self.worker.agent, self.worker.f.send, enabled=False)
            self.assertFalse(self.grant.current())
        else:
            await self.commands.put(dict(type="session.close"))
        await asyncio.wait_for(self.pump, 5)
        self.assertEqual(self.captions(), words[:2] if withdraw else words)
        [observer] = self.worker.rows("agent_direct_observers")
        self.assertEqual((observer["state"], observer["session"]),
                         ("unknown" if withdraw else "closed", digest("sid-live")))
        [call], [face], [charge] = (self.worker.rows(name) for name in
            ("agent_live_calls", "agent_live_renderers", "agent_model_runs"))
        self.assertCountEqual(self.connections, ["live", "anam"])
        self.assertEqual((call["ticket"], call["model"]), (self.grant.ticket, client_live.media_id(MEDIA)))
        self.assertEqual((call["session"], call["seconds"], call["final"]), (digest("sid-live"), 11, 1))
        self.assertEqual((face["ticket"], face["session"], face["seconds"]),
                         (self.grant.ticket, digest("sid-anam"), 8))
        self.assertEqual((charge["state"], charge["dispatches"]), ("completed", 1))
        self.assertEqual(self.face.samples, [SPEECH])
        public = str((self.external, self.browser, self.worker.f.sent))
        for secret in (PRIVATE, self.grant.api_key, self.grant.anam_account.key, "sid-anam"):
            self.assertNotIn(secret, public)
        if not meet:
            for _, text in words:
                self.assertNotIn(text, public)

    async def test_signed_private_audio_and_local_context(self):
        await self.call(meet=False)

    async def test_context_page_cannot_overtake_committed_camera_change(self):
        # Try to allocate the signed context page after the accepted display
        # change but before its receipt is returned, without retrying either.
        committed, page = threading.Event(), threading.Event()
        request, exchange = agent_arrival._request, agent_arrival._exchange
        calls = []

        def allocate(agent, action, data, *args, **kwargs):
            if action == "events":
                committed.wait(.4)
            packet = request(agent, action, data, *args, **kwargs)
            if action == "events":
                page.set()
            return packet

        def complete(packet, transport):
            reply = exchange(packet, transport)
            if "tool" in packet["data"]:
                calls.append(packet["data"]["tool"]["call_id"])
                committed.set()
                page.wait(.4)
            return reply

        with patch.object(agent_arrival, "_request", allocate), patch.object(agent_arrival, "_exchange", complete):
            await self.call(meet=False)
        self.assertTrue(page.is_set())
        self.assertEqual(calls, ["camera-1", "camera-2"])

    async def test_signed_meet_without_owner_background(self):
        await self.call(meet=True)

    async def test_withdrawal_keeps_received_input_and_separate_usage(self):
        await self.call(meet=False, withdraw=True)

    async def test_changed_renderer_account_prevents_both_connections(self):
        self.assertEqual(await self.open(change=True), dict(type="error", status="refused"))
        await asyncio.wait_for(self.pump, 5)
        self.assertEqual(self.connections, [])
        self.assertEqual(self.worker.rows("agent_model_runs"), [])

    async def test_video_start_failure_keeps_one_authorized_voice_and_no_invented_duration(self):
        @asynccontextmanager
        async def unavailable(*args,**kwargs):
            raise agent_anam.RendererUnavailable()
            yield
        with patch.object(agent_anam,"render_audio",unavailable):
            opening=await self.open(None)
            self.assertEqual(opening["type"],"session.started")
            await self.socket.events.put(NS(type="session.output_audio.delta",delta=b64encode(SPEECH).decode()))
            await until(lambda:any(p["type"]=="session.output_audio.delta" for p in self.external))
            await self.commands.put(dict(type="session.close"))
            await asyncio.wait_for(self.pump,5)
        self.assertEqual([b64decode(p["delta"]) for p in self.external if p["type"]=="session.output_audio.delta"],[SPEECH])
        [row]=self.worker.rows("agent_live_renderers")
        self.assertEqual((row["session"],row["seconds"]),(None,None))
        self.assertEqual(self.connections,["live"])
        self.assertEqual(self.worker.rows("agent_live_calls")[0]["seconds"],11)
