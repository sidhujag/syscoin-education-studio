"""Actual signed worker and browser attachment transfer; no provider calls."""
from base64 import b64encode,b64decode
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4
from unittest import TestCase
from unittest.mock import Mock,patch

from studio import agent_arrival as wire, client_files, cloud, cloud_media, org_store
from tests.test_agent_chat import Scenarios
from fastapi.testclient import TestClient

ORIGIN="https://studio.example.invalid"


class Documents(TestCase):
    setUp=Scenarios.setUp
    contact=Scenarios.contact
    create=Scenarios.create
    invite=Scenarios.invite
    join=Scenarios.join

    def _owner(self):
        p=self.team
        service=self.owner_service=cloud.Service.__new__(cloud.Service)
        service.swarm=SimpleNamespace(db_path=p.path)
        service.config=SimpleNamespace(origin=ORIGIN,alias="",deployment="offline",model="")
        service.pool=p.path.pool
        user=SimpleNamespace(role="owner",email="owner@example.invalid",expires_at=p.now+900)
        service.identity=Mock()
        service.identity.validate.return_value=user
        service.identity.confirm_owner_commit.return_value=True
        # All browser and organization handlers share the same lawful fixture clock.
        self.enterContext(patch("time.time",side_effect=lambda:p.now))
        self.http=self.enterContext(TestClient(cloud.routes(service),base_url=ORIGIN))
        self.owner_headers={"Origin":ORIGIN,"X-Studio-Request":"1","Cookie":cloud.SESSION+"="+"a"*43}
        return self.http

    def _send_owner(self,op,data):
        r=self.http.post("/api/studio?op="+op,json=data,headers=self.owner_headers)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def _body(self,raw,filename="Plan.txt",mime="text/plain",key=None):
        return dict(id=key or str(uuid4()),part=0,data=b64encode(raw[:client_files.CHUNK]).decode(),
                    filename=filename,mime=mime,size=len(raw),sha256=sha256(raw).hexdigest())

    def test_signed_multi_chunk_exact_retry_and_direct_current_audience(self):
        raw=b"\x00\xff"+b"actual inert bytes "*20000
        key=str(uuid4())
        self.assertEqual(self.ada.files.upload("Build.bin","application/octet-stream",raw,id=key),key)
        self.assertEqual(self.ada.files.upload("Build.bin","application/octet-stream",raw,id=key),key)
        with self.assertRaises(ValueError):
            self.cam.files.upload("Build.bin","application/octet-stream",raw,id=key)
        with self.assertRaises(ValueError):
            self.cam.post(self.ids["Dan"],"Stolen.",operation="wrong-owner",files=[key])
        data=dict(operation="file-direct",files=[key])
        event=self.ada.post(self.ids["Bob"],"Build output.",**data)["result"]["event"]
        self.assertEqual(self.ada.post(self.ids["Bob"],"Build output.",**data)["result"]["event"],event)
        descriptor,=self.bob.files.list(event)
        self.assertEqual(descriptor,dict(slot=0,filename="Build.bin",mime="application/octet-stream",
                                         size=len(raw),sha256=sha256(raw).hexdigest()))
        self.assertEqual(self.bob.files.download(event,descriptor),raw)
        self.assertEqual(self.ada.files.download(event,descriptor),raw)
        with self.assertRaises(ValueError):
            self.cam.files.read(event,descriptor,0)
        page=self.bob.events(after=0)["events"]
        entry=next(x for x in page if x["id"]==event)
        self.assertEqual(entry["files"],[descriptor])
        self.assertEqual(entry["text"],"Build output.")
        self.assertNotIn("data",entry["files"][0])
        with self.team.path.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_media WHERE event_id=%s",(event,)).fetchone()[0],1)
            cloud_media.remove(pg,dict(id=key,event_id=event,confirm=True))
        self.assertEqual(self.bob.files.list(event),[])
        with self.assertRaises(ValueError):
            self.bob.files.read(event,descriptor,0)

    def test_owner_document_slots_survive_removal_of_an_earlier_file(self):
        keys=[self.ada.files.upload("Plan.txt","text/plain",b"same content") for _ in range(2)]
        event=self.ada.post(self.ids["Bob"],"Two copies.",operation="file-slots",files=keys)["result"]["event"]
        pool=self.team.path.pool
        def owner_files():
            item=dict(id=event)
            cloud_media.describe(pool,[item])
            return item["media"]
        first,second=self.bob.files.list(event)
        self.assertEqual((first["slot"],second["slot"]),(0,1))
        self.assertEqual(owner_files(),[dict(first,id=keys[0]),dict(second,id=keys[1])])
        with pool.connection() as pg:
            cloud_media.remove(pg,dict(id=keys[0],event_id=event,confirm=True))
        self.assertEqual(owner_files(),[dict(second,id=keys[1])])
        self.assertEqual(self.bob.files.list(event),[second])

    def test_group_file_current_stay_and_reply(self):
        room=self.create()
        self.join(room,self.ada,self.bob,"bob")
        raw=b"team guide"
        key=self.ada.files.upload("Guide.txt","text/plain",raw)
        event=self.ada.chat.post(self.ada.chat.get(room),"Shared guide.",operation="post-doc",
                                 files=[key],mentions=[self.ids["Bob"]])["event_id"]
        entry=next(x for x in self.bob.inbox()["result"]["messages"] if x["id"]==event)
        descriptor,=entry["files"]
        self.assertEqual(self.bob.files.download(event,descriptor),raw)
        response=self.bob.files.upload("Response.txt","text/plain",b"checked")
        sent=self.bob.reply(event,"Checked.",source=entry["source"],files=[response])["result"]["event"]
        shared,=self.ada.files.list(sent)
        self.assertEqual(self.ada.files.download(sent,shared),b"checked")
        self.assertRaises(ValueError,self.cam.files.list,event)
        self.join(room,self.ada,self.cam,"late-cam")
        self.assertRaises(ValueError,self.cam.files.read,event,descriptor,0)
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave-file-room")
        self.assertRaises(ValueError,self.bob.files.read,event,descriptor,0)

    def test_owner_browser_document_without_preview_and_signed_reply(self):
        self._owner()
        raw=("exact Unicode file\n"+"内容\n"*90000).encode()
        data=self._body(raw)
        key=data["id"]
        self._send_owner("upload",data)
        for i,offset in enumerate(range(client_files.CHUNK,len(raw),client_files.CHUNK),1):
            self._send_owner("upload",dict(id=key,part=i,data=b64encode(raw[offset:offset+client_files.CHUNK]).decode()))
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        event=self._send_owner("message",dict(member_id=self.ids["Bob"],body="Please read the file.",
                       version=version,request_id="owner-document",media=[key]))["event_id"]
        msg=next(m for m in self.bob.inbox()["result"]["messages"] if m["id"]==event)
        descriptor,=msg["files"]
        self.assertNotIn("media",msg)
        self.assertEqual(self.bob.files.download(event,descriptor),raw)
        self.assertRaises(ValueError,self.cam.files.read,event,descriptor,0)
        answer=self.bob.files.upload("Answer.txt","text/plain",b"done")
        with self.assertRaises(ValueError):
            self.bob.reply(event," ",source=msg["source"],files=[answer])
        with self.team.db() as db:
            self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(answer,)).fetchone()[0])
        sent=self.bob.reply(event,"Done.",source=msg["source"],files=[answer])["result"]["event"]
        res=self._send_owner("media",dict(id=answer,event_id=sent,part=0))
        self.assertEqual(b64decode(res["data"]),b"done")

    def test_full_digest_must_match_before_any_message_commits(self):
        raw=b"not the advertised checksum"
        self._owner()
        data=self._body(raw)
        data["sha256"]="0"*64
        self._send_owner("upload",data)
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
            before=db.execute("SELECT count(*) FROM org_events").fetchone()[0]
        r=self.http.post("/api/studio?op=message",json=dict(member_id=self.ids["Bob"],body="Cannot commit.",
                version=version,request_id="bad-hash",media=[data["id"]]),headers=self.owner_headers)
        self.assertNotEqual(r.status_code,200,r.text)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],before)
            self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(data["id"],)).fetchone()[0])

    def test_dedicated_signed_endpoint_keeps_ordinary_envelope(self):
        http=self._owner()
        raw=b"x"*client_files.CHUNK
        data=dict(self._body(raw),action="upload")
        request=wire._request(self.ada,"files",data,"")
        self.assertGreater(len(wire._packet(request,wire._FILE_PACKET)),wire._REQUEST)
        ordinary=http.post("/api/studio?op=arrival",json=request)
        self.assertEqual(ordinary.status_code,413)
        result=http.post("/api/studio?op=arrival-file",json=request)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(wire._verify(request["workspace"],b"reply",result.json(),limit=wire._FILE_PACKET)["result"],{"ok":True})
        plain=wire._request(self.ada,"status",{},"")
        self.assertEqual(http.post("/api/studio?op=arrival-file",json=plain).status_code,400)

    def test_human_channel_read_and_upload_share_only_current_stay(self):
        from studio import org_people
        room=self.create()
        self.join(room,self.ada,self.bob,"human-room")
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            actor=org_people.change(db,self.team.now,dict(action="add",group_id=room,revision=rev,
                         email="reader@example.invalid",name="Reader"),owner="owner@example.invalid")["id"]
        self._owner()
        user=SimpleNamespace(role="participant",email=actor,expires_at=self.team.now+900)
        # The existing cookie route resolves this exact admitted participant.
        self.owner_service.identity.validate.return_value=user
        self.owner_service.identity.confirm_current_commit.return_value=True
        raw=b"human attachment"
        data=self._body(raw)
        self._send_owner("channel-upload",dict(data,group_id=room))
        event=self._send_owner("channel-post",dict(group_id=room,revision=self.ada.chat.get(room)["revision"],
                  request_id="human-doc",body="Shared from this channel.",files=[data["id"]]))["event_id"]
        descriptor,=self.ada.files.list(event)
        self.assertEqual(self.ada.files.download(event,descriptor),raw)
        result=self._send_owner("channel-file",dict(group_id=room,event=event,slot=0,part=0,sha256=descriptor["sha256"]))
        self.assertEqual(b64decode(result["data"]),raw)
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_people.change(db,self.team.now,dict(action="remove",group_id=room,revision=rev,id=actor),
                              owner="owner@example.invalid")
        r=self.http.post("/api/studio?op=channel-file",json=dict(group_id=room,event=event,slot=0,part=0,
                               sha256=descriptor["sha256"]),headers=self.owner_headers)
        self.assertNotEqual(r.status_code,200)

    def test_newer_placement_cannot_reuse_old_signed_staging_authority(self):
        raw=b"placement-specific bytes"
        key=self.ada.files.upload("Before.txt","text/plain",raw)
        event=self.ada.post(self.ids["Bob"],"Before change.",operation="old-placement-source",files=[key])["result"]["event"]
        descriptor,=self.bob.files.list(event)
        self.assertEqual(self.bob.files.download(event,descriptor),raw)
        # Existing current-placement fixtures deliberately keep an older
        # placed row to prove that a newer non-placed row is not filtered away.
        with self.team.db() as db:
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'newer-nonplaced-file-fixture','left',%s,'newer-file-reference','fixture',0)""",
                (self.team.batch,self.ids["Bob"]))
        self.assertRaises(ValueError,self.bob.files.read,event,descriptor,0)
        staged=str(uuid4())
        self.assertRaises(ValueError,self.bob.files.upload,"After.txt","text/plain",raw,id=staged)
        with self.team.path.pool.connection() as pg:
            self.assertFalse(pg.execute("SELECT 1 FROM studio_media WHERE id=%s",(staged,)).fetchone())

    def test_original_file_remains_historical_on_visible_correction_until_removed(self):
        from studio import agent_mail_context, agent_observation_turn, agent_recall
        raw=b"Private bytes never ambient."
        room=self.create()
        self.join(room,self.ada,self.bob,"correct-doc-bob")
        key=self.ada.files.upload("History.txt","text/plain",raw)
        view=self.ada.chat.get(room)
        event=self.ada.chat.post(view,"Earlier shared note.",operation="old-note",files=[key],
                                 mentions=[self.ids["Bob"]])["event_id"]
        msg=next(x for x in self.bob.inbox()["result"]["messages"] if x["id"]==event)
        descriptor,=msg["files"]
        refs=dict(event=event,files=[descriptor])
        self.assertEqual(agent_mail_context._question(msg)["shared_files"],refs)
        page=self.bob.events(after=0)["events"]
        original=next(x for x in page if x["id"]==event)
        body=agent_observation_turn._body(original)
        self.assertEqual(body["files"],refs)
        rendered=agent_recall.observation_text(dict(body=body))
        self.assertIn(str(event),rendered)
        self.assertIn(descriptor["sha256"],rendered)
        self.assertNotIn(raw.decode(),rendered)
        replacement=self.ada.chat.post(self.ada.chat.get(room),"Corrected shared note.",
                           operation="correct-note",supersedes=event)["event_id"]
        page=self.bob.events(after=0)["events"]
        historical=next(x for x in page if x["id"]==event)
        self.assertEqual(historical["superseded_by"],replacement)
        self.assertEqual(historical["files"],[descriptor])
        self.assertEqual(self.bob.files.download(event,descriptor),raw)
        with self.team.path.pool.connection() as pg:
            cloud_media.remove(pg,dict(id=key,event_id=event,confirm=True))
        self.assertRaises(ValueError,self.bob.files.read,event,descriptor,0)
        page=self.bob.events(after=0)["events"]
        self.assertEqual(next(x for x in page if x["id"]==event)["files"],[])

    def test_generated_document_caption_is_not_an_authored_group_tag(self):
        from studio import org_people
        room=self.create()
        self.join(room,self.ada,self.bob,"file-caption-tags")
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            actor=org_people.change(db,self.team.now,dict(action="add",group_id=room,revision=rev,
                       email="caption-reader@example.invalid",name="Caption Reader"),owner="owner@example.invalid")["id"]
        self._owner()
        owner=self.owner_service.identity.validate.return_value
        revision=self.ada.chat.get(room)["revision"]
        caption="File attached."
        def owner_post(request,**extra):
            with self.team.db() as db:
                version=org_store.settings(db)["version"]
            return self._send_owner("group-message",dict(group_id=room,revision=revision,version=version,
                        request_id=request,body=caption,**extra))
        generic=owner_post("caption-generic-owner")
        self.assertEqual(len(generic["responders"]),1)
        owner_doc=self._body(b"owner document","@Ada.txt")
        self._send_owner("upload",owner_doc)
        actual=owner_post("caption-actual-owner",media=[owner_doc["id"]])
        # Owner messages retain normal single recipient selection; the filename
        # cannot change it to a textual tag.
        self.assertEqual(actual["responders"],generic["responders"])
        descriptor,=self.bob.files.list(actual["event_id"])
        self.assertEqual(descriptor["filename"],"@Ada.txt")
        self.assertEqual(self.bob.files.download(actual["event_id"],descriptor),b"owner document")
        participant=SimpleNamespace(role="participant",email=actor,expires_at=self.team.now+900)
        self.owner_service.identity.validate.return_value=participant
        self.owner_service.identity.confirm_current_commit.return_value=True
        def upload(name):
            data=self._body(b"participant document",name)
            self._send_owner("channel-upload",dict(data,group_id=room))
            return data
        def fields(request,body,doc,**extra):
            return dict(group_id=room,revision=revision,request_id=request,body=body,files=[doc["id"]],**extra)
        def reject(data):
            r=self.http.post("/api/studio?op=channel-post",json=data,headers=self.owner_headers)
            self.assertNotEqual(r.status_code,200,r.text)
            with self.team.db() as db:
                self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(data["files"][0],)).fetchone()[0])
        unknown=upload("@report.txt")
        reject(fields("caption-old-unknown","@report.txt",unknown))
        reject(fields("caption-empty-body","",unknown))
        reject(fields("caption-empty-targets",caption,unknown,mentions=[]))
        safe=self._send_owner("channel-post",fields("caption-safe-unknown",caption,unknown))
        self.assertEqual(safe["responders"],[])
        exact,=self.ada.files.list(safe["event_id"])
        self.assertEqual(exact["filename"],"@report.txt")
        self.assertEqual(self.ada.files.download(safe["event_id"],exact),b"participant document")
        authored=upload("@Ada.txt")
        old=self._send_owner("channel-post",fields("caption-old-authored","@Ada.txt",authored))
        self.assertEqual(old["responders"],[self.ids["Ada"]])
        named=upload("@Ada.txt")
        passive=self._send_owner("channel-post",fields("caption-passive-named",caption,named))
        self.assertEqual(passive["responders"],[])
        chosen=upload("@Ada.txt")
        explicit=self._send_owner("channel-post",fields("caption-explicit","@Bob please review this.",chosen,
                                                        mentions=[self.ids["Bob"]]))
        self.assertEqual(explicit["responders"],[self.ids["Bob"]])
        key=self.ada.files.upload("@Bob.txt","text/plain",b"signed passive document")
        signed=self.ada.chat.post(self.ada.chat.get(room),caption,operation="caption-signed-passive",files=[key])
        exact,=self.bob.files.list(signed["event_id"])
        self.assertEqual(exact["filename"],"@Bob.txt")
        self.assertEqual(self.bob.files.download(signed["event_id"],exact),b"signed passive document")
        with self.team.db() as db:
            for event in (safe["event_id"],passive["event_id"],signed["event_id"]):
                self.assertEqual(db.execute("SELECT count(*) FROM org_chat_routes WHERE event=%s",(event,)).fetchone()[0],0)
            for event,member in ((old["event_id"],self.ids["Ada"]),(explicit["event_id"],self.ids["Bob"])):
                self.assertEqual([r[0] for r in db.execute("SELECT member FROM org_chat_routes WHERE event=%s",(event,))],[member])

    def test_browser_document_thread_retries_and_current_projection(self):
        from studio import org_people
        room=self.create()
        self.join(room,self.ada,self.bob,"browser-doc-thread")
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            actor=org_people.change(db,self.team.now,dict(action="add",group_id=room,revision=rev,
                         email="thread-reader@example.invalid",name="Thread Reader"),owner="owner@example.invalid")["id"]
        root=self.ada.chat.post(self.ada.chat.get(room),"Thread root.",operation="browser-doc-root")["event_id"]
        self._owner()
        owner=self.owner_service.identity.validate.return_value
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        revision=self.ada.chat.get(room)["revision"]
        # The ordinary browser composer uses this exact first/continuation
        # upload and group-message reply envelope, without preview consent.
        raw=b"O"*(client_files.CHUNK+7)
        staged=self._body(raw,"owner-report.pdf","application/pdf")
        self._send_owner("upload",staged)
        continuation=dict(id=staged["id"],part=1,data=b64encode(raw[client_files.CHUNK:]).decode())
        self._send_owner("upload",continuation)
        self._send_owner("upload",continuation)
        owner_post=dict(group_id=room,revision=revision,version=version,request_id="owner-doc-thread",
                        body="File attached.",reply_to=root,media=[staged["id"]])
        owner_event=self._send_owner("group-message",owner_post)["event_id"]
        self.assertEqual(self._send_owner("group-message",owner_post)["event_id"],owner_event)
        owner_descriptor,=self.bob.files.list(owner_event)
        self.assertEqual(self.bob.files.download(owner_event,owner_descriptor),raw)
        # The participant composer uses the same chunk denomination but
        # binds both upload and post to the ordinary current channel stay.
        participant=SimpleNamespace(role="participant",email=actor,expires_at=self.team.now+900)
        self.owner_service.identity.validate.return_value=participant
        self.owner_service.identity.confirm_current_commit.return_value=True
        before=self.http.get("/api/studio",params=dict(op="channel-read",member="group:"+str(room),root=root),
                             headers=self.owner_headers)
        self.assertEqual(before.status_code,200,before.text)
        current=before.json()
        self.assertEqual(current["root"]["id"],root)
        self.assertEqual(current["group"]["revision"],revision)
        self.assertIn(owner_event,[item["id"] for item in current["items"]])
        response=b"P"*(client_files.CHUNK+11)
        uploaded=self._body(response,"participant-report.json","application/json")
        first=dict(uploaded,group_id=room)
        self._send_owner("channel-upload",first)
        self._send_owner("channel-upload",first)
        self._send_owner("channel-upload",dict(group_id=room,id=uploaded["id"],part=1,
                                              data=b64encode(response[client_files.CHUNK:]).decode()))
        posted=dict(group_id=room,revision=revision,request_id="participant-doc-thread",
                    body="File attached.",reply_to=root,files=[uploaded["id"]])
        participant_event=self._send_owner("channel-post",posted)["event_id"]
        self.assertEqual(self._send_owner("channel-post",posted)["event_id"],participant_event)
        page=self.http.get("/api/studio",params=dict(op="channel-read",member="group:"+str(room),root=root),
                           headers=self.owner_headers)
        self.assertEqual(page.status_code,200,page.text)
        view=page.json()
        self.assertEqual(view["root"]["id"],root)
        for event,document,content in ((owner_event,staged,raw),(participant_event,uploaded,response)):
            matches=[item for item in view["items"] if item["id"]==event]
            self.assertEqual(len(matches),1)
            self.assertEqual(matches[0]["body"],"File attached.")
            descriptor,=matches[0]["files"]
            self.assertEqual(descriptor,dict(slot=0,filename=document["filename"],mime=document["mime"],
                                             size=document["size"],sha256=document["sha256"]))
            self.assertNotIn("data",descriptor)
            received=[]
            for part in range(2):
                item=self._send_owner("channel-file",dict(group_id=room,event=event,slot=descriptor["slot"],
                                      part=part,sha256=descriptor["sha256"]))
                self.assertEqual({k:item[k] for k in ("event","part","file")},
                                 dict(event=event,part=part,file=descriptor))
                received.append(b64decode(item["data"]))
            self.assertEqual(b"".join(received),content)
        self.owner_service.identity.validate.return_value=owner
        received=[]
        for part in range(2):
            result=self._send_owner("media",dict(id=uploaded["id"],event_id=participant_event,part=part))
            received.append(b64decode(result["data"]))
        self.assertEqual(b"".join(received),response)
        with self.team.path.pool.connection() as pg:
            for key,event in ((staged["id"],owner_event),(uploaded["id"],participant_event)):
                self.assertEqual(pg.execute("SELECT event_id FROM studio_media WHERE id=%s",(key,)).fetchone()[0],event)
                self.assertEqual(pg.execute("SELECT count(*) FROM studio_media WHERE event_id=%s",(event,)).fetchone()[0],1)
