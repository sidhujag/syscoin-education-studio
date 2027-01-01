"""Reference worker chooses signed files in the normal conversation stream."""
from base64 import b64encode
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import json

from studio import agent_arrival_mail as mail, agent_files, agent_inference, agent_models, cloud_media
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_worker_mail import IndependentMail
from tests.test_agent_shared_documents import Documents, ORIGIN
from tests.native_work_fixture import actual_functions


class SharedWorker(TestCase):
    _owner=Documents._owner
    _send_owner=Documents._send_owner
    _body=Documents._body

    def test_current_model_selects_import_and_explicit_file_reply_without_ambient_bytes(self):
        self._roundtrip(memory=False)

    def test_current_model_file_reply_preserves_exact_existing_recall(self):
        self._roundtrip(memory=True)

    def _roundtrip(self,*,memory):
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        if memory:
            note=f.a.remember("PRIVATE_RECALL_CONTROL_NOT_FILE_CONTENT")
            f.a.memory(enabled=True,core=[note])
        self.team=f.p
        self._owner()
        raw=b"DOCUMENT_PRIVATE_BYTES_MARKER\nTest report."
        incoming=self._body(raw,"Evidence.txt")
        self._send_owner("upload",incoming)
        from studio import org_store
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        event=self._send_owner("message",dict(member_id=f.member,body="Check and send back this file.",version=version,
                     request_id="import-and-return",media=[incoming["id"]]))["event_id"]
        # The actual owner HTTP event must be within this worker placement's
        # chronological history, not a fixture with two conflicting clocks.
        with self.team.db() as db:
            created=db.execute("SELECT created_at FROM org_events WHERE id=%s",(event,)).fetchone()[0]
            placed=db.execute("SELECT placed FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()[0]
        self.assertEqual(created,self.team.now)
        self.assertGreaterEqual(created,placed)
        calls=[]
        def complete(route,prompt,**options):
            data=json.loads(prompt)
            self.assertNotIn(raw.decode(),prompt)
            self.assertNotIn(b64encode(raw).decode(),prompt)
            functions=actual_functions(options)
            self.assertIn("import_shared_file",functions)
            self.assertEqual(data["shared_files"]["event"],event)
            descriptor,=data["shared_files"]["files"]
            self.assertEqual(descriptor["sha256"],incoming["sha256"])
            calls.append(data)
            if len(calls)==1:
                self.assertNotIn("reply_file",functions)
                return agent_models.NativeTurn("",dict(id="read-file",name="import_shared_file",
                    arguments=dict(slot=0,sha256=descriptor["sha256"]))),(30,8)
            self.assertIn("reply_file",functions)
            local=data["local_history"]["imported_file"]
            self.assertEqual(local["bytes"],len(raw))
            self.assertEqual(local["sha256"],sha256(raw).hexdigest())
            return agent_models.NativeTurn("",dict(id="return-file",name="reply_file",
                arguments=dict(id=local["id"],sha256=local["sha256"],text="Here is the selected file."))),(30,8)
        with patch.object(agent_models,"complete",side_effect=complete) as provider:
            self.assertEqual(mail.idle(f.a,send,mail_tools=True),"ready")
            provider.assert_called_once()
            with f.a.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM actor_files").fetchone()[0],1)
            self.assertEqual(mail.idle(Agent(f.a.path),send,mail_tools=True),"completed")
            self.assertEqual(provider.call_count,2)
        delivered=[r["data"] for r in self.team.sent if r["action"]=="deliver"]
        sent,=delivered
        self.assertEqual(sent["event"],event)
        self.assertEqual(sent["body"],"Here is the selected file.")
        if memory:
            self.assertIn(event,sent["recall"])
            self.assertEqual(len(sent["recall_check"]),64)
            self.assertNotIn("PRIVATE_RECALL_CONTROL_NOT_FILE_CONTENT",json.dumps(sent))
        else:
            self.assertNotIn("recall",sent)
        key,=sent["files"]
        reply=f.history()[-1]
        self.assertEqual(reply["reply_to"],event)
        self.assertEqual(self._send_owner("media",dict(id=key,event_id=reply["id"],part=0))["data"],b64encode(raw).decode())
        local=calls[-1]["local_history"]["imported_file"]
        with f.a.store() as db:
            self.assertEqual(agent_files.read_bytes(db,f.a.actor,local["id"],local["sha256"],0,len(raw)),raw)
            exported=agent_inference.export_state(db,f.a.actor)
        self.assertNotIn(local["id"],json.dumps(exported))
        self.assertNotIn(raw.decode(),json.dumps(exported))

    def test_browser_large_text_and_json_import_are_searchable_without_ambient_bytes(self):
        from studio import agent_shared_files,client_files,org_store
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        self.team=f.p
        self._owner()
        from studio import agent_arrival
        agent_arrival.call(f.a,"status",{},send)
        prefix="unrelated prefix " * 25000
        texts=[("Pasted.txt","text/plain",(prefix+"\nFar passage Straße.").encode(),"strasse"),
               ("Pasted.json","application/json",json.dumps(dict(prefix=prefix,answer="Far JSON evidence"),ensure_ascii=False).encode(),"json evidence"),
               ("Opaque.txt","text/plain",b"\xffnot UTF-8",None)]
        for i,(name,mime,raw,needle) in enumerate(texts):
            data=self._body(raw,name,mime)
            self._send_owner("upload",data)
            for part,offset in enumerate(range(client_files.CHUNK,len(raw),client_files.CHUNK),1):
                self._send_owner("upload",dict(id=data["id"],part=part,data=b64encode(raw[offset:offset+client_files.CHUNK]).decode()))
            with self.team.db() as db:
                version=org_store.settings(db)["version"]
            event=self._send_owner("message",dict(member_id=f.member,body="Here is a selected file.",version=version,
                         request_id="search-import-"+str(i),media=[data["id"]]))["event_id"]
            imported=agent_shared_files.import_local(f.a,send,event,0,data["sha256"],operation="import-search-"+str(i))
            local=Agent(f.a.path)
            if needle is None:
                self.assertEqual(imported["encoding"],"binary")
                with self.assertRaises(ValueError):
                    local.file("search",id=imported["id"],sha256=imported["sha256"],text="UTF")
                continue
            self.assertEqual(imported["encoding"],"utf-8")
            page=local.file("search",id=imported["id"],sha256=imported["sha256"],text=needle)
            match,=page["matches"]
            expected="Straße" if i==0 else "JSON evidence"
            start=raw.index(expected.encode())
            self.assertGreater(start,client_files.CHUNK)
            self.assertEqual((match["offset"],match["end"],match["text"]),(start,start+len(expected.encode()),expected))
            self.assertNotIn(prefix[:300],json.dumps(page))
            self.assertEqual(raw[match["offset"]:match["end"]].decode(),expected)
            surrounding=local.file("read",id=imported["id"],sha256=imported["sha256"],offset=match["context_offset"])
            self.assertLessEqual(match["context_offset"],start)
            self.assertEqual(raw[surrounding["offset"]:surrounding["next_offset"]].decode(),surrounding["text"])
            self.assertIn(expected,surrounding["text"])

    def test_cohosted_signed_import_exact_search_and_withdrawal_boundary(self):
        from studio import agent_arrival,agent_shared_files,client_files,org_store
        f=setup_fixture(self,IndependentMail())
        send=f.place()  # Existing supported cohosted connection pins an empty origin.
        self.team=f.p
        self._owner()
        agent_arrival.call(f.a,"status",{},send)
        raw=("Long local source. "*17000+"\nDistant exact witness.").encode()
        data=self._body(raw,"Cohosted.txt")
        self._send_owner("upload",data)
        for part,offset in enumerate(range(client_files.CHUNK,len(raw),client_files.CHUNK),1):
            self._send_owner("upload",dict(id=data["id"],part=part,data=b64encode(raw[offset:offset+client_files.CHUNK]).decode()))
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        event=self._send_owner("message",dict(member_id=f.member,body="Read this document.",version=version,
                     request_id="cohosted-import",media=[data["id"]]))["event_id"]
        info=agent_shared_files.import_local(f.a,send,event,0,data["sha256"],operation="cohosted-import")
        self.assertEqual(info["encoding"],"utf-8")
        search=f.a.file("search",id=info["id"],sha256=info["sha256"],text="exact witness")
        hit,=search["matches"]
        self.assertGreater(hit["offset"],client_files.CHUNK)
        self.assertEqual(raw[hit["offset"]:hit["end"]].decode(),hit["text"])
        client=agent_shared_files.Client(f.a,send)
        desc,=client.list(event)
        with self.team.db() as db:
            cloud_media.remove(db,dict(id=data["id"],event_id=event,confirm=True))
        self.assertEqual(client.list(event),[])
        with self.assertRaises(ValueError):
            client.read(event,desc,1)
        with self.assertRaises(ValueError):
            agent_shared_files.import_local(f.a,send,event,0,data["sha256"],operation="new-import-withdrawn")
        # Explicitly imported bytes are already the actor's own authorized copy.
        # New shared reads fail, but that completed local read is not magically recalled.
        page=f.a.file("read",id=info["id"],sha256=info["sha256"],offset=hit["context_offset"])
        self.assertIn(hit["text"],page["text"])
        self.assertEqual(raw[page["offset"]:page["next_offset"]].decode(),page["text"])

    def test_external_import_rechecks_epoch_and_stage_rejects_wrong_origin_or_pause(self):
        from studio import agent_arrival,agent_shared_files,org_store
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        self.team=f.p
        self._owner()
        agent_arrival.call(f.a,"status",{},send)
        raw=b"Changed current permission."
        data=self._body(raw,"Current.txt")
        self._send_owner("upload",data)
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        event=self._send_owner("message",dict(member_id=f.member,body="Read the selected file.",version=version,
                     request_id="current-epoch-doc",media=[data["id"]]))["event_id"]
        reads=[]
        def change(request):
            reply=send(request)
            if request["action"]=="files" and request["data"]["action"]=="list":
                reads.append(request)
                if len(reads)==2:
                    f.a.pause()
                    f.a.resume()
            return reply
        change.studio_origin=ORIGIN
        with self.assertRaises(ValueError):
            agent_shared_files.import_local(f.a,change,event,0,data["sha256"],operation="retired-epoch")
        self.assertEqual(len(reads),2)
        with f.a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='actor_files'").fetchone())
        info=agent_shared_files.import_local(f.a,send,event,0,data["sha256"],operation="current-epoch")
        def wrong(packet): self.fail("Wrong origin dispatched a file.")
        wrong.studio_origin="https://wrong.example.invalid"
        with self.assertRaises(ValueError):
            agent_shared_files.stage_local(f.a,wrong,info["id"],info["sha256"])
        f.a.pause()
        with self.assertRaises(ValueError):
            agent_shared_files.stage_local(f.a,send,info["id"],info["sha256"])
        f.a.resume()
        with self.assertRaises(ValueError):
            agent_shared_files.stage_local(f.a,send,info["id"],info["sha256"],current=lambda db:False)
        key=agent_shared_files.stage_local(f.a,send,info["id"],info["sha256"])
        with self.team.db() as db:
            self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(key,)).fetchone()[0])

    def test_ordinary_group_can_answer_without_fetching_unselected_file(self):
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        self.team=f.p
        self._owner()
        room=f.owner("create_group",title="File group",members=["coordinator",f.member])["group_id"]
        data=self._body(b"not selected", "Group.txt")
        self._send_owner("upload",data)
        from studio import org_store
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
        event=self._send_owner("group-message",dict(group_id=room,revision=rev,version=version,
                   body="@Leo Grey please acknowledge the filename.",request_id="group-file-choose",media=[data["id"]]))["event_id"]
        def complete(route,prompt,**options):
            self.assertIn("import_shared_file",actual_functions(options))
            self.assertEqual(json.loads(prompt)["shared_files"]["event"],event)
            self.assertNotIn("not selected",prompt)
            return agent_models.NativeTurn("I see Group.txt."),(20,8)
        with patch.object(agent_models,"complete",side_effect=complete) as provider:
            self.assertEqual(mail.idle(f.a,send,mail_tools=True),"completed")
            provider.assert_called_once()
        self.assertFalse([r for r in self.team.sent if r["action"]=="files"])
        self.assertEqual(f.history(f"group:{room}")[-1]["reply_to"],event)

    def test_stale_existing_recall_cannot_commit_selected_attachment(self):
        from studio import agent_arrival as wire, agent_messages, agent_shared_files
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        wire.call(f.a,"status",{},send)
        prior=f.owner(body="Earlier exact source for the next answer.")["event_id"]
        first,=agent_messages.poll(f.a,send)["result"]["messages"]
        agent_messages.deliver(f.a,prior,"Earlier response.",send,source=first["source"])
        event=f.owner(body="Current question, attach the selected file.")["event_id"]
        msg=next(q for q in agent_messages.poll(f.a,send)["result"]["messages"] if q["id"]==event)
        select=dict(event=event,source=msg["source"],recall=[prior,event])
        proof=wire.call(f.a,"poll",select,send)["result"]
        self.assertEqual({item["id"] for item in proof["items"]},{prior,event})
        key=agent_shared_files.Client(f.a,send).upload("Output.txt","text/plain",b"Exact selected local bytes")
        f.owner(body="Earlier corrected source.",supersedes=prior)
        # The current source itself is still valid. Only the exact previously
        # checked history projection changed beneath the original recall pin.
        current=wire.call(f.a,"poll",dict(event=event,source=msg["source"]),send)["result"]
        self.assertEqual(next(q for q in current["messages"] if q["id"]==event)["source"],msg["source"])
        changed=wire.call(f.a,"poll",select,send)["result"]
        self.assertNotEqual(changed["check"],proof["check"])
        with self.assertRaises(ValueError):
            wire.call(f.a,"deliver",dict(select,recall_check=proof["check"],body="See selected file.",files=[key]),send)
        with f.p.db() as db:
            self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(key,)).fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE reply_to=%s",(event,)).fetchone())

    def test_imported_file_local_append_preserves_ordinary_continuation(self):
        self._evolution(memory=False,group=False,edits=1)

    def test_group_import_consecutive_edits_preserve_memory_and_continuation(self):
        self._evolution(memory=True,group=True,edits=2)

    def test_unrelated_local_edit_does_not_extend_import_receipt(self):
        self._evolution(memory=False,group=False,edits=1,negative="unrelated")

    def test_unrelated_edit_after_a_reply_owned_append_remains_stale(self):
        self._evolution(memory=False,group=False,edits=1,negative="unrelated_after")

    def test_missing_local_import_does_not_extend_receipt(self):
        self._evolution(memory=False,group=False,edits=1,negative="missing")

    def test_changed_private_bytes_do_not_extend_import_receipt(self):
        self._evolution(memory=False,group=False,edits=1,negative="tamper")

    def _evolution(self,*,memory,group,edits,negative=None):
        from studio import org_store
        from tests.test_agent_files import args
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        if memory:
            note=f.a.remember("PRIVATE_REVIEW_CONTEXT_NOT_FILE_CONTENT")
            f.a.memory(enabled=True,core=[note])
        else:
            f.a.memory(enabled=False)
        self.team=f.p
        self._owner()
        room=f.owner("create_group",title="Review group",members=["coordinator",f.member])["group_id"] if group else None
        raw=b"Original exact shared file."
        appended=" Private added review."
        incoming=self._body(raw,"Review.txt")
        self._send_owner("upload",incoming)
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        posting=dict(body="Add your review to this file and share the revised copy.",version=version,
                     request_id="import-append-return",media=[incoming["id"]])
        if group:
            posting.update(group_id=room,revision=1,body="@Leo Grey "+posting["body"])
        else:
            posting["member_id"]=f.member
        event=self._send_owner("group-message" if group else "message",posting)["event_id"]
        views=[]
        original=[]
        def complete(route,prompt,**options):
            packet=json.loads(prompt)
            functions=actual_functions(options)
            views.append(packet)
            self.assertNotIn(raw.decode(),prompt)
            self.assertNotIn(appended.strip(),prompt)
            self.assertNotIn("_append_from",prompt)
            self.assertEqual(packet["shared_files"]["event"],event)
            descriptor,=packet["shared_files"]["files"]
            self.assertEqual(descriptor["sha256"],incoming["sha256"])
            if len(views)==1:
                return agent_models.NativeTurn("",dict(id="import-review",name="import_shared_file",
                    arguments=dict(slot=0,sha256=descriptor["sha256"]))),(30,8)
            if len(views)==2:
                local=packet["local_history"]["imported_file"]
                original.append(local)
                self.assertEqual(local["sha256"],sha256(raw).hexdigest())
                self.assertEqual(local["bytes"],len(raw))
                self.assertIn(agent_files.NAME,functions)
                return agent_models.native_turn("",dict(id="append-review",name=agent_files.NAME,
                    arguments=args("append",id=local["id"],sha256=local["sha256"],offset=local["bytes"],text=appended)),options["functions"]),(30,8)
            self.assertLessEqual(len(views),edits+2)
            current=packet["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(current["id"],original[0]["id"])
            previous=raw+appended.encode()*(len(views)-2)
            self.assertEqual(current["bytes"],len(previous))
            self.assertEqual(current["sha256"],sha256(previous).hexdigest())
            if len(views)<edits+2:
                return agent_models.native_turn("",dict(id="append-again",name=agent_files.NAME,
                    arguments=args("append",id=current["id"],sha256=current["sha256"],offset=current["bytes"],text=appended)),options["functions"]),(30,8)
            self.assertIn("reply_file",functions)
            return agent_models.NativeTurn("",dict(id="return-revised",name="reply_file",
                arguments=dict(id=current["id"],sha256=current["sha256"],text="Here is my revised copy."))),(30,8)
        states=[]
        with patch.object(agent_models,"complete",side_effect=complete) as provider:
            states.append(mail.idle(f.a,send,mail_tools=True))
            self.assertEqual(states[0],"ready")
            def import_pin():
                with f.a.store() as db:
                    imports=[json.loads(row[0]) for row in db.execute("SELECT proposed FROM agent_model_runs WHERE proposed IS NOT NULL")]
                    chosen=[p.get("local_history",{}).get("shared_file") for p in imports if isinstance(p,dict) and isinstance(p.get("local_history"),dict)]
                    self.assertIn(dict(event=event,slot=0,sha256=incoming["sha256"]),chosen)
                    marker=db.execute("SELECT evidence FROM arrival_reads WHERE event=?",(event,)).fetchone()[0]
                    return marker
            imported_marker=import_pin()
            from studio import agent_recall,agent_store
            first_metadata=f.a.file("list")["files"][0]
            self.assertEqual(agent_recall.decode_page_pin(imported_marker.rsplit("|",1)[1]),agent_store.digest(first_metadata))
            if negative:
                if negative=="unrelated_after":
                    self.assertEqual(mail.idle(Agent(f.a.path),send,mail_tools=True),"ready")
                current=f.a.file("list")["files"][0]
                with f.a.store() as db:
                    identity,path=agent_files._owner(db,f.a.actor)
                physical=path.with_name(path.name+".files-"+identity)/current["id"][5:]
                if negative in ("unrelated","unrelated_after"):
                    f.a.file("append",id=current["id"],sha256=current["sha256"],offset=current["bytes"],text="Separate private edit.")
                elif negative=="missing":
                    physical.unlink()
                else:
                    physical.write_bytes(b"X"*current["bytes"])
                self.assertEqual(mail.idle(Agent(f.a.path),send,mail_tools=True),"held")
                self.assertEqual(provider.call_count,2 if negative=="unrelated_after" else 1)
                self.assertFalse([r for r in self.team.sent if r["action"]=="deliver"])
                return
            for step in range(edits+1):
                states.append(mail.idle(Agent(f.a.path),send,mail_tools=True))
                if step<edits:
                    marker=import_pin()
                    self.assertNotEqual(marker,imported_marker)
                    with f.a.store() as db:
                        request=marker.split("|")[1]
                        stored=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0])
                        edge,=stored["own_effects"]
                        self.assertEqual(edge["result"]["_append_from"],dict(sha256=sha256(raw+appended.encode()*step).hexdigest(),bytes=len(raw+appended.encode()*step)))
            count=provider.call_count
        revised=Agent(f.a.path).file("list")["files"]
        self.assertEqual(len(revised),1)
        current=revised[0]
        self.assertEqual(current["id"],original[0]["id"])
        self.assertEqual(current["sha256"],sha256(raw+appended.encode()*edits).hexdigest())
        self.assertEqual(Agent(f.a.path).file("read",id=current["id"],sha256=current["sha256"])["text"],raw.decode()+appended*edits)
        sent=[r["data"] for r in self.team.sent if r["action"]=="deliver"]
        print("FILE_EVOLUTION_WITNESS",json.dumps(dict(states=states,provider_calls=count,delivered=len(sent),original=original[0],revised=current)),flush=True)
        self.assertEqual(states,["ready"]*(edits+1)+["completed"])
        self.assertEqual(count,edits+2)
        reply,=sent
        self.assertEqual(reply["event"],event)
        self.assertEqual(reply["body"],"Here is my revised copy.")
        self.assertEqual(Agent(f.a.path).memory()["enabled"],memory)
        if memory and not group:
            self.assertIn(event,reply["recall"])
        else:
            self.assertNotIn("recall",reply)
        self.assertNotIn("PRIVATE_REVIEW_CONTEXT_NOT_FILE_CONTENT",json.dumps(reply))
        with f.a.store() as db:
            exported=json.dumps(agent_inference.export_state(db,f.a.actor))
        self.assertNotIn("_append_from",exported)
        self.assertNotIn(current["id"],exported)
        self.assertNotIn(appended.strip(),exported)
        key,=reply["files"]
        response=f.history(f"group:{room}")[-1] if group else f.history()[-1]
        self.assertEqual(response["reply_to"],event)
        self.assertEqual(self._send_owner("media",dict(id=key,event_id=response["id"],part=0))["data"],b64encode(raw+appended.encode()*edits).decode())

    def test_revised_local_import_does_not_authorize_withdrawn_original_source(self):
        from studio import agent_arrival as wire,agent_messages,agent_shared_files,org_store
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        self.team=f.p
        self._owner()
        wire.call(f.a,"status",{},send)
        raw=b"Previously authorized original."
        data=self._body(raw,"Withdrawn.txt")
        self._send_owner("upload",data)
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        event=self._send_owner("message",dict(member_id=f.member,body="Review this file.",version=version,
                     request_id="withdraw-original",media=[data["id"]]))["event_id"]
        msg=next(m for m in agent_messages.poll(f.a,send)["result"]["messages"] if m["id"]==event)
        imported=agent_shared_files.import_local(f.a,send,event,0,data["sha256"],operation="local-import-before-withdrawal")
        changed=f.a.file("append",id=imported["id"],sha256=imported["sha256"],offset=imported["bytes"],text=" Actor-owned revision.")
        staged=agent_shared_files.stage_local(f.a,send,changed["id"],changed["sha256"])
        with self.team.path.pool.connection() as pg:
            cloud_media.remove(pg,dict(id=data["id"],event_id=event,confirm=True))
        current=next(m for m in agent_messages.poll(f.a,send)["result"]["messages"] if m["id"]==event)
        self.assertNotEqual(current["source"],msg["source"])
        self.assertFalse(current.get("files"))
        self.assertEqual(f.a.file("read",id=changed["id"],sha256=changed["sha256"])["text"],raw.decode()+" Actor-owned revision.")
        with self.assertRaises(ValueError):
            wire.call(f.a,"deliver",dict(event=event,source=msg["source"],body="See revised file.",files=[staged]),send)
        with self.team.db() as db:
            self.assertIsNone(db.execute("SELECT event_id FROM studio_media WHERE id=%s",(staged,)).fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE reply_to=%s",(event,)).fetchone())
