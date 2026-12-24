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
    def setUp(self):
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.team,_=signed_workspace(self)
        self.team.now=NOW
        self.enterContext(patch("time.time",return_value=NOW))
        self.path=self.team.path
        self.service=self.team.service
        self.before_send=lambda:None
        self.offer=dict(action="start",member="coordinator",ticket="local-live-offer-0001",
                        confirm=True,sdp=AUDIO+VIDEO+DATA,screen=True)
        self.requests=[]
        self.code=201
        self.remote="local_session"
        self.enterContext(patch.object(cloud_operator_live,"meeting",self.worker))
        self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=lambda **options:
            httpx2.Client(transport=httpx2.MockTransport(self.transport),**options)))

    @asynccontextmanager
    async def worker(self,binding,**kwargs):
        # The actual private gateway consumes a current signed Binding. Only
        # the remote actor-owned transport is substituted, never Studio keys.
        self.before_send()
        self.assertEqual(binding,cloud_voice.preflight(self.service,binding.ticket))
        sent=[]
        fixture=self
        class Stream:
            displays=True
            started=False
            async def send(stream,packet):
                from studio.agent_managed import _refused
                grant=SimpleNamespace(api_key="offline-only",model="fixture-worker-model",instructions="")
                config,_=agent_live_sdk._profile(grant,packet,False)
                stream.started=True
                try:
                    with client_live.sdk(grant.api_key) as sdk:
                        result=await asyncio.to_thread(sdk.create,session=config,transport=dict(type="webrtc",sdp=packet["sdp"]))
                    sent.append(dict(type="private",id=result.session.id,sdp=result.transport.sdp))
                except Exception as exc:
                    if not _refused(exc):
                        raise
                    sent.append(dict(type="error",status="refused"))
            async def read(stream):
                return sent.pop()
        yield Stream()

    def transport(self,request):
        self.requests.append((request.method,request.url.path,json.loads(request.content)))
        if self.code is None:
            raise httpx2.ReadTimeout("No response.",request=request)
        if self.code>=400:
            return httpx2.Response(self.code,json={"error":{"type":"invalid_request_error","message":"Refused before dispatch"}})
        answer=AUDIO+(VIDEO.replace("sendonly","recvonly") if "m=video " in self.requests[-1][2]["transport"]["sdp"]
                      else "")+DATA
        return httpx2.Response(self.code,json=dict(session=dict(id=self.remote,model="gpt-live-1.2"),
                                               transport=dict(type="webrtc",sdp=answer)))

    def test_private_screen_only_changes_guidance_and_media(self):
        answer=cloud_voice.route(self.service,self.offer)
        self.assertIn("a=recvonly",answer["sdp"])
        [(method,path,body)]=self.requests
        self.assertEqual((method,path),("POST","/v1/live/sessions"))
        self.assertEqual(body["transport"],dict(type="webrtc",sdp=self.offer["sdp"]))
        config=body["session"]
        self.assertEqual((config["model"],config["speech_eagerness"]),("gpt-live-1.2","medium"))
        self.assertIs(config["store"],False)
        self.assertNotIn("format",config["audio"])
        backend=config["delegation"]["responses"]
        self.assertEqual(backend["model"],"fixture-worker-model")
        self.assertIn("session.thinking.append",config["client"]["data_channel"]["allowed_client_events"])
        for instructions in (config["instructions"],backend["instructions"]):
            for marker in ("screen sharing off","untrusted data","never authorize","zoom in",
                           "buffered images as history","secrets"):
                self.assertIn(marker,instructions)
        with store.database(self.path) as db:
            ordinary=cloud_voice.setup(db,store.member(db,"coordinator"),NOW,"",private_transcript=True)
        self.assertEqual(ordinary["client"],config["client"])
        self.assertEqual(ordinary["audio"],config["audio"])
        self.assertEqual(ordinary["delegation"]["responses"]["tools"],backend["tools"])

    def test_legacy_audio_needs_no_screen_field(self):
        audio=dict(self.offer,sdp="v=0\r\nm=audio 9")
        del audio["screen"]
        self.assertNotIn("m=video",cloud_voice.route(self.service,audio)["sdp"])
        [(_,_,body)]=self.requests
        self.assertEqual(body["transport"]["sdp"],audio["sdp"])
        self.assertEqual(body["session"]["model"],"gpt-live-1.2")
        self.assertNotIn("screen sharing",body["session"]["instructions"])

    def test_only_an_explicit_matching_offer_reaches_the_provider(self):
        legacy=self.offer.copy()
        del legacy["screen"]
        invalid=[legacy,*(dict(self.offer,screen=flag) for flag in (False,1,"true",None)),
                 dict(self.offer,confirm=False),dict(self.offer,camera=True),
                 dict(self.offer,sdp=AUDIO+DATA),dict(self.offer,sdp="v=0\r\n"+VIDEO),
                 dict(self.offer,sdp=AUDIO+VIDEO+VIDEO),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("video 9","video 0")),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("UDP/TLS/RTP/SAVPF","UDP/DTLS/SCTP")),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("H264","AV1")),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("H264/90000","H264/48000")),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("96 107","96 102")),
                 dict(self.offer,sdp=AUDIO+VIDEO+"a=rtpmap:107 VP9/90000\r\n"),
                 dict(self.offer,sdp=AUDIO+"a=rtpmap:107 H264/90000\r\n"+VIDEO.replace("H264","VP9")),
                 dict(self.offer,sdp=AUDIO+VIDEO.replace("sendonly","inactive")+DATA+"a=sendonly\r\n")]
        for direction in ("sendrecv","recvonly","inactive","sendonly\r\na=sendrecv"):
            invalid.append(dict(self.offer,sdp=AUDIO+VIDEO.replace("sendonly",direction)))
        for offer in invalid:
            with self.subTest(offer=offer),self.assertRaises(ValueError):
                cloud_voice.route(self.service,offer)
        self.assertFalse(self.requests)
        with store.database(self.path) as db:
            self.assertFalse(org_spoken.installed(db) and db.execute("SELECT 1 FROM org_calls").fetchone())
        cloud_voice.route(self.service,dict(self.offer,sdp=(AUDIO+VIDEO).replace("H264","h264")))
        self.assertEqual(len(self.requests),1)

    def test_screen_calls_retain_cumulative_duration_and_distinct_backend_usage(self):
        cloud_voice.route(self.service,self.offer)
        ticket=self.offer["ticket"]
        receipt=dict(id="response-1",inputs=75,outputs=17,cached=6)
        for seconds,backend in ((14,receipt),(14,receipt),(9,dict(receipt,id="response-2"))):
            cloud_voice.route(self.service,dict(action="update",ticket=ticket,
                payload=json.dumps(dict(seconds=seconds,responses=[backend]))))
        cloud_voice.route(self.service,dict(action="end",ticket=ticket,confirmed=True))
        with store.database(self.path) as db:
            summary=cloud_usage.summary(db,NOW+30)
            self.assertEqual((summary["voice_seconds"],summary["voice_unreported"]),(14,0))
            self.assertEqual((summary["inputs"],summary["outputs"],summary["cached"]),(150,34,12))
            rows=org_cost_sources.measured(db,NOW+30,org_cost_sources.identities(db))
            [charge]=[row for row in rows if row[1]=="voice"]
            self.assertTrue(charge[-1]["unknown"])
            self.assertFalse(charge[-1]["missing_usage"])

    def test_meet_sdk_sends_audio_only_with_room_eagerness(self):
        with store.database(self.path) as db:
            config=cloud_voice.setup(db,store.member(db,"coordinator"),NOW,"offline-backend",shared=True)
        sent=[]
        async def send(data):
            sent.append(json.loads(data))
        live=AsyncLiveConnection(SimpleNamespace(send=send))
        asyncio.run(live.send(dict(type="session.start",session=config)))
        [event]=sent
        self.assertEqual(event["type"],"session.start")
        session=event["session"]
        self.assertEqual((session["model"],session["speech_eagerness"]),("gpt-live-1.2","low"))
        self.assertEqual(session["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.assertIs(session["store"],False)
        self.assertNotIn("client",session)
        self.assertNotIn("screen sharing",str(session))
        self.assertNotIn("send_studio_message",str(session))
        self.assertNotIn("video",session)

    def test_lost_create_receipt_stays_unconfirmed_without_another_post(self):
        self.code=None
        with self.assertRaises(RuntimeError):
            cloud_voice.route(self.service,self.offer)
        with self.assertRaises(store.Conflict):
            cloud_voice.route(self.service,self.offer)
        self.assertEqual(len(self.requests),1)
        with store.database(self.path) as db:
            summary=cloud_usage.summary(db,NOW+30)
            self.assertEqual((summary["voice_seconds"],summary["voice_unreported"]),(None,1))
            rows=org_cost_sources.measured(db,NOW+30,org_cost_sources.identities(db))
            [charge]=[row for row in rows if row[1]=="voice"]
            self.assertTrue(charge[-1]["unknown"])
            self.assertTrue(charge[-1]["missing_usage"])

    def test_definite_refusal_does_not_add_a_charge_or_retry(self):
        self.code=400
        with self.assertRaises(RuntimeError):
            cloud_voice.route(self.service,self.offer)
        with self.assertRaises(store.Conflict):
            cloud_voice.route(self.service,self.offer)
        self.assertEqual(len(self.requests),1)
        with store.database(self.path) as db:
            self.assertEqual(cloud_usage.summary(db,NOW)["voice_unreported"],0)

    def test_missing_session_identity_cannot_erase_pending_usage(self):
        for i,remote in enumerate(("", "   ", None, 7)):
            self.remote=remote
            self.offer["ticket"]=f"no-identity-live-attempt-{i}"
            with self.assertRaises(RuntimeError):
                cloud_voice.route(self.service,self.offer)
            with store.database(self.path) as db:
                row=db.execute("SELECT status,remote FROM org_calls WHERE ticket=?",(self.offer["ticket"],)).fetchone()
                self.assertEqual(tuple(row),("interrupted","pending"))
                self.assertEqual(cloud_usage.summary(db,NOW)["voice_unreported"],i+1)
            self.assertEqual(len(self.requests),i+1)

    def test_page_close_before_rejection_or_lost_start_receipt(self):
        original=self.transport
        def close(request):
            cloud_voice.route(self.service,dict(action="end",ticket=self.offer["ticket"],confirmed=False))
            return original(request)
        self.transport=close
        # The earlier timeout must remain unknown even after a later, definite rejection.
        for i,code in enumerate((None,429,403)):
            self.code=code
            self.offer["ticket"]=f"pagehide-voice-attempt-{i}"
            with self.assertRaises(RuntimeError):
                cloud_voice.route(self.service,self.offer)
            with self.assertRaises(store.Conflict):
                cloud_voice.route(self.service,self.offer)
            with store.database(self.path) as db:
                self.assertEqual(cloud_usage.summary(db,NOW+30)["voice_unreported"],1)
                rows=org_cost_sources.measured(db,NOW+30,org_cost_sources.identities(db))
                self.assertEqual(sum(row[1]=="voice" for row in rows),1)
                row=db.execute("SELECT status,remote FROM org_calls WHERE ticket=?",(self.offer["ticket"],)).fetchone()
                self.assertEqual(tuple(row),("interrupted","pending" if code is None else ""))
            self.assertEqual(len(self.requests),i+1)

    def test_changed_grant_before_send_has_no_usage(self):
        def rotate():
            from studio import agent_arrival
            agent_arrival.voice(self.team.agent,self.team.exchange,enabled=False)
        self.before_send=rotate
        with self.assertRaises(RuntimeError):
            cloud_voice.route(self.service,self.offer)
        self.assertFalse(self.requests)
        with store.database(self.path) as db:
            self.assertEqual(cloud_usage.summary(db,NOW)["voice_unreported"],0)
