"""No credentials or external calls. Exercise actual request construction against local fakes."""
from base64 import b64decode
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from studio import (cloud_direct,cloud_media,cloud_provider,cloud_understand as clips,
                    org_growth,org_reviews,org_routes,org_runtime,org_store as store,organization)
from tests.hosted_fixture import hosted
from tests.test_cloud_provider import reply,response

MODEL="gpt-6.3-astra"
ID="562228a1-18cf-4bbb-bc45-07a8b7bbb423"
FILE="file-Uploaded123"
VIDEO=b"\x00\x00\x00\x20ftypisom"+"synthetic bytes".encode()
AUDIO=b"RIFF\x00\x00\x00\x00WAVEexample"
STILL=b"\xff\xd8\xff\xd9"


class Rows(list):
    def fetchone(self):
        return self[0] if self else None


class Files:
    """Stand in for only the binary file store. Use real org store transactions."""
    def __init__(self,path):
        self.path=path
        self.pool=self
        self.files={}
        self.depth=0

    def org_database(self,write=False):
        return store.database(self.path,write=write)

    @contextmanager
    def connection(self):
        self.depth+=1
        try:
            yield self
        finally:
            self.depth-=1

    def execute(self,query,params=()):
        if "advisory_xact_lock" in query:
            return Rows()
        if "event_id=ANY(" in query:
            items=[(e,x) for e,x in self.files.items() if e in params[0]]
            if "count(*)" in query:
                return Rows((e,1) for e,x in items)
            if "position,mime,preview" in query:
                return Rows((e,0,x.mime,x.preview) for e,x in items)
            if "id,mime,size" in query:
                return Rows((e,x.id,x.mime,len(x.data)) for e,x in items)
        if "SELECT size FROM studio_media" in query:
            ident,event,mime=params
            f=self.files.get(event)
            return Rows([(len(f.data),)]) if f and f.mime==mime and f.id==ident else Rows()
        if "SELECT data FROM studio_media_chunk" in query:
            return Rows((f.data,) for f in self.files.values() if f.id==params[0])
        raise AssertionError("Unexpected query "+query[:80])


def items(samples,*,identifier=FILE):
    def call(kind,**attrs):
        return dict(id="vi_"+kind,type=kind,call_id="read",execution="server",status="completed",**attrs)
    return [call("video_read_call",file_id=identifier,start_seconds=0,end_seconds=10,
                 modalities=["frames","audio"]),
            call("video_read_call_output",output=samples)]


class Understanding(unittest.TestCase):
    def setUp(self):
        for fn in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(fn,side_effect=AssertionError("Offline only.")))
        self.now=1800000000
        folder=self.enterContext(TemporaryDirectory())
        path=Path(folder)/"studio.db"
        store.init(path,self.now)
        self.files=Files(path)
        self.swarm=hosted(self.files,Path(__file__).resolve().parents[1]/"sources")
        self.revision=7
        self.swarm.org_route_revision=lambda:self.revision
        self.swarm.org_api_model=MODEL
        self.swarm.org_parallelism=2
        self.swarm.org_api_request=cloud_provider.Provider(lambda:"synthetic",for_sector=lambda _: "synthetic")
        self.service=SimpleNamespace(swarm=self.swarm,pool=self.files,
              vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=self.revision)))
        self.serial=0
        self.sent=[]
        self.uploaded=[]
        self.removed=[]
        self.live=False
        self.after_upload=None
        self.after_send=None
        self.rejected=False
        self.fail_upload=self.fail_delete=self.fail_inference=False
        self.calls=items(dict(frames=[dict(timestamp_seconds=2.5),dict(timestamp_seconds=1)],
                              audio=dict(start_seconds=.25)))
        self.enterContext(patch.object(cloud_provider,"HTTPSConnection",side_effect=self.connect))

    def connect(self,host,timeout):
        self.assertEqual(host,"api.openai.com")
        channel=SimpleNamespace(set_debuglevel=lambda _:None,close=lambda:None)
        def send(method,path,*,body,headers):
            self.assertFalse(self.files.depth,"Never hold attachment locks across provider calls")
            if path=="/v1/files":
                self.assertEqual(method,"POST")
                self.uploaded.append(body)
                if self.after_upload:
                    self.after_upload()
                if self.fail_upload:
                    raise TimeoutError
                channel.getresponse=lambda:reply(dict(id=FILE))
                return
            if path.startswith("/v1/files/"):
                self.assertEqual(method,"DELETE")
                self.removed.append(path)
                if self.fail_delete:
                    raise TimeoutError
                channel.getresponse=lambda:reply(dict(id=FILE,deleted=True))
                return
            self.assertEqual((method,path),("POST","/v1/responses"))
            current=json.loads(body)
            self.sent.append(current)
            if self.after_send:
                self.after_send()
            if self.fail_inference:
                raise TimeoutError
            answer=dict(answer="The marker is near one second.")
            if self.live:
                answer=dict(title="Example",report="One sampled scene.",focus="New evidence.",
                       outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
                       management=dict(action="",member_id="",rank="",role="",region="",reason=""),team_lesson="",
                       project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                       deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
                if "group_reply" in current["text"]["format"]["schema"]["properties"]:
                    answer["group_reply"]="Observed near one second."
            out=response(answer)
            if any(t["type"]=="video_read" for t in current.get("tools",())):
                out["output"][1:1]=self.calls
            channel.getresponse=lambda:reply(out)
        channel.request=send
        return channel

    def act(self,action,**kwargs):
        self.serial+=1
        with self.files.org_database() as db:
            version=store.settings(db)["version"]
        message=dict(action=action,version=version,request_id=str(self.serial),**kwargs)
        result=organization.act(self.swarm,message,now=self.now)
        self.assertEqual(result,organization.act(self.swarm,message,now=self.now))
        return result

    def submit(self,*,opt=True,mime="video/mp4",group=None,attachment=ID):
        fields=dict(media=[attachment],body="Locate the first visible marker and the bell.")
        if opt:
            fields["analyze"]=MODEL
        if group is not None:
            out=self.act("group_message",group_id=group,revision=1,**fields)
        else:
            out=self.act("message",member_id="coordinator",direct=not self.live,**fields)
        self.file_id=out["event_id"]
        audio=mime.startswith("audio/")
        self.files.files[self.file_id]=SimpleNamespace(mime=mime,data=AUDIO if audio else VIDEO,
                                                       id=UUID(attachment),preview=b"" if audio else STILL)
        self.ticket=dict(member_id="coordinator",event_id=self.file_id,model=MODEL,
                         version=out["version"],confirm_spend=True)

    def start(self):
        self.live=True
        self.act("start",budget=96)

    def enable_alternate(self):
        self.live=True
        route=org_routes.Route("openai","test-alternate",actors=("coordinator",),member=True)
        self.swarm.org_routes=(route,)
        self.swarm.org_deployment="test-build"
        with self.files.org_database() as db:
            rev=org_routes.settings(db,self.swarm)["revision"]
        self.act("start",budget=96,inference_routes=dict(revision=rev,routes=[route.id]))

    def select_alternate(self):
        actor="coordinator"
        with self.files.org_database(write=True) as db:
            org_reviews.install(db)
            org_growth._record(db,self.now,actor,"owner_accept","reviewed-artifact",
                               "Checked task","Independent acceptance.")
            proof=org_reviews._proof(db,actor,self.now)
            self.assertTrue(org_reviews._advance(db,store.member(db,actor),"owner",self.now,proof,"Checked"))
            plan=org_routes.reviewed(db,self.swarm,actor,self.now)
            context={}
            org_routes.offer_choice(plan,context,dict(properties={},required=[]))
            self.assertIn("test-alternate",plan.options)
            org_routes.choose(db,actor,self.now,context,dict(preferred_model="test-alternate"))

    def ask(self):
        if self.live:
            return org_runtime.process_one(self.swarm,clock=lambda:self.now)
        return cloud_direct.reply(self.service,self.ticket,clock=lambda:self.now)

    def media(self):
        messages=[dict(id=self.file_id)]
        with self.files.org_database() as db, patch.object(cloud_media.time,"time",return_value=self.now):
            cloud_media.describe(self.files,messages,db=db)
        return messages[0]["media"][0]

    def costs(self):
        with self.files.org_database() as db:
            return org_runtime.allowance(db,self.now)

    def parts(self):
        return next(m["content"] for m in self.sent[-1]["input"] if m["role"]=="user")

    def test_stopped_one_receipt_and_cleanup(self):
        self.submit()
        receipt=self.ask()
        self.assertEqual(receipt["state"],"answered")
        self.assertEqual(self.ask(),receipt)
        self.assertEqual((len(self.sent),len(self.uploaded)),(1,1))
        self.assertIn(b'expires_after[seconds]"\r\n\r\n3600',self.uploaded[0])
        self.assertIn(b'user_data',self.uploaded[0])
        self.assertIn(VIDEO,self.uploaded[0])
        self.assertEqual(self.removed,["/v1/files/"+FILE])
        self.assertEqual(self.parts()[-1],dict(type="input_video_reference",execution="server",file_id=FILE))
        self.assertEqual(self.sent[0]["tools"],[dict(type="video_read",execution="server")])
        self.assertFalse(self.sent[0]["store"])
        record=self.media()["analysis"][0]
        self.assertEqual(record["samples"],[dict(frames=[1,2.5],count=2,audio_start=.25)])
        self.assertEqual(record["cleanup"],"removed")
        self.assertNotIn(FILE,json.dumps(record))
        self.assertEqual((self.costs()["calls"],self.costs()["input_tokens"]),(1,125))

    def test_default_still_only(self):
        self.submit(opt=False)
        self.assertEqual(self.ask()["state"],"answered")
        self.assertEqual([p["type"] for p in self.parts()],["input_text","input_text","input_image"])
        self.assertNotIn("analysis",self.media())
        self.assertFalse(self.uploaded)

    def test_audio_is_inline_only(self):
        self.submit(mime="audio/wav")
        self.assertEqual(self.ask()["state"],"answered")
        part=self.parts()[-1]
        self.assertEqual(part["type"],"input_audio")
        self.assertEqual(b64decode(part["audio_url"].split(",",1)[1]),AUDIO)
        self.assertEqual(self.media()["analysis"][0]["state"],"audio_sent")
        self.assertFalse(self.uploaded or self.removed)
        self.assertEqual(len(self.sent),1)

    def test_audio_stays_private_by_default(self):
        self.submit(opt=False,mime="audio/wav")
        self.assertEqual(self.ask()["state"],"answered")
        self.assertEqual([p["type"] for p in self.parts()],["input_text","input_text"])
        self.assertNotIn("analysis",self.media())

    def test_missing_frames_diagnostics_and_deletion_uncertain(self):
        self.submit()
        self.calls=items("private provider diagnostic")
        self.fail_delete=True
        self.assertEqual(self.ask()["state"],"answered")
        record=self.media()["analysis"][0]
        self.assertEqual(record["cleanup"],"expiry_requested")
        self.assertEqual((record["state"],record["samples"],record["gaps"]),("unknown",[],1))
        self.assertNotIn("diagnostic",str(record))
        self.assertEqual(len(self.sent),1)

    def test_drop_during_upload(self):
        self.submit()
        self.after_upload=lambda:self.files.files.clear()
        self.ask()
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,0,1))
        self.assertEqual(self.costs()["calls"],0)

    def test_stop_while_uploading(self):
        self.start()
        self.submit()
        self.after_upload=lambda:self.act("stop")
        self.ask()
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,0,1))
        self.assertEqual(self.costs()["calls"],0)

    def test_timeout_upload_not_repeated(self):
        self.submit()
        self.fail_upload=True
        self.ask()
        self.ask()
        self.assertEqual((len(self.uploaded),len(self.sent)),(1,0))
        self.assertEqual(self.costs()["calls"],0)
        self.assertEqual(self.media()["analysis"][0]["state"],"unconfirmed")

    def test_timeout_inference_cleanup_and_no_repost(self):
        self.submit()
        self.fail_inference=True
        self.ask()
        self.ask()
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,1,1))
        self.assertEqual(self.costs()["calls"],1)
        self.assertEqual(self.media()["analysis"][0]["state"],"unconfirmed")

    def test_worker_private_once(self):
        self.start()
        self.submit()
        self.assertTrue(self.ask())
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,1,1))
        self.assertEqual(self.media()["analysis"][0]["state"],"sampled")
        self.assertEqual(self.costs()["calls"],1)
        with self.files.org_database() as db:
            self.assertFalse(clips.pending(db,"coordinator",[self.file_id]))
            self.assertEqual(db.execute("SELECT status FROM org_turns").fetchone()[0],"completed")

    def test_worker_group_current_recipients(self):
        self.start()
        self.act("create_group",title="Lesson",members=["coordinator","engineering"],teams=[])
        self.submit(group=1)
        self.assertTrue(self.ask())
        self.assertEqual((len(self.uploaded),len(self.sent)),(1,1))
        rows=self.media()["analysis"]
        with self.files.org_database() as db:
            self.assertFalse(clips.pending(db,"marketing",[self.file_id]))
            actor,status=db.execute("SELECT member_id,status FROM org_turns").fetchone()
        self.assertEqual({r["actor"] for r in rows},{"coordinator","engineering"})
        self.assertEqual([r["actor"] for r in rows if r["state"]=="sampled"],[actor])
        self.assertEqual(status,"completed")

    def test_group_changed_after_upload_has_no_paid_send(self):
        self.start()
        self.act("create_group",title="Lesson",members=["coordinator","engineering"],teams=[])
        self.submit(group=1)
        self.after_upload=lambda:self.act("add_group",group_id=1,revision=1,members=["marketing"],teams=[])
        self.ask()
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,0,1))
        self.assertEqual(self.costs()["calls"],0)
        with self.files.org_database() as db:
            self.assertFalse(clips.pending(db,"marketing",[self.file_id]))

    def test_private_removal_in_flight_charges_but_suppresses_answer(self):
        self.submit()
        self.after_send=lambda:self.files.files.clear()
        self.assertNotEqual(self.ask()["state"],"answered")
        self.assertEqual(self.costs()["calls"],1)
        with self.files.org_database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())

    def test_worker_removal_in_flight_does_not_commit_or_replay(self):
        self.start()
        self.submit()
        self.after_send=lambda:self.files.files.clear()
        self.assertTrue(self.ask())
        self.assertEqual(self.costs()["calls"],1)
        with self.files.org_database() as db:
            self.assertEqual(db.execute("SELECT status FROM org_turns").fetchone()[0],"interrupted")
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertFalse(clips.pending(db,"coordinator",[self.file_id]))

    def test_late_or_changed_consent_never_sends_original(self):
        self.submit()
        self.now+=clips.TTL
        self.assertEqual(self.ask()["state"],"answered")
        self.assertFalse(self.uploaded)
        self.assertEqual(self.media()["analysis"][0]["state"],"expired")

    def test_route_changed_never_sends_original(self):
        self.submit()
        self.revision+=1
        self.assertEqual(self.ask()["state"],"answered")
        self.assertFalse(self.uploaded)
        self.assertNotIn("video_read",json.dumps(self.sent))
        self.assertFalse(any(p["type"]=="input_image" for p in self.parts()))
        row=self.media()["analysis"][0]
        self.assertEqual(row["state"],"unavailable")
        self.assertIn("route changed",row["reason"])

    def alternate(self,mime,*,queued=False):
        self.enable_alternate()
        if not queued:
            self.select_alternate()
        self.submit(mime=mime)
        self.assertEqual(self.media()["analysis"][0]["state"],"pending" if queued else "unavailable")
        if queued:
            self.select_alternate()
        self.assertTrue(self.ask())
        self.assertFalse(self.uploaded or self.removed)
        self.assertEqual(self.sent[-1]["model"],"test-alternate")
        self.assertEqual({p["type"] for p in self.parts()},{"input_text"})
        self.assertIn("unavailable",str(self.parts()))
        row=self.media()["analysis"][0]
        self.assertEqual(row["state"],"unavailable")
        self.assertIn("test-alternate",row["reason"])
        with self.files.org_database() as db:
            self.assertFalse(clips.pending(db,"coordinator",[self.file_id]))
            self.assertEqual(tuple(db.execute("SELECT status,charged FROM org_turns").fetchone()),("completed",1))

    def test_effective_model_audio_at_consent(self):
        self.alternate("audio/wav")

    def test_effective_model_video_at_consent(self):
        self.alternate("video/mp4")

    def test_effective_model_video_queued_change(self):
        self.alternate("video/mp4",queued=True)

    def test_effective_model_audio_queued_change(self):
        self.alternate("audio/wav",queued=True)

    def test_group_per_recipient_media_and_receipts(self):
        self.enable_alternate()
        self.select_alternate()
        self.act("create_group",title="Lesson",members=["coordinator","engineering"],teams=[])
        self.submit(group=1)
        statuses=lambda:{r["actor"]:r["state"] for r in self.media()["analysis"]}
        self.assertEqual(statuses(),{"coordinator":"unavailable","engineering":"pending"})
        for _ in range(2):
            self.now+=6
            self.assertTrue(self.ask())
        self.assertEqual(statuses(),{"coordinator":"unavailable","engineering":"sampled"})
        self.assertEqual(len(self.uploaded),1)
        self.assertEqual({r["model"] for r in self.sent},{MODEL,"test-alternate"})
        blocked=next(r for r in self.sent if r["model"]=="test-alternate")
        for key in ("input_image","input_video_reference","video_read"):
            self.assertNotIn(key,json.dumps(blocked))

    def test_different_provider_with_same_model_name_does_not_inherit_consent(self):
        self.start()
        with patch.object(clips,"_route",return_value=("alternative",MODEL,"opaque")):
            self.submit()
        # Even if the recipient returns to OpenAI before the queue runs.
        self.assertTrue(self.ask())
        self.assertFalse(self.uploaded)
        self.assertEqual({p["type"] for p in self.parts()},{"input_text"})
        self.assertIn("alternative",self.media()["analysis"][0]["reason"])

    def test_route_pin_changed_same_model_with_original_queued(self):
        self.start()
        with patch.object(clips,"_route",return_value=("openai",MODEL,"earlier-revision")):
            self.submit(mime="audio/wav")
        self.assertTrue(self.ask())
        self.assertEqual({p["type"] for p in self.parts()},{"input_text"})
        self.assertEqual(self.media()["analysis"][0]["state"],"unavailable")

    @unittest.skipUnless(hasattr(org_routes,"effective"),"Requires the primary route catalog.")
    def test_authorized_text_primary_does_not_inherit_group_recording(self):
        from tests.test_cloud_infer import END
        self.live=True
        requests=[]
        def send(**kwargs):
            requests.append(kwargs)
            answer=dict(END,report="The recording is unavailable.")
            if "group_reply" in kwargs["schema"]["properties"]:
                answer["group_reply"]=answer["report"]
            return json.dumps(answer),dict(input_tokens=47,output_tokens=32)
        # Same model spelling and an approved primary, with no elevated recording permission.
        route=org_routes.Route("lab",MODEL,actors=("coordinator",),private=True,primary=True,initial=True)
        self.swarm.org_routes=(route,)
        self.swarm.org_deployment="demo"
        self.swarm.org_inference_adapters={"lab":org_routes.Adapter("v1",lambda *args:True,send,primary=send)}
        with self.files.org_database() as db:
            revision=org_routes.settings(db,self.swarm)["revision"]
        self.act("start",budget=96,inference_routes=dict(revision=revision,routes=[route.id]))
        self.act("create_group",title="Lesson",members=["coordinator","engineering"],teams=[])
        self.submit(mime="audio/wav",group=1)
        for _ in range(2):
            self.now+=6
            self.assertTrue(self.ask())
        self.assertEqual(len(requests),1)
        self.assertIn("unavailable to you",requests[0]["instructions"])
        self.assertNotIn("input_audio",json.dumps(requests))
        self.assertEqual(len(self.sent),1)
        self.assertEqual(b64decode(self.parts()[-1]["audio_url"].split(",",1)[1]),AUDIO)
        self.assertEqual({r["actor"]:r["state"] for r in self.media()["analysis"]},
                         {"coordinator":"unavailable","engineering":"audio_sent"})
        with self.files.org_database() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT status FROM org_turns")],["completed"]*2)

    def test_older_request_without_recipient_pin_requires_fresh_permission(self):
        self.start()
        self.submit()
        with self.files.org_database(write=True) as db:
            db.execute("ALTER TABLE org_clip_access DROP COLUMN route_pin")
        self.assertEqual(self.media()["analysis"][0]["state"],"unavailable")
        self.assertTrue(self.ask())
        self.assertFalse(self.uploaded)
        self.assertEqual({p["type"] for p in self.parts()},{"input_text"})
        self.submit(attachment="562228a1-18cf-4bbb-bc45-07a8b7bbb424")
        self.now+=6
        self.assertTrue(self.ask())
        self.assertEqual(self.media()["analysis"][0]["state"],"sampled")

    def test_unknown_model_cannot_select_extra_spend(self):
        self.swarm.org_api_model="gpt-6.3-sol"
        self.assertRaises(ValueError,self.submit)
        self.assertFalse(self.sent or self.uploaded)

    def test_audio_magic_and_legacy_mime_limits(self):
        self.assertTrue(cloud_media._valid("audio/wav",AUDIO))
        self.assertTrue(cloud_media._valid("video/mp4",VIDEO))
        self.assertFalse(cloud_media._valid("audio/wav",VIDEO))
        self.assertFalse(cloud_media._valid("text/plain",AUDIO))
        self.submit()
        self.files.files[self.file_id].data=b"x"*(clips.LIMIT+1)
        self.ask()
        self.assertFalse(self.sent or self.uploaded)

    def test_multiple_selected_clips_wait_for_distinct_turns(self):
        self.start()
        self.submit()
        a=self.file_id
        self.submit()
        b=self.file_id
        rows=[dict(id=x,sender="owner") for x in (a,b)]
        with self.files.org_database() as db:
            first=cloud_media.window(self.files,db,"coordinator")
            self.assertEqual(first(rows),rows[:1])
            self.assertEqual(first(rows[1:]),[])
            self.assertEqual(cloud_media.window(self.files,db,"coordinator")(rows[1:]),rows[1:])

    def test_markers_are_observed_not_requested(self):
        _,rec=clips.coverage(items(dict(frames=[dict(timestamp_seconds=-1),dict(timestamp_seconds=2),
                                        dict(timestamp_seconds=10.1)],audio=None)),FILE)
        self.assertEqual(rec["gaps"],1)
        self.assertEqual(rec["samples"],[dict(frames=[2],count=1,audio_start=None)])
        _,rec=clips.coverage(items(dict(audio=dict(start_seconds=0))),FILE)
        self.assertEqual(rec["gaps"],1)
        self.assertEqual(rec["samples"],[dict(frames=[],count=0,audio_start=0)])
        _,rec=clips.coverage(items(None)[:1],FILE)
        self.assertEqual((rec["state"],rec["gaps"]),("unknown",1))
        self.assertRaises(ValueError,clips.coverage,items(None,identifier="file-other"),FILE)

    def test_failed_worker_upload_waits_for_owner_without_global_hold(self):
        self.start()
        self.submit()
        self.fail_upload=True
        self.assertTrue(self.ask())
        with self.files.org_database() as db:
            self.assertEqual(org_runtime.org_dispatch.blocked(db),{"coordinator"})
            self.assertEqual(org_runtime.org_dispatch.held(db,self.now)[0]["member_id"],"coordinator")
            self.assertEqual(store.settings(db)["failures"],0)
            self.assertLessEqual(store.settings(db)["next_at"],self.now)
            self.assertEqual(db.execute("SELECT result FROM org_turns").fetchone()[0],clips.ERROR)
        self.assertEqual((len(self.uploaded),len(self.sent),self.costs()["calls"]),(1,0,0))
        self.act("stop")
        self.start()
        self.now+=1800
        with self.files.org_database() as db:
            self.assertEqual(org_runtime.org_dispatch.blocked(db),{"coordinator"})

    def test_failed_worker_validation_holds_one_paid_analysis(self):
        self.start()
        self.submit()
        self.calls=items(None,identifier="file-wrong")
        self.assertTrue(self.ask())
        with self.files.org_database() as db:
            self.assertEqual(org_runtime.org_dispatch.blocked(db),{"coordinator"})
        self.assertEqual(self.costs()["calls"],1)
        self.assertEqual((len(self.uploaded),len(self.sent),len(self.removed)),(1,1,1))
        self.assertEqual(self.media()["analysis"][0]["state"],"unconfirmed")

    def test_multiple_reads_sort_by_observed_time_and_metadata(self):
        evidence=items(dict(frames=[dict(timestamp_seconds=5)],audio=dict(start_seconds=4)))
        evidence+= [dict(it,call_id="earlier") for it in items(
                  dict(frames=[dict(timestamp_seconds=1)],audio=dict(start_seconds=2)))]
        evidence[0].pop("execution")
        evidence[:0]=[
            dict(type="video_metadata_call",call_id="meta",execution="server",file_id=FILE),
            dict(type="video_metadata_call_output",call_id="meta",execution="server",
                 output=dict(duration_seconds=10,has_audio=True,width=640,height=480))]
        keep,record=clips.coverage(evidence,FILE)
        self.assertFalse(keep)
        self.assertEqual([s["audio_start"] for s in record["samples"]],[2,4])
        self.assertEqual((record["duration"],record["has_audio"],record["gaps"]),(10,True,0))
        evidence[0]["execution"]="client"
        self.assertRaises(ValueError,clips.coverage,evidence,FILE)

    def test_filtered_and_hidden_messages_expose_no_receipts(self):
        self.submit()
        self.ask()
        rows=[dict(id=self.file_id,held=True)]
        with self.files.org_database() as db:
            cloud_media.describe(self.files,rows,db=db)
        self.assertNotIn("media",rows[0])

    def test_provider_id_cannot_be_saved_in_member_reply(self):
        self.submit()
        def echo(value,reply=response):
            value["answer"]="Your asset "+FILE
            return reply(value)
        with patch(__name__+".response",side_effect=echo):
            self.assertNotEqual(self.ask()["state"],"answered")
        with self.files.org_database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertFalse(any(FILE in line for line in db.iterdump()))
        self.assertEqual(self.costs()["input_tokens"],125)
        self.assertEqual(self.costs()["calls"],1)
