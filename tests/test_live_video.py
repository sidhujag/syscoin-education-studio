"""Exercise both Live transports with the installed SDK and no network."""
import asyncio
from importlib.util import find_spec
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

from studio import agent_live_sdk, client_live, cloud_operator_live, cloud_usage, cloud_voice, org_cost_sources, org_spoken, org_store as store
from tests.meet_fixtures import signed_workspace

if not find_spec("agents") or not find_spec("openai") or not find_spec("httpx2"):
    raise SkipTest("Live session tests need the hosted SDK.")

import httpx2
import openai
from openai.resources.live.live import AsyncLiveConnection


NOW = 1_800_000_000
AUDIO = ("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
         "a=sendrecv\r\na=rtpmap:111 opus/48000/2\r\n")
VIDEO = ("m=video 9 UDP/TLS/RTP/SAVPF 96 107\r\na=sendonly\r\n"
         "a=rtpmap:96 VP8/90000\r\na=rtpmap:107 H264/90000\r\n")
DATA = "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"


class LiveVideo(TestCase):
    """Signed relay admission; provider-only PCM and explicit screen scope."""
    def setUp(self):
        from tests.test_live_connection import Connection,audio_sdp
        self.call=Connection()
        self.addCleanup(self.call.doCleanups)
        self.call.setUp()
        self.service=self.call.service
        self.path=self.call.f.path
        self.ticket="local-live-offer-0001"
        self.audio_sdp=audio_sdp

    def start(self,*,screen=False,ticket=None,sdp=None):
        return self.call.start_ticket(ticket or self.ticket,sdp=sdp,screen=screen)

    def test_private_screen_only_changes_guidance_and_media(self):
        result=self.start(screen=True)
        self.assertEqual(result["voice_transport"],"worker_relay")
        self.assertIn("a=recvonly",result["sdp"])
        self.assertEqual(self.call.sdk.create.call_count,1)
        config=self.call.sdk.create.call_args.kwargs["session"]
        self.assertEqual((config["model"],config["speech_eagerness"]),("gpt-live-1.2","medium"))
        self.assertEqual(config["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.assertFalse(config["store"])
        self.assertNotIn("client",config)
        backend=config["delegation"]["responses"]
        for instructions in (config["instructions"],backend["instructions"]):
            for marker in ("screen sharing off","untrusted data","never authorize","zoom in",
                           "buffered images as history","secrets"):
                self.assertIn(marker,instructions)
        self.assertNotIn("m=video",str(config))

    def test_audio_needs_no_screen_track(self):
        result=self.start()
        self.assertNotIn("m=video",result["sdp"])
        config=self.call.sdk.create.call_args.kwargs["session"]
        self.assertEqual(config["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.assertNotIn("screen sharing",config["instructions"])

    def test_only_explicit_matching_relay_offer_reaches_provider(self):
        from tests.test_live_connection import prepared
        offer,auth=prepared(self.service,self.ticket,"coordinator",self.call.clock,screen=True)
        clean=offer["sdp"]
        legacy=offer.copy(); del legacy["screen"]
        invalid=[legacy,*(dict(offer,screen=flag) for flag in (False,1,"true",None)),
            dict(offer,confirm=False),dict(offer,camera=True),dict(offer,sdp=self.audio_sdp()),
            dict(offer,sdp=clean.replace("video 9","video 0")),
            dict(offer,sdp=clean.replace("H264","AV1")),
            dict(offer,sdp=clean.replace("H264/90000","H264/48000")),
            dict(offer,sdp=clean.replace("a=sendonly","a=recvonly")),
            dict(offer,sdp=clean.replace("a=sendonly","a=sendrecv")),
            dict(offer,sdp=clean.replace(" typ relay"," typ host")),
            dict(offer,sdp=clean.replace("50000","50016")),
            dict(offer,relay="f"*64)]
        for attempt in invalid:
            with self.subTest(attempt=attempt),self.assertRaises(ValueError):
                cloud_voice.start(self.service,attempt,**auth)
        self.call.sdk.create.assert_not_called()
        with store.database(self.path) as db:
            self.assertFalse(org_spoken.installed(db) and db.execute("SELECT 1 FROM org_calls").fetchone())
        cloud_voice.start(self.service,offer,**auth)
        self.assertEqual(self.call.sdk.create.call_count,1)

    def test_worker_meter_retains_exact_usage_and_browser_cannot_forge_meter(self):
        from types import SimpleNamespace as Item
        def receipt(id):
            return Item(type="response.event",event=dict(type="response.completed",
                 response=dict(id=id,usage=dict(input_tokens=75,output_tokens=17,input_tokens_details=dict(cached_tokens=6)))))
        self.call.native_events=[receipt("response-1"),receipt("response-1"),receipt("response-2"),
                                 Item(type="session.usage.updated",usage=Item(seconds=9))]
        self.start(screen=True)
        with self.call.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(12,1))
            self.assertEqual(tuple(db.execute("SELECT sum(inputs),sum(outputs),sum(cached) FROM agent_live_responses").fetchone()),(150,34,12))
        with self.assertRaises(ValueError):
            cloud_voice.route(self.service,dict(action="update",ticket=self.ticket,payload=json.dumps(dict(seconds=1000))))
        with self.assertRaises(ValueError):
            cloud_voice.route(self.service,dict(action="update",ticket=self.ticket,
                 payload=json.dumps(dict(responses=[dict(id="browser-forgery",inputs=9,outputs=9,cached=0)]))))
        with self.call.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(12,1))

    def test_meet_sdk_sends_audio_only_with_room_eagerness(self):
        with store.database(self.path) as db:
            config=cloud_voice.setup(db,store.member(db,"coordinator"),self.call.clock,"offline-backend",shared=True)
        sent=[]
        async def send(data): sent.append(json.loads(data))
        live=AsyncLiveConnection(SimpleNamespace(send=send))
        asyncio.run(live.send(dict(type="session.start",session=config)))
        session=sent[0]["session"]
        self.assertEqual((session["model"],session["speech_eagerness"]),("gpt-live-1.2","low"))
        self.assertEqual(session["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.assertFalse(session["store"])
        self.assertNotIn("client",session)
        self.assertNotIn("screen sharing",str(session))
        self.assertNotIn("send_studio_message",str(session))

    def test_lost_primary_start_receipt_stays_unconfirmed_without_another_start(self):
        self.call.sdk.create.side_effect=TimeoutError("Lost native session start")
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(store.Conflict):
            self.start()
        self.assertEqual(self.call.sdk.create.call_count,1)
        with self.call.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state FROM agent_live_calls").fetchone()),("unknown",))
        with store.database(self.path) as db:
            self.assertEqual(cloud_usage.summary(db,self.call.clock)["voice_unreported"],1)

    def test_missing_session_identity_cannot_erase_pending_usage(self):
        self.call.sdk.create.return_value=SimpleNamespace(session=SimpleNamespace(id="",model=client_live.MODEL))
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertEqual(self.call.sdk.create.call_count,1)
        with self.call.f.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_live_calls").fetchone()[0],"unknown")
        with store.database(self.path) as db:
            self.assertEqual(cloud_usage.summary(db,self.call.clock)["voice_unreported"],1)
