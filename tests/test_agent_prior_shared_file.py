"""Current default worker menus versus an authorized historical Studio document."""
from base64 import b64encode
from functools import partial
from hashlib import sha256
import json
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from studio import (agent_arrival as wire,agent_shared_files,agent_messages,agent_mail_context,
    agent_models,agent_store,org_store,org_arrivals,org_arrival_mail,org_apps,cloud_assembly,
    cloud_apps,cloud_media,app_native,agent_context)
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_live import Live

RAW=b"private-to-recipient Northstar document contents 874923."
NAME="Northstar.txt"
CHECKSUM=sha256(RAW).hexdigest()

class PriorSharedFile(TestCase):
    def setUp(self):
        self.live=setup_fixture(self,Live())
        f=self.f=self.live.f
        self.agent=self.live.agent
        self.agent.memory(enabled=True,profile="Private work context.")
        hub=org_apps.Hub(native=app_native.registry())
        service=NS(swarm=NS(db_path=f.path,model_provider="local",org_apps=hub),
            config=NS(deployment="test-build"),apps=hub,vault=NS(metadata=lambda:dict(revision=1)))
        self.enterContext(patch.object(cloud_assembly,"time",NS(time=lambda:self.live.now)))
        self.enterContext(patch.object(cloud_apps,"time",NS(time=lambda:self.live.now)))
        self.actions=[]
        def exchange(packet):
            self.actions.append(packet["action"])
            if packet["action"]=="voice":
                with org_store.database(f.path,write=not org_arrivals.read_only(packet)) as db:
                    return org_arrivals.exchange(db,self.live.now,packet,
                        handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
            if packet["action"]=="apps":
                return cloud_assembly.exchange(service,packet)
            return f.send(packet)
        exchange.studio_origin=f.send.studio_origin
        self.transport=exchange
        self.enterContext(patch.object(wire,"https",return_value=exchange))
        self.agent.continuation(dict(route=self.live.cfg.live_route,effort="low",steps=16,
            budget_micros=100000,studio_actions=["apps"]))
        self.agent.prefer(self.live.cfg.live_route)
        actor=wire.receipt(self.agent)["member"]
        self.key=str(uuid4())
        with f.db() as db:
            cloud_media.upload_document(db,dict(id=self.key,part=0,data=b64encode(RAW).decode(),
                filename=NAME,mime="text/plain",size=len(RAW),sha256=CHECKSUM),"owner")
            self.event=org_store.event(db,self.live.now,"owner","message","Northstar document",
                "The Northstar reference is ready for later work.",peer=actor,notify=True)
            cloud_media.bind(db,[self.key],self.event)
        inbox=agent_messages.poll(self.agent,exchange)["result"]
        self.msg=next(x for x in inbox["messages"] if x["id"]==self.event)
        self.file,=self.msg["files"]
        self.assertEqual(self.file,dict(slot=0,filename=NAME,mime="text/plain",size=len(RAW),sha256=CHECKSUM))
        with self.agent.store() as db:
            offer=agent_mail_context._offer(db,self.agent,self.msg,(),card="",sender=None,
                mail_route=self.live.cfg.live_route)
            names={t["name"] for t in offer.native_contract()}
            self.assertIn("import_shared_file",names)
        # This becomes a prior ordinary source, rather than a current mail turn.
        answer=agent_messages.deliver(self.agent,self.event,"Noted.",exchange,source=self.msg["source"])
        self.assertEqual(answer["result"]["state"],"delivered")
        while agent_messages.catch_up(self.agent,exchange)=="more":pass

    def value(self,**changes):
        source=dict(event=self.event,slot=0,sha256=CHECKSUM)
        source.update(changes)
        return dict(action="import",id="",name="",sha256="",offset=0,text="",source=source)

    def menu(self,context,functions):
        self.assertIn(NAME,str(context))
        self.assertIn(CHECKSUM,str(context))
        self.assertNotIn(RAW.decode(),str(context))
        file=next(f for f in functions if f["name"]=="local_file")
        self.assertIn("search",file["parameters"]["properties"]["action"]["enum"])
        self.assertIn("import",file["parameters"]["properties"]["action"]["enum"])
        source=file["parameters"]["properties"]["source"]["anyOf"][0]
        self.assertEqual(set(source["properties"]),{"event","slot","sha256"})
        self.assertEqual(set(source["required"]),{"event","slot","sha256"})
        self.assertFalse(source["additionalProperties"])
        self.assertEqual(self.actions.count("files"),0)
        return file

    def imported(self,result):
        self.assertEqual((result["name"],result["sha256"],result["bytes"],result["encoding"]),
                         (NAME,CHECKSUM,len(RAW),"utf-8"),result)
        self.assertNotIn(RAW.decode(),str(result))
        self.assertEqual(self.agent.file("read",id=result["id"],sha256=CHECKSUM)["text"],RAW.decode())
        self.assertEqual(self.agent.file("list")["files"],[result])

    def revoke(self):
        with self.f.db() as db:
            cloud_media.remove(db,dict(id=self.key,event_id=self.event,confirm=True))

    def test_prior_file_work_native_import(self):
        from tests.provider_fixtures import reply,response
        goal=self.agent.goal("Review the earlier Northstar document.",text="Use the prior signed reference.")
        calls=[]
        def request(method,path,*,body,headers):
            packet=json.loads(body)
            calls.append(packet)
            if len(calls)==1:
                self.menu(packet["input"],packet["tools"])
                output=[dict(type="function_call",name="local_file",call_id="file-import",arguments=json.dumps(self.value()),
                             status="completed")]
            else:
                item,=self.agent.file("list")["files"]
                self.imported(item)
                self.assertIn(item["id"],str(packet["input"]))
                self.assertNotIn(RAW.decode(),str(packet["input"]))
                output=[dict(type="message",role="assistant",status="completed",
                             content=[dict(type="output_text",text="The selected file is saved.")])]
            conn.getresponse.return_value=reply(response(output=output,
                usage=dict(input_tokens=30,output_tokens=8,cost_micros=7)))
        with patch("studio.client_provider.HTTPSConnection") as connection:
            conn=connection.return_value
            conn.request.side_effect=request
            result=self.agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],"ready",result)
            self.assertEqual(len(calls),1)
            item,=self.agent.file("list")["files"]
            self.imported(item)
            self.assertEqual(self.actions.count("files"),3)
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"completed")
        self.assertEqual(len(calls),2)
        self.assertEqual(self.actions.count("files"),3)

    def call_menu(self,channel):
        call=self.live.open(channel)
        self.live.outside(call.ticket,state="live",seconds=0,channel=channel)
        self.addCleanup(lambda:call.settle({"seconds":1},final=True))
        self.assertTrue(call.current() and call.observer_current())
        context=call.live_context(query="Northstar")
        self.menu(context,call.file_tools())
        # A wrong original digest fails without downloading content.
        bad=call.local_file("wrong-digest",self.value(sha256="f"*64))["result"]
        self.assertEqual(bad["state"],"held",bad)
        self.assertEqual(self.agent.file("list")["files"],[])
        self.assertEqual(self.actions.count("files"),1)
        result=call.local_file("prior-import",self.value())["result"]
        self.imported(result)
        self.assertEqual(self.actions.count("files"),4)
        self.assertEqual(call.local_file("prior-import",self.value())["result"],result)
        self.assertEqual(self.actions.count("files"),4)
        self.revoke()
        held=call.local_file("withdrawn-import",self.value())["result"]
        self.assertEqual(held["state"],"held",held)
        self.assertEqual(self.actions.count("files"),5)
        # Revocation blocks new shared fetches, not a lawful local copy.
        self.imported(result)

    def test_prior_file_private_call_import(self):self.call_menu("Studio call")
    def test_prior_file_meet_import(self):self.call_menu("Meet")

    def ordinary(self,kind):
        from studio import agent_arrival_mail,agent_chat
        member=wire.receipt(self.agent)["member"]
        if kind=="group":
            child=self.f.invite(self.live.cfg)
            self.f.place()
            self.f.sweep(self.live.cfg)
            sender=agent_chat.Client(child,self.transport)
            recipient=agent_chat.Client(self.agent,self.transport)
            room=sender.create("Release discussion",operation="prior-file-group")["group_id"]
            contact=next(x for x in sender.contacts()["items"] if x["id"]==member)
            pending=sender.invite(sender.get(room),contact,operation="prior-file-invite")
            invitation=next(x for x in recipient.invitations()["items"] if x["id"]==pending["invitation"])
            recipient.accept(invitation,operation="prior-file-accept")
            event=sender.post(sender.get(room),"Please review the earlier Northstar reference.",operation="prior-file-message",
                              mentions=[member])["event_id"]
        else:
            with self.f.db() as db:
                event=org_store.event(db,self.live.now,"owner","message","Review file",
                    "Please review the earlier Northstar reference.",peer=member,notify=True)
        calls=[]
        selected=[]
        def shared_reference(value):
            # Parse only the metadata in the selected visible source. Do not
            # supply the original fixture's hidden event/digest as tool input.
            if isinstance(value,dict):
                if type(value.get("event")) is int and isinstance(value.get("files"),list):
                    for file in value["files"]:
                        if file.get("filename")==NAME:
                            return dict(event=value["event"],slot=file["slot"],sha256=file["sha256"])
                for part in value.values():
                    if result:=shared_reference(part):
                        return result
            elif isinstance(value,list):
                for part in value:
                    if result:=shared_reference(part):
                        return result
            elif isinstance(value,str):
                for line in value.splitlines():
                    if line.startswith("Shared files: "):
                        if result:=shared_reference(json.loads(line.removeprefix("Shared files: "))):
                            return result
            return None
        def complete(route,prompt,**kw):
            calls.append(prompt)
            self.assertNotIn(RAW.decode(),prompt)
            body=json.loads(prompt)
            if not selected:
                source=shared_reference(body)
                if source is None and len(calls)==1:
                    # The owner DM can omit an earlier record from the
                    # bounded ambient frame. Let the actual local recall
                    # tool retrieve it by its current question's topic.
                    self.assertEqual(kind,"direct")
                    self.assertIn("local_recall",{tool["name"] for tool in kw["functions"]})
                    self.assertIn("Northstar",prompt)
                    self.assertEqual(self.actions.count("files"),0)
                    kw["before_post"]()
                    return agent_models.native_turn("",dict(id="recall-file",name="local_recall",
                        arguments=dict(query="Northstar",cursor="",open=[])),kw["functions"]),(30,8)
                self.assertIsNotNone(source,prompt)
                self.menu(prompt,kw["functions"])
                self.assertEqual(source,self.value()["source"])
                if kind=="direct":
                    self.assertIn("local_history",body)
                    self.assertEqual(len(calls),2)
                selected.append(source)
                kw["before_post"]()
                return agent_models.native_turn("",dict(id="ordinary-import",name="local_file",arguments=dict(
                    action="import",id="",name="",sha256="",offset=0,text="",source=source)),kw["functions"]),(30,8)
            item,=self.agent.file("list")["files"]
            self.imported(item)
            self.assertIn(item["id"],prompt)
            kw["before_post"]()
            return agent_models.NativeTurn("The selected file is saved."),(30,8)
        with patch.object(agent_models,"complete",side_effect=complete):
            first=agent_arrival_mail.run_one(self.agent,self.transport,automatic=True,mail_tools=True,decide=True)
            self.assertEqual((first["event"],first["state"]),(event,"ready"),first)
            self.assertEqual(len(calls),1)
            if kind=="direct":
                self.assertEqual(self.actions.count("files"),0)
                self.assertFalse(selected)
                second=agent_arrival_mail.run_one(self.agent,self.transport,automatic=True,mail_tools=True,decide=True)
                self.assertEqual((second["event"],second["state"]),(event,"ready"),second)
                self.assertEqual(len(calls),2)
            self.assertEqual(self.actions.count("files"),3)
            self.assertEqual(len(selected),1)
            final=agent_arrival_mail.run_one(self.agent,self.transport,automatic=True,mail_tools=True,decide=True)
            self.assertEqual((final["event"],final["state"]),(event,"delivered"),final)
        self.assertEqual(len(calls),3 if kind=="direct" else 2)
        self.assertEqual(self.actions.count("files"),3)

    def test_prior_file_owner_dm_import(self):self.ordinary("direct")
    def test_prior_file_group_import(self):self.ordinary("group")

    def test_prior_file_not_other_actor(self):
        child=self.f.invite(self.live.cfg)
        self.f.place()
        self.f.sweep(self.live.cfg)
        self.assertTrue(wire.voice(child,self.transport)["enabled"])
        call=self.live.open("Studio call",agent=child)
        self.live.outside(call.ticket,state="live",seconds=0,agent=child)
        self.addCleanup(lambda:call.settle({"seconds":1},final=True))
        functions=call.file_tools()
        self.assertIn("import",functions[0]["parameters"]["properties"]["action"]["enum"])
        held=call.local_file("other-actor-import",self.value())["result"]
        self.assertEqual(held["state"],"held",held)
        self.assertEqual(child.file("list")["files"],[])
        self.assertEqual(self.agent.file("list")["files"],[])
        self.assertEqual(self.actions.count("files"),1)

    def _atomic_call(self,channel):
        call=self.live.open(channel)
        self.live.outside(call.ticket,state="live",seconds=0,channel=channel)
        self.addCleanup(lambda:call.settle({"seconds":1},final=True))
        self.assertTrue(call.current() and call.observer_current())
        self.menu(call.live_context(query="Northstar"),call.file_tools())
        return call

    def _atomic_crash(self,channel):
        from studio import agent_local_effects
        call=self._atomic_call(channel)
        original=agent_local_effects.finish_file
        hits=[]
        def interrupted(db,*args,**kwargs):
            # At the exact existing local effect writer: the imported metadata
            # must be visible to this same transaction, but not after rollback.
            row=db.execute("SELECT id,sha256 FROM actor_files").fetchall()
            self.assertEqual(len(row),1)
            self.assertEqual(row[0]["sha256"],CHECKSUM)
            hits.append(row[0]["id"])
            raise RuntimeError("Synthetic interruption before local effect settlement.")
        with patch.object(agent_local_effects,"finish_file",side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError,"Synthetic interruption"):
                call.local_file("atomic-import",self.value())
        files=self.agent.file("list")["files"]
        with self.agent.store() as db:
            request=next(r[0] for r in db.execute("SELECT request_id FROM agent_model_runs WHERE kind='live'"))
            pending=agent_shared_files.pending(db,self.agent.actor,request)
            self.assertTrue(pending)
            self.assertEqual(pending[3],self.value())
        self.assertEqual(len(hits),1)
        self.assertEqual(self.actions.count("files"),3)
        print("ATOMIC_IMPORT_CRASH",channel,"listed",len(files),"pending",bool(pending),"signed_reads",self.actions.count("files"),flush=True)
        # Recover the exact pending choice; no second file identity or extra
        # download after the committed receipt has settled.
        result=call.local_file("atomic-import",self.value())["result"]
        self.imported(result)
        self.assertEqual(result["id"],hits[0])
        reads=self.actions.count("files")
        self.assertEqual(call.local_file("atomic-import",self.value())["result"],result)
        self.assertEqual(self.actions.count("files"),reads)
        with self.agent.store() as db:
            self.assertIsNone(agent_shared_files.pending(db,self.agent.actor,request))
        self.assertEqual(len(files),0,files)

    def test_atomic_import_crash_private(self):
        self._atomic_crash("Studio call")

    def test_atomic_import_crash_meet(self):
        self._atomic_crash("Meet")

    def test_atomic_import_protected_metadata(self):
        call=self._atomic_call("Studio call")
        # The synthetic existing filename is a deliberately protected value
        # at the real Live result validation boundary, not tool input.
        with patch("studio.agent_live._private_keys",return_value=(NAME,)):
            result=call.local_file("protected-import",self.value())["result"]
        self.assertEqual(result["state"],"held",result)
        self.assertNotIn(NAME,str(result))
        files=self.agent.file("list")["files"]
        self.assertEqual(self.actions.count("files"),3)
        print("ATOMIC_IMPORT_PROTECTED","listed",len(files),"outcome",result["state"],flush=True)
        self.assertEqual(call.local_file("protected-import",self.value())["result"],result)
        self.assertEqual(self.actions.count("files"),3)
        self.assertEqual(len(files),0,files)


from studio.agent import Agent
from tests.provider_fixtures import reply,response

class Interrupted(BaseException):
    pass

class ImportEpoch(TestCase):
    def check(self,changed):
        f=setup_fixture(self,PriorSharedFile())
        a=f.agent
        goal=a.goal("Review the earlier Northstar document.",text="Use the prior signed reference.")
        calls=[]
        def send(method,path,*,body,headers):
            packet=json.loads(body)
            calls.append(packet)
            f.menu(packet["input"],packet["tools"])
            output=[dict(type="function_call",name="local_file",call_id="file-import",
                         arguments=json.dumps(f.value()),status="completed")]
            conn.getresponse.return_value=reply(response(output=output,
                usage=dict(input_tokens=30,output_tokens=8,cost_micros=7)))
        with patch("studio.client_provider.HTTPSConnection") as connection:
            conn=connection.return_value
            conn.request.side_effect=send
            with patch.object(agent_shared_files,"fulfill",side_effect=Interrupted):
                with self.assertRaises(Interrupted):
                    a.run(goal=goal,steps=1)
            self.assertEqual(len(calls),1)
            self.assertEqual(f.actions.count("files"),0)
            with a.store() as db:
                epoch=db.execute("SELECT epoch FROM person").fetchone()[0]
                run,=db.execute("SELECT request_id,state,inputs,outputs,cost FROM agent_model_runs")
                original=tuple(run)
                request=run["request_id"]
                self.assertEqual(run["state"],"completed")
                self.assertTrue(agent_shared_files.pending(db,a.actor,request))
            if changed:
                a.pause()
                a.resume()
            else:
                a.resume(recover=True)
            with a.store() as db:
                self.assertEqual(db.execute("SELECT epoch FROM person").fetchone()[0],epoch+(2 if changed else 0))
            result=Agent(a.path).run(goal=goal,steps=1)
            self.assertEqual(len(calls),1)
        self.assertEqual(result["state"],"ready",result)
        with a.store() as db:
            rows=[tuple(r) for r in db.execute("SELECT request_id,state,inputs,outputs,cost FROM agent_model_runs")]
            self.assertEqual(rows,[original])
            self.assertFalse(agent_shared_files.pending(db,a.actor,request))
        files=a.file("list")["files"]
        print("IMPORT_EPOCH",changed,len(calls),f.actions.count("files"),len(files),flush=True)
        if changed:
            self.assertEqual(f.actions.count("files"),0)
            self.assertEqual(files,[])
        else:
            self.assertEqual(f.actions.count("files"),3)
            item,=files
            self.assertEqual(item["sha256"],CHECKSUM)
            f.imported(item)

    def test_same_epoch_recovers_original_choice(self):self.check(False)
    def test_new_epoch_does_not_adopt_original_choice(self):self.check(True)
