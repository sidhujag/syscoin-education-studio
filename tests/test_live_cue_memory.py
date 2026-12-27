"""Only a directed face's silent controls are omitted from private output drafts."""
from types import SimpleNamespace as Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_anam, agent_anam_account, agent_arrival, agent_live_sdk, client_live
from tests import test_agent_anam_account as fixture


class CueMemory(IsolatedAsyncioTestCase):
    opening = fixture.Accounts.opening

    async def capture(self, model):
        fixture.Accounts.setUp(self)
        media = dict(avatar_id="avatar", avatar_model=model, voice_id="ash", speech_model=client_live.MODEL)
        agent_anam_account.configure(self.agent, "renderer", "test-org",
                                     value="synthetic-renderer-credential", media=media)
        grant = self.opening(self.agent, media)
        grant.dispatch()
        grant.renderer_receipt("face")
        grant.settle({"session_id": "speech"}, final=False)
        grant.begin_observer("speech")
        self.worker.outside(grant.ticket, remote="speech", seconds=3)
        output = "session.output_transcript.delta"
        parts = [(output, "[cur"), ("session.input_transcript.delta", "I wrote [warm]."),
                 (output, "ious]Look [wa"), (client_live.OUTPUT_DRAFT, "ter] up."),
                 (client_live.OUTPUT_DRAFT, "[warm]"), (output, " Keep [x]. [ha")]

        async def events():
            for i, (kind, text) in enumerate(parts):
                yield Event(type=kind, event_id=f"part-{i}", start_ms=i, end_ms=i+1, delta=text)
            yield Event(type="session.closed", session=Event(id="speech"),
                        reason="close_requested", usage=Event(seconds=3))

        async def send(event):
            self.assertEqual(event["type"], "session.closed")

        relay = agent_live_sdk._Relay(grant, events(), send, set(), "speech", worker=object())
        relay.playback = Event(camera=False, renderer=agent_anam._AudioRenderer(media))
        await relay.outgoing()
        await relay.captions.put(None)
        await relay._remember()
        with patch.object(agent_arrival, "https", return_value=self.worker.f.send):
            await relay.finish_observer()
        rows = self.worker.rows("agent_private_captions")
        self.assertEqual([r["body"] for r in rows if r["role"] == "user"], ["I wrote [warm]."])
        return "".join(r["body"] for r in rows if r["role"] == "draft")

    async def test_split_controls_never_enter_actor_memory(self):
        self.assertEqual(await self.capture("cara-4.1-express"), "Look [water] up. Keep [x]. ")

    async def test_unknown_face_retains_literal_text(self):
        self.assertEqual(await self.capture("older"), "[curious]Look [water] up.[warm] Keep [x]. [ha")
