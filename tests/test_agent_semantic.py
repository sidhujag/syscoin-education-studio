"""Exact optional semantic file search, with no live provider calls."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_files,agent_inference as ai,agent_models,agent_semantic as semantic,agent_store
from studio.agent import Agent

ROUTE="openai:text-embedding-3-small"
KEY="fixture-embedding-credential-001"


class SemanticFiles(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.a=Agent.create(self.root/"one","One")
        self.b=Agent.create(self.root/"two","Two")
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":KEY},clear=False))
        self.posts=[]
        self.on_connect=lambda:None
        self.on_read=lambda:None
        self.bad=""
        self.dynamic_usage=False
        self.enterContext(patch.object(semantic,"HTTPSConnection",self.connection))

    def connection(self, host, timeout):
        self.assertEqual((host,timeout),("api.openai.com",90))
        case=self
        class Response:
            status=200
            headers={"Content-Type":"application/json"}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def getheader(self,key,default=""): return self.headers.get(key,default)
            def read(self,limit):
                case.on_read()
                req=case.posts[-1]
                dim=semantic.ROUTES[ROUTE]
                # A deterministic synthetic embedding: semantic geometry,
                # not lexical overlap. The query has no matching source terms.
                data=[]
                for i,text in enumerate(req["input"]):
                    vector=([0.0,1.0] if text=="TRANSPORT_QUERY_7812" else [1.0,0.0]) if i==0 else (
                        [1.0,0.0] if "ocean vessel" in text else [0.0,1.0])
                    if hasattr(case,"embedding"):
                        vector=case.embedding(i,text)
                    data.append(dict(object="embedding",index=i,embedding=vector+[0.0]*(dim-2)))
                if case.bad=="duplicate":
                    data[-1]["index"]=0
                if case.bad=="wrong-model":
                    req=dict(req,model="different")
                usage=73*len(req["input"]) if getattr(case,"dynamic_usage",False) else 73
                reply=dict(object="list",model=req["model"],data=list(reversed(data)),
                           usage=dict(prompt_tokens=usage,total_tokens=usage))
                if case.bad=="unknown":
                    reply.pop("usage")
                result=json.dumps(reply,separators=(",",":")).encode()
                case.assertLessEqual(len(result),limit)
                return result
        class Connection:
            def set_debuglevel(self,n): case.assertEqual(n,0)
            def connect(self): case.on_connect()
            def close(self): pass
            def request(self,method,path,*,body,headers):
                case.assertEqual((method,path),("POST","/v1/embeddings"))
                case.assertEqual(headers["Authorization"],"Bearer "+KEY)
                value=json.loads(body)
                case.assertEqual(set(value),{"model","input","encoding_format"})
                case.assertEqual(value["model"],ROUTE.partition(":")[2])
                case.assertNotIn(KEY,body.decode())
                # The existing model reservation has already committed,
                # and network callbacks can acquire the original writer.
                with case.a.store(write=True) as db:
                    selfrow=db.execute("SELECT state FROM agent_model_runs WHERE route=? ORDER BY rowid DESC LIMIT 1",(ROUTE,)).fetchone()
                    case.assertEqual(selfrow["state"],"unknown")
                case.posts.append(value)
            def getresponse(self): return Response()
        return Connection()

    def grant(self,**kw):
        terms=dict(route=ROUTE,key_env="OPENAI_API_KEY",private=True,
                   payer="semantic-payer",calls=4,budget_micros=100000,input_rate=1000,output_rate=0)
        terms.update(kw)
        with self.a.store(write=True) as db:
            return ai.grant(db,self.a.actor,**terms)

    def file(self,text='tree branch '*350+'ocean vessel '*350):
        return self.a.file("create",name="source.txt",text=text)

    def search(self,item,operation="semantic-search",offset=0,query="transportation"):
        return self.a.semantic_files.search(ident=item["id"],sha256=item["sha256"],
            offset=offset,query=query,route=ROUTE,operation=operation,objective="semantic-file")

    def test_paged_utf8_coverage_and_provider_neutral_exact_rank(self):
        body=('forest "🚀"\\\n' * 9000)+'ocean vessel'
        item=self.file(body)
        seen=[]
        offset=0
        with self.a.store() as db:
            while offset<item["bytes"]:
                page=semantic.page(db,self.a.actor,item["id"],item["sha256"],offset,"transportation")
                self.assertGreater(page["next_offset"],offset)
                self.assertLessEqual(len(page["chunks"]),semantic.PAGE_CHUNKS)
                seen.extend(part["text"] for part in page["chunks"])
                vectors=[[1.,0.]]+[[1.,0.] if "ocean vessel" in part["text"] else [0.,1.] for part in page["chunks"]]
                result=semantic.rank(page,vectors)
                self.assertLessEqual(len(agent_store.encode(result).encode()),agent_files.READ_BYTES)
                for match in result["matches"]:
                    self.assertEqual(body.encode()[match["offset"]:match["end_offset"]].decode(),match["text"])
                offset=page["next_offset"]
            self.assertEqual("".join(seen),body)
            self.assertFalse(result["complete"])
            with self.assertRaises(ValueError):
                semantic.rank(page,[[float("nan"),1.]]*len(vectors))
        self.assertEqual(self.posts,[])

    def test_explicit_sdk_grant_actual_http_and_immutable_receipt(self):
        item=self.file()
        self.grant()
        discovered,=self.a.semantic_files.discover()
        self.assertEqual((discovered["route"],discovered["input_rate"],discovered["output_rate"]),(ROUTE,1000,0))
        self.assertTrue(discovered["available"])
        result=self.search(item)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(result["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.posts[0]["input"][0],"transportation")
        self.assertTrue(result["result"]["complete"])
        first=result["result"]["matches"][0]
        self.assertIn("ocean vessel",first["text"])
        self.assertEqual(self.a.file("read",id=item["id"],sha256=item["sha256"],offset=first["offset"])["text"][:len(first["text"])],first["text"])
        self.assertEqual(self.search(item),result)
        self.assertEqual(len(self.posts),1)
        with self.a.store() as db:
            row=db.execute("SELECT kind,payer,dispatches,inputs,outputs,estimate FROM agent_model_runs WHERE request_id='semantic-search'").fetchone()
            self.assertEqual(tuple(row),("helper","semantic-payer",1,73,0,73))
            self.assertEqual(ai._window(db,"semantic-payer",int(__import__("time").time()))[0],1)
            history=ai.export_state(db,self.a.actor)["agent_model_runs"]
            self.assertEqual(history[0]["text"],"")  # no selected file bytes in portable history
            self.assertEqual(history[0]["inputs"],73)
        archive=self.root/"portable"
        self.a.export(archive)
        self.assertNotIn("ocean vessel",archive.read_text())

    def test_unconfigured_denied_budget_and_not_a_conversation_route(self):
        item=self.file()
        self.assertEqual(self.search(item)["state"],"held")
        self.assertEqual(self.posts,[])
        self.grant(budget_micros=1)
        self.assertEqual(self.search(item)["state"],"held")
        self.assertEqual(self.posts,[])
        with self.a.store(write=True) as db:
            with self.assertRaises(ValueError):
                ai.prefer(db,self.a.actor,route=ROUTE,now=1)
        self.assertEqual(agent_models.capabilities(ROUTE)["modalities"],["embedding"])
        with agent_store.database(self.a.path,detached=True) as db:
            with self.assertRaises(ValueError):
                ai.infer(db,self.a.actor,"Not embedding.",objective="ordinary",request_id="ordinary",
                         now=1,route=ROUTE)
        self.assertEqual(self.posts,[])

    def test_grant_or_exact_file_changes_before_post_send_nothing(self):
        self.grant()
        item=self.file()
        def changed():
            self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text="Changed.")
        self.on_connect=changed
        result=self.search(item)
        self.assertEqual(result["state"],"failed",result)
        self.assertEqual(self.posts,[])
        current=self.a.file("list")["files"][0]
        def revoked():
            with self.a.store(write=True) as db:
                ai.revoke(db,self.a.actor,ROUTE)
        self.on_connect=revoked
        result=self.search(current,operation="revoked")
        self.assertEqual(result["state"],"failed",result)
        self.assertEqual(self.posts,[])

    def test_stale_file_after_paid_response_preserves_charge_without_snippets(self):
        self.grant()
        item=self.file()
        self.on_read=lambda:self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text="Changed.")
        result=self.search(item)
        self.assertEqual(result["state"],"held",result)
        self.assertEqual(result["text"],"")
        self.assertNotIn("result",result)
        self.assertEqual(result["tokens"]["input_tokens"],73)
        self.assertEqual(len(self.posts),1)
        with self.a.store() as db:
            receipt=ai.receipt(db,self.a.actor,"semantic-search")
            self.assertEqual(receipt["state"],"completed")
            self.assertEqual(receipt["tokens"]["input_tokens"],73)

    def test_invalid_vectors_known_usage_and_unknown_receipt_not_retried(self):
        self.grant()
        item=self.file()
        self.bad="duplicate"
        failed=self.search(item)
        self.assertEqual(failed["state"],"failed",failed)
        self.assertEqual(failed["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(self.search(item),failed)
        self.bad="unknown"
        unknown=self.search(item,operation="unknown-search")
        self.assertEqual(unknown["state"],"unknown",unknown)
        self.assertEqual(self.search(item,operation="unknown-search"),unknown)
        self.assertEqual(len(self.posts),2)

    def test_other_actor_empty_and_wrong_digest_never_dispatch(self):
        item=self.file()
        self.grant()
        with self.assertRaises(ValueError):
            self.b.semantic_files.search(ident=item["id"],sha256=item["sha256"],offset=0,
                query="transportation",route=ROUTE,operation="other",objective="semantic-file")
        self.assertEqual(self.search(item,offset=item["bytes"])["state"],"empty")
        with self.assertRaises(ValueError):
            self.search(dict(item,sha256="0"*64))
        self.assertEqual(self.posts,[])


    def model_grant(self,route="llama:semantic-native",payer="semantic-payer"):
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer=payer,private=True,calls=12)

    def call(self,item,ident="semantic-native"):
        return dict(id=ident,name=agent_files.NAME,arguments=dict(action="semantic",id=item["id"],
            name=ROUTE,sha256=item["sha256"],offset=0,text="transportation"))

    def test_native_work_actual_helper_budget_and_cold_checkpoint(self):
        from studio import agent_iterative
        from tests.test_agent_iterative import native_reply
        route="llama:semantic-native"
        self.model_grant(route)
        self.grant()
        item=self.file()
        complete=agent_models.complete
        turns=[]
        def model(selected,prompt,**kw):
            if selected==ROUTE:
                return complete(selected,prompt,**kw)
            body=json.loads(prompt)
            turns.append(body)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            if len(turns)==1:
                self.assertIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
                self.assertNotIn("ocean vessel",prompt)
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=body["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(result["state"],"completed")
            self.assertIn("ocean vessel",result["matches"][0]["text"])
            self.assertEqual(result["sha256"],item["sha256"])
            return native_reply("answer","Reviewed the relevant span.")
        goal=self.a.goal("Find the relevant span.",text="Review own file.",
            loop=dict(route=route,effort="low",steps=4,budget_micros=100000))
        with patch.object(agent_models,"complete",side_effect=model),patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                self.a.run(goal=goal,steps=1)
        self.assertEqual(len(self.posts),1)
        self.assertEqual(len(turns),1)
        with self.a.store() as db:
            rows=db.execute("""SELECT r.route,s.task FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
                WHERE s.goal=? ORDER BY r.rowid""",(goal,)).fetchall()
            self.assertEqual([tuple(row) for row in rows],[(route,"iteration"),(ROUTE,"tool")])
            self.assertGreater(agent_iterative._spent(db,self.a.actor,goal),0)
        with patch.object(agent_models,"complete",side_effect=model):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(len(turns),1)
            result=Agent(self.a.path).run(goal=goal,steps=3)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(turns),2)
        self.assertEqual(len(self.posts),1)
        with self.a.store() as db:
            from studio import agent_recall
            parent=db.execute("""SELECT r.request_id FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
                WHERE s.goal=? AND r.route=? ORDER BY r.rowid LIMIT 1""",(goal,route)).fetchone()[0]
            recalled=agent_recall.exact_record(db,f"effect:{parent}:0",self.a)
            self.assertEqual(recalled["source_kind"],"tool_result")
            self.assertIn(item["sha256"],recalled["text"])
            self.assertNotIn("ocean vessel",recalled["text"])
            self.assertNotIn("transportation",recalled["text"])
            self.assertNotIn("_semantic",recalled["text"])

    def _file_reply(self,*,signed,changed,below=False):
        complete=agent_models.complete
        route="openai:gpt-5.4-mini"
        if signed:
            from tests import test_agent_mail_memory_accounting as mail
            from tests.borrowed_fixture import setup_fixture
            group=setup_fixture(self,mail.LocalHistoryAccounting())
            self.a,route=group.a,mail.ROUTES[0]
        # The shared source selector costs one additional reserved micro
        # on each ordinary signed turn: 25638 helper + two 12-micro quotes.
        self.grant(route=route,calls=20,input_rate=1,output_rate=1,budget_micros=(25661 if below else 25662) if signed else 500000)
        self.grant(calls=20,input_rate=3000,budget_micros=500000)
        item=self.file("ocean vessel "*650)
        loop=dict(route=route,effort="low",steps=4,budget_micros=500000 if signed else 25650)
        if signed:
            self.a.continuation(loop)
            group.ask(steps=2)
            wake=group.wake
        else:
            goal=self.a.goal("Find the relevant span.",text="Review own file.",loop=loop)
            def wake():
                return Agent(self.a.path).run(goal=goal,steps=1)["state"]
        views=[]
        sent=[]
        def model(selected,prompt,**kw):
            if selected==ROUTE:
                return complete(selected,prompt,**kw)
            views.append((json.loads(prompt),kw["limit"]))
            if changed and len(views)==2:
                self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text="Revised.")
            kw["before_post"]()
            sent.append(selected)
            if len(views)==1:
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            return agent_models.NativeTurn("Checked."),(30,8)
        with patch.object(agent_models,"complete",side_effect=model):
            self.assertEqual(wake(),"ready")
            if below:
                # One micro below the actual compact admission: the chosen
                # operation records a held result, not a hidden second call.
                self.assertEqual((len(sent),len(self.posts),len(group.delivered)),(1,0,0))
                with self.a.store() as db:
                    row=db.execute("SELECT request_id,reserve FROM agent_model_runs WHERE kind='ordinary'").fetchone()
                    self.assertEqual(row["reserve"],12)
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='helper'").fetchone()[0],0)
                    result=ai.receipt(db,self.a.actor,row["request_id"])["local_results"][agent_files.NAME]["result"]
                self.assertEqual(result["state"],"held",result)
                self.assertTrue(result["reason"],result)
                self.assertNotIn("matches",result)
                return
            self.assertEqual(wake(),"failed" if changed else "delivered" if signed else "completed")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(len(sent),1 if changed else 2)
        if signed:
            self.assertEqual(len(group.delivered),0 if changed else 1)
        first,reply=views
        result=reply[0]["previous_local_results"][agent_files.NAME]["result"]
        self.assertTrue(result["text_omitted"])
        self.assertEqual((result["id"],result["sha256"]),(item["id"],item["sha256"]))
        if not signed:
            self.assertLess(reply[1],first[1])
        with self.a.store() as db:
            receipt=json.loads(db.execute("SELECT text FROM agent_model_runs WHERE kind='helper'").fetchone()[0])
        self.assertEqual(result["matches"],[{k:v for k,v in m.items() if k!="text"} for m in receipt["matches"]])
        self.assertEqual(sum(len(m["text"]) for m in receipt["matches"]),item["bytes"])

    def test_tight_file_reply(self):
        self._file_reply(signed=False,changed=False)

    def test_tight_file_reply_changed_before_send(self):
        self._file_reply(signed=False,changed=True)

    def test_signed_tight_file_reply(self):
        self._file_reply(signed=True,changed=False)

    def test_signed_tight_file_reply_changed_before_send(self):
        self._file_reply(signed=True,changed=True)

    def test_signed_tight_file_reply_one_below(self):
        self._file_reply(signed=True,changed=False,below=True)

    def test_native_work_insufficient_total_budget_never_dispatches_helper(self):
        from tests.test_agent_iterative import native_reply
        route="llama:semantic-native"
        self.model_grant(route)
        self.grant()
        item=self.file()
        count=[]
        def model(selected,prompt,**kw):
            self.assertEqual(selected,route)
            count.append(prompt)
            if len(count)==1:
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=json.loads(prompt)["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(result["state"],"held")
            self.assertNotIn("matches",result)
            return native_reply("answer","No semantic allowance.")
        goal=self.a.goal("Find the relevant span.",text="Review own file.",
            loop=dict(route=route,effort="low",steps=4,budget_micros=10))
        with patch.object(agent_models,"complete",side_effect=model):
            result=self.a.run(goal=goal,steps=4)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(count),2)
        self.assertEqual(self.posts,[])
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone())

    def test_native_live_and_meet_actual_embedding_once(self):
        from studio import agent_live
        from types import SimpleNamespace
        for context in ("private","meet"):
            with self.subTest(context=context):
                self.a=Agent.create(self.root/context,context)
                live_route="openai:gpt-realtime"
                with self.a.store(write=True) as db:
                    ai.grant(db,self.a.actor,route=live_route,payer="semantic-payer",private=True,
                             calls=8,key_env="OPENAI_API_KEY",provider_managed=True,input_rate=1000,output_rate=1000)
                    db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state,route,payer,
                        objective,reserve,tools,delegate) VALUES(?,?, 'live','private',?,'unknown',?,?, 'voice',0,'[]',0)""",
                        (self.a.actor,"call-"+context,int(__import__("time").time()),live_route,"semantic-payer"))
                self.grant(calls=2)
                item=self.file()
                request="call-"+context
                grant=agent_live.Grant("","","",context,"ticket",self.a,self.a,SimpleNamespace(live_route=live_route),{})
                with patch.object(agent_live.Grant,"current",return_value=True),patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live,"_row",return_value=dict(request=request,state="open",session="open")),patch.object(agent_live,"_private_keys",return_value=()):
                    tool=grant.file_tools()[0]
                    self.assertIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
                    value=json.dumps(self.call(item)["arguments"])
                    result=grant.live_tool(agent_files.NAME,"one",value)["result"]
                    self.assertEqual(result["state"],"completed",result)
                    self.assertIn("ocean vessel",result["matches"][0]["text"])
                    self.assertEqual(grant.live_tool(agent_files.NAME,"one",value)["result"],result)
                    self.assertIn("error",grant.live_tool(agent_files.NAME,"one",json.dumps(dict(self.call(item)["arguments"],text="Other")))["result"])
                with self.a.store() as db:
                    from studio import agent_recall
                    proposed=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=?",
                        (self.a.actor,request)).fetchone()[0])
                    effect,=proposed["own_effects"]
                    self.assertEqual(effect["source"],"meet" if context=="meet" else "private_call")
                    self.assertEqual({k:v for k,v in effect["result"].items() if not k.startswith("_")},result)
                    recalled=agent_recall.exact_record(db,f"effect:{request}:0",self.a)
                    self.assertEqual(recalled["source_kind"],"tool_result")
                    self.assertEqual(recalled["source_context"],effect["source"])
                    self.assertIn(item["sha256"],recalled["text"])
                    self.assertNotIn("ocean vessel",recalled["text"])
                    self.assertNotIn("transportation",recalled["text"])
                    self.assertNotIn("_semantic",recalled["text"])
        self.assertEqual(len(self.posts),2)

    def test_native_actual_serialized_openai_tool_schema(self):
        from studio import client_provider
        self.grant()
        self.model_grant()
        item=self.file()
        with self.a.store() as db:
            functions=agent_files.contract(db,self.a.actor,semantic_routes=semantic.routes(db,self.a.actor,"llama:semantic-native"))
        called=[]
        chosen=dict(action="semantic",id=item["id"],name=ROUTE,sha256=item["sha256"],offset=0,text="transportation")
        arguments=chosen
        class Wire:
            def set_debuglevel(self,n): pass
            def connect(self): pass
            def close(self): pass
            def request(self,method,path,*,body,headers):
                called.append(json.loads(body))
                self.path=path
            def getresponse(self):
                from tests.provider_fixtures import reply
                from contextlib import closing
                call=dict(type="function_call",name=agent_files.NAME,call_id="actual-wire",status="completed",
                          arguments=json.dumps(arguments))
                words=dict(type="message",role="assistant",status="completed",
                           content=[dict(type="output_text",text="Independent authored text.")])
                return closing(reply(dict(status="completed",usage=dict(input_tokens=30,output_tokens=8),output=[words,call])))
        with patch.object(client_provider,"HTTPSConnection",lambda *a,**kw:Wire()):
            for arguments in (chosen,{k:v for k,v in chosen.items() if k!="offset"},
                              dict(chosen,offset=None),dict(chosen,name=None)):
                result,counts=agent_models.complete("openai:gpt-5.4-mini","Select a search.",effort="low",
                    key=KEY,functions=functions,before_post=lambda:None)
                self.assertEqual(counts,(30,8))
                self.assertEqual(result.text,"Independent authored text.")
                if arguments==chosen:
                    call=result.call if isinstance(result.call,dict) else result.call[0]
                    self.assertEqual(call["arguments"],chosen)
                    self.assertEqual(call["arguments"]["offset"],0)
                else:
                    self.assertIsNone(result.call)
                    self.assertIn(agent_files.NAME,result.rejected)
        for request in called:
            tool,=request["tools"]
            self.assertTrue(tool["strict"])
            self.assertEqual(set(tool["parameters"]["required"]),set(chosen))
            self.assertIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
            self.assertIn(ROUTE+"=1000",tool["description"])
            self.assertIn("USD micros/1k input tokens",tool["description"])
            self.assertIn("literal case-insensitive, no provider",tool["description"])
            self.assertIn("meaning-based paid bounded selected-file page",tool["description"])
            self.assertIn("Reuses exact local chunk vectors; query and missing chunks use approved embedding route.",tool["description"])
        self.assertEqual(self.posts,[])


    def test_signed_direct_and_group_native_semantic_continuation(self):
        from functools import partial
        from studio import agent_arrival as wire,agent_arrival_mail as mail,agent_messages
        route="llama:semantic-native"
        complete=agent_models.complete
        for kind in ("message","group"):
            with self.subTest(kind=kind):
                self.a=Agent.create(self.root/("signed-"+kind),"Reader")
                self.model_grant(route)
                self.grant(calls=12,peer_calls=6,peer_budget_micros=50000)
                self.a.prefer(route,effort="low")
                self.a.memory(enabled=True)
                self.a.continuation(dict(route=route,effort="low",steps=4,budget_micros=100000))
                item=self.file()
                signer=wire.Ed25519PrivateKey.generate()
                workspace,ref,member,origin=wire._public(signer),"c"*32,"reader","https://studio.invalid:443"
                with self.a.store(write=True) as db:
                    device=wire.seed(db)
                    db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,
                        state='placed',member=?""",(workspace,ref,origin,member))
                message=dict(id=10,kind=kind,sender="peer-alex-id",subject="Build check",body="Find the context.",
                             can_reply=True,reply_to=None,recipient_rank="staff")
                if kind=="group":
                    message.update(group_id=5,revision=1,as_member=dict(name="Reader",role="Tester"),subject="Group #5")
                message["source"]=agent_store.digest([ref,member,1,message])
                pending=[message]
                delivered=[]
                requests=[]
                def transport(packet):
                    proof=wire._verify(device,b"request",packet)
                    self.assertEqual((proof["workspace"],proof["reference"]),(workspace,ref))
                    action,data=proof["action"],proof["data"]
                    requests.append((action,data))
                    if action=="poll" and set(data)<={"media_previews"}:
                        result=dict(enabled=True,messages=list(pending),contacts=[dict(id="peer-alex-id",name="Alex Lane",role="Build reviewer")])
                    elif action=="poll" and set(data)=={"delivered","checksum"}:
                        result={}
                    elif action=="poll" and set(data)=={"event","source"}:
                        result=dict(enabled=True,messages=[m for m in pending if m["id"]==data["event"] and m["source"]==data["source"]],contacts=[])
                    elif action=="events":
                        after=data["after"]
                        result=dict(events=[],more=False,cursor=agent_messages.issue_event_cursor(signer,ref,member,after,after,[]))
                    elif action=="deliver":
                        self.assertEqual((data["event"],data["source"]),(message["id"],message["source"]))
                        delivered.append(data)
                        pending.clear()
                        result=dict(state="delivered",event=110)
                    else:
                        raise AssertionError((action,data))
                    return wire._signed(signer,b"reply",dict(request=agent_store.digest(packet),id=1,state="placed",member=member,result=result))
                send=partial(transport)
                send.studio_origin=origin
                turns=[]
                def choose(selected,prompt,**kw):
                    if selected==ROUTE:
                        return complete(selected,prompt,**kw)
                    turns.append(json.loads(prompt))
                    if len(turns)==1:
                        tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
                        self.assertIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
                        return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
                    result=turns[-1]["previous_local_results"][agent_files.NAME]["result"]
                    self.assertEqual(result["state"],"completed",result)
                    self.assertIn("ocean vessel",result["matches"][0]["text"])
                    return agent_models.NativeTurn("Reviewed the relevant local span."),(30,8)
                before=len(self.posts)
                with patch.object(agent_models,"complete",side_effect=choose):
                    first=mail.run_one(Agent(self.a.path),send,automatic=True,mail_tools=True,decide=True)
                    self.assertEqual(first["state"],"ready",first)
                    self.assertFalse(delivered)
                    second=mail.run_one(Agent(self.a.path),send,automatic=True,mail_tools=True,decide=True)
                    self.assertEqual(second["state"],"delivered",second)
                self.assertEqual(len(self.posts),before+1)
                self.assertEqual(len(turns),2)
                self.assertEqual(delivered[0]["body"],"Reviewed the relevant local span.")
                self.assertNotIn("ocean vessel",str(requests))
                with self.a.store() as db:
                    helper=db.execute("SELECT kind,peer_reply FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()
                    self.assertEqual(tuple(helper),("helper",1))


    def test_native_regranted_embedding_offer_never_dispatches_old_choice(self):
        from tests.test_agent_iterative import native_reply
        route="llama:semantic-native"
        self.model_grant(route)
        self.grant()
        item=self.file()
        calls=[]
        def model(selected,prompt,**kw):
            self.assertEqual(selected,route)
            calls.append(prompt)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            if len(calls)==1:
                self.assertIn(ROUTE+"=1000",tool["description"])
                # The actual selected native function was offered before
                # the operator changed that embedding grant's terms.
                self.grant(input_rate=2000)
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            self.assertFalse(json.loads(prompt)["previous_local_results"][agent_files.NAME]["ok"])
            self.assertIn(ROUTE+"=2000",tool["description"])
            return native_reply("answer","The old search approval changed.")
        goal=self.a.goal("Find the relevant span.",text="Review own file.",
            loop=dict(route=route,effort="low",steps=4,budget_micros=100000))
        with patch.object(agent_models,"complete",side_effect=model):
            result=self.a.run(goal=goal,steps=4)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(calls),2)
        self.assertEqual(self.posts,[])

    def test_live_changed_embedding_offer_is_not_a_new_paid_grant(self):
        from studio import agent_live
        from types import SimpleNamespace
        live_route="openai:gpt-realtime"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=live_route,payer="semantic-payer",private=True,
                     calls=8,key_env="OPENAI_API_KEY",provider_managed=True,input_rate=1000,output_rate=1000)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state,route,payer,
                objective,reserve,tools,delegate) VALUES(?,?, 'live','private',?,'unknown',?,?, 'voice',0,'[]',0)""",
                (self.a.actor,"call-regranted",int(__import__("time").time()),live_route,"semantic-payer"))
        self.grant(calls=8)
        item=self.file()
        grant=agent_live.Grant("","","","private","ticket",self.a,self.a,SimpleNamespace(live_route=live_route),{})
        with patch.object(agent_live.Grant,"current",return_value=True),patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live,"_row",return_value=dict(request="call-regranted",state="open",session="open")),patch.object(agent_live,"_private_keys",return_value=()):
            self.assertIn(ROUTE+"=1000",grant.file_tools()[0]["description"])
            self.grant(input_rate=2000,calls=8)
            result=grant.live_tool(agent_files.NAME,"regranted",json.dumps(self.call(item)["arguments"]))["result"]
            self.assertIn("error",result)
        self.assertEqual(self.posts,[])


    def test_concurrent_live_semantic_replay_leaves_inflight_effect_pending(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from studio import agent_live
        from types import SimpleNamespace
        live_route="openai:gpt-realtime"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=live_route,payer="semantic-payer",private=True,
                     calls=8,key_env="OPENAI_API_KEY",provider_managed=True,input_rate=1000,output_rate=1000)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state,route,payer,
                objective,reserve,tools,delegate) VALUES(?,?, 'live','private',?,'unknown',?,?, 'voice',0,'[]',0)""",
                (self.a.actor,"call-concurrent",int(__import__("time").time()),live_route,"semantic-payer"))
        self.grant(calls=8)
        item=self.file()
        grant=agent_live.Grant("","","","private","ticket",self.a,self.a,SimpleNamespace(live_route=live_route),{})
        entered,released=Event(),Event()
        def connect():
            entered.set()
            if not released.wait(10):
                raise AssertionError("fixture origin did not resume")
        self.on_connect=connect
        args=json.dumps(self.call(item)["arguments"])
        def invoke():
            return grant.live_tool(agent_files.NAME,"concurrent",args)["result"]
        with patch.object(agent_live.Grant,"current",return_value=True),patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live,"_row",return_value=dict(request="call-concurrent",state="open",session="open")),patch.object(agent_live,"_private_keys",return_value=()):
            self.assertIn("semantic",grant.file_tools()[0]["parameters"]["properties"]["action"]["enum"])
            with ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(invoke)
                try:
                    self.assertTrue(entered.wait(5),"original helper never entered transport")
                    second=pool.submit(invoke).result(timeout=5)
                    self.assertEqual(second["state"],"unknown",second)
                    with self.a.store() as db:
                        pending=semantic._pending(db,self.a.actor,"call-concurrent")
                        self.assertIsNotNone(pending)
                        helper=db.execute("SELECT state,ended,dispatches FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()
                        self.assertEqual((helper["state"],helper["ended"]),("unknown",None))
                    self.assertEqual(self.posts,[])
                finally:
                    released.set()
                settled=first.result(timeout=10)
            self.assertEqual(settled["state"],"completed",settled)
            self.assertIn("ocean vessel",settled["matches"][0]["text"])
            self.assertEqual(invoke(),settled)
            self.assertEqual(len(self.posts),1)
            with self.a.store() as db:
                self.assertIsNone(semantic._pending(db,self.a.actor,"call-concurrent"))
                helper=db.execute("SELECT state,ended,dispatches FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()
                self.assertEqual((helper["state"],helper["dispatches"]),("completed",1))
                self.assertIsNotNone(helper["ended"])
            # A genuinely terminated unknown request is different from a
            # replay observing an open request. It settles once without retry.
            self.on_connect=lambda:None
            self.bad="unknown"
            unresolved=grant.live_tool(agent_files.NAME,"terminal",args)["result"]
            self.assertEqual(unresolved["state"],"unknown",unresolved)
            self.assertEqual(grant.live_tool(agent_files.NAME,"terminal",args)["result"],unresolved)
            self.assertEqual(len(self.posts),2)
            with self.a.store() as db:
                self.assertIsNone(semantic._pending(db,self.a.actor,"call-concurrent"))
                helper=db.execute("SELECT state,ended,dispatches FROM agent_model_runs WHERE route=? AND state='unknown'",(ROUTE,)).fetchone()
                self.assertEqual((helper["state"],helper["dispatches"]),("unknown",1))
                self.assertIsNotNone(helper["ended"])


    def test_semantic_cache_reuses_exact_chunks_and_charges_only_actual_query_and_misses(self):
        self.dynamic_usage=True
        self.grant(calls=20,budget_micros=30000)
        item=self.file(("forest tree "*1100)+("ocean vessel "*2000)+"final")
        with self.a.store() as db:
            page=semantic.page(db,self.a.actor,item["id"],item["sha256"],0,"transportation")
        self.assertEqual(len(page["chunks"]),8)
        first=self.search(item,operation="cold")
        self.assertEqual(first["state"],"completed",first)
        self.assertEqual(len(self.posts[0]["input"]),9)
        self.assertEqual(first["tokens"],dict(input_tokens=657,output_tokens=0))
        self.assertEqual(first["estimate_micros"],657)
        self.assertEqual(self.search(item,operation="cold"),first)
        self.assertEqual(len(self.posts),1)
        # Same exact content, different query and operation: query only.
        again=self.search(item,operation="warm",query="TRANSPORT_QUERY_7812")
        self.assertEqual(again["state"],"completed",again)
        self.assertEqual(self.posts[1]["input"],["TRANSPORT_QUERY_7812"])
        self.assertEqual(again["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(again["estimate_micros"],73)
        self.assertIn("ocean vessel",first["result"]["matches"][0]["text"])
        self.assertIn("forest tree",again["result"]["matches"][0]["text"])
        self.assertNotIn("ocean vessel",again["result"]["matches"][0]["text"])
        self.assertEqual(again["result"]["next_offset"],first["result"]["next_offset"])
        # Overlapping page on an exact chunk boundary reuses seven vectors
        # while searching its next missing chunk and the new query.
        start=page["chunks"][1]["offset"]
        extended=self.search(item,operation="extended",offset=start,query="travel")
        self.assertEqual(extended["state"],"completed",extended)
        self.assertEqual(len(self.posts[2]["input"]),2)
        self.assertEqual(extended["tokens"],dict(input_tokens=146,output_tokens=0))
        self.assertEqual(extended["result"]["offset"],start)
        self.assertGreater(extended["result"]["next_offset"],first["result"]["next_offset"])
        self.assertFalse(extended["result"]["complete"])
        with self.a.store() as db:
            rows=db.execute("SELECT count(*),count(DISTINCT chunk),sum(length(vector)) FROM actor_file_embeddings").fetchone()
            self.assertEqual((rows[0],rows[2]),(9,9*1536*8))
            reserve=db.execute("SELECT reserve FROM agent_model_runs WHERE request_id='warm'").fetchone()[0]
            self.assertLess(reserve,first["estimate_micros"])
        archive=self.root/"cached-portable"
        self.a.export(archive)
        exported=archive.read_text()
        self.assertNotIn("actor_file_embeddings",exported)
        self.assertNotIn("ocean vessel",exported)
        self.assertNotIn("TRANSPORT_QUERY_7812",exported)

    def test_semantic_cache_append_regrant_and_stale_paid_response(self):
        self.grant(calls=20)
        item=self.file()
        self.assertEqual(self.search(item,operation="original")["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        current=self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text=" additional material")
        revised=self.search(current,operation="revised")
        self.assertEqual(revised["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        with self.a.store() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT sha256 FROM actor_file_embeddings")},{current["sha256"]})
        self.grant(calls=20,input_rate=2000)
        sent=len(self.posts)
        # The original paid result can be reopened on the same authorized
        # local file; it cannot repopulate or carry old vectors into new work.
        self.assertEqual(self.search(current,operation="revised"),revised)
        self.assertEqual(len(self.posts),sent)
        self.assertEqual(self.search(current,operation="new-grant")["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        with self.a.store() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT generation FROM actor_file_embeddings")},
                             {semantic.generation(db,self.a.actor,ROUTE)})
        stale=self.a.file("append",id=current["id"],sha256=current["sha256"],offset=current["bytes"],text=" before stale")
        changed=[]
        def change():
            if not changed:
                changed.append(self.a.file("append",id=stale["id"],sha256=stale["sha256"],offset=stale["bytes"],text=" after stale"))
        self.on_read=change
        self.assertEqual(self.search(stale,operation="stale")["state"],"held")
        self.on_read=lambda:None
        with self.a.store() as db:
            self.assertNotIn(stale["sha256"],{r[0] for r in db.execute("SELECT sha256 FROM actor_file_embeddings")})
        self.assertEqual(self.search(changed[0],operation="current")["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        with self.a.store() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT sha256 FROM actor_file_embeddings")},{changed[0]["sha256"]})

    def test_semantic_cache_failed_unknown_and_bounded_retention(self):
        self.grant(calls=20)
        item=self.file(("forest and ocean vessel "*1800)+"end")
        self.bad="unknown"
        self.assertEqual(self.search(item,operation="unknown-cache")["state"],"unknown")
        with self.a.store() as db:
            self.assertFalse(agent_store.has_table(db,"actor_file_embeddings"))
        self.assertEqual(self.search(item,operation="unknown-cache")["state"],"unknown")
        self.assertEqual(len(self.posts),1)
        # Use a separate valid grant/payer after the original unknown.
        # The original uncertain request remains an immutable receipt.
        self.grant(calls=20,payer="new-cache-payer")
        self.bad=""
        with patch.object(semantic,"_CACHE_CHUNKS",3):
            self.assertEqual(self.search(item,operation="limited-cache")["state"],"completed")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM actor_file_embeddings").fetchone()[0],3)
        first=self.search(item,operation="evicted-cache")
        self.assertEqual(first["state"],"completed",first)
        self.assertEqual(len(self.posts[-1]["input"]),6)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM actor_file_embeddings").fetchone()[0],8)
        self.assertEqual(len(self.posts),3)

    def test_semantic_cache_credential_rotation_and_corrupt_derived_data(self):
        self.grant(calls=20)
        item=self.file()
        self.on_read=lambda:os.environ.__setitem__("OPENAI_API_KEY","fixture-rotated-credential-002")
        stale=self.search(item,operation="credential-rotation")
        self.assertEqual(stale["state"],"failed",stale)
        self.assertEqual(stale["reason"],"Provider grant changed before completion.")
        self.assertEqual(stale["text"],"")
        self.assertEqual(stale["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(stale["dispatches"],1)
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.search(item,operation="credential-rotation"),stale)
        with self.a.store() as db:
            self.assertFalse(agent_store.has_table(db,"actor_file_embeddings"))
            self.assertEqual(ai.receipt(db,self.a.actor,"credential-rotation"),stale)
        os.environ["OPENAI_API_KEY"]=KEY
        self.on_read=lambda:None
        self.assertEqual(self.search(item,operation="credential-rotation"),stale)
        self.assertEqual(len(self.posts),1)
        # Rotate only after the existing inference transaction has genuinely
        # settled. The cache handoff has its own current-grant check.
        original=ai.infer
        def rotate_after_receipt(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertEqual(result["state"],"completed",result)
            os.environ["OPENAI_API_KEY"]="fixture-rotated-credential-002"
            return result
        with patch.object(ai,"infer",side_effect=rotate_after_receipt):
            held=self.search(item,operation="after-receipt")
        self.assertEqual(held["state"],"held",held)
        self.assertEqual(held["text"],"")
        self.assertEqual(held["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(len(self.posts),2)
        self.assertEqual(self.search(item,operation="after-receipt")["state"],"held")
        with self.a.store() as db:
            self.assertFalse(agent_store.has_table(db,"actor_file_embeddings"))
            self.assertEqual(ai.receipt(db,self.a.actor,"after-receipt")["state"],"completed")
        os.environ["OPENAI_API_KEY"]=KEY
        self.assertEqual(self.search(item,operation="after-receipt")["state"],"completed")
        self.assertEqual(len(self.posts),2)
        with self.a.store() as db:
            self.assertFalse(agent_store.has_table(db,"actor_file_embeddings"))
        self.assertEqual(self.search(item,operation="current-credential")["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        with self.a.store(write=True) as db:
            db.execute("UPDATE actor_file_embeddings SET vector=x'00'")
        self.assertEqual(self.search(item,operation="corrupt-vector")["state"],"completed")
        self.assertGreater(len(self.posts[-1]["input"]),1)
        # A broken optional derived table must not turn a paid usable
        # result into an error or silently supply invalid old vectors.
        with self.a.store(write=True) as db:
            db.execute("DROP TABLE actor_file_embeddings")
            db.execute("CREATE TABLE actor_file_embeddings(wrong TEXT)")
        fresh=self.search(item,operation="corrupt-table")
        self.assertEqual(fresh["state"],"completed",fresh)
        self.assertGreater(len(self.posts[-1]["input"]),1)
        self.assertIn("ocean vessel",fresh["result"]["matches"][0]["text"])
        self.assertEqual(len(self.posts),5)

    def test_multilingual_semantic_query_keeps_original_unicode_and_cached_spans(self):
        # The fixture tests the exact multilingual wire and local retrieval,
        # not a claim about a live provider's translation/embedding quality.
        self.dynamic_usage=True
        self.grant(calls=8)
        forest="森林の木々 "
        sea="سفينة في المحيط "
        body=forest*450+sea*450
        item=self.file(body)
        query="ਸਮੁੰਦਰੀ ਆਵਾਜਾਈ"
        second="bosque"
        def embedding(index,text):
            if not index:
                self.assertIn(text,(query,second))
                return [1.0,0.0] if text==query else [0.0,1.0]
            return [1.0,0.0] if sea.strip() in text else [0.0,1.0]
        self.embedding=embedding
        with self.a.store() as db:
            page=semantic.page(db,self.a.actor,item["id"],item["sha256"],0,query)
        first=self.search(item,operation="multilingual-sea",query=query)
        self.assertEqual(first["state"],"completed",first)
        self.assertEqual(self.posts[0]["input"],[query,*[part["text"] for part in page["chunks"]]])
        self.assertIn(sea.strip(),first["result"]["matches"][0]["text"])
        self.assertNotIn(query,body)
        self.assertNotIn(second,body)
        warm=self.search(item,operation="multilingual-forest",query=second)
        self.assertEqual(warm["state"],"completed",warm)
        self.assertEqual(self.posts[1]["input"],[second])
        self.assertIn(forest.strip(),warm["result"]["matches"][0]["text"])
        self.assertNotIn(sea.strip(),warm["result"]["matches"][0]["text"])
        self.assertEqual(warm["tokens"],dict(input_tokens=73,output_tokens=0))
        self.assertEqual(len(self.posts),2)
        for result in (first,warm):
            self.assertEqual((result["result"]["offset"],result["result"]["next_offset"],result["result"]["bytes"]),
                             (0,page["next_offset"],len(body.encode())))
            for match in result["result"]["matches"]:
                self.assertEqual(body.encode()[match["offset"]:match["end_offset"]].decode(),match["text"])
            self.assertTrue(result["result"]["complete"])

    def test_native_work_last_step_cannot_choose_paid_retrieval(self):
        from tests.test_agent_iterative import native_reply
        route="llama:semantic-native"
        self.model_grant(route)
        self.grant()
        self.file()
        turns=[]
        def model(selected,prompt,**kw):
            self.assertEqual(selected,route)
            turns.append(prompt)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            self.assertIn("search",tool["parameters"]["properties"]["action"]["enum"])
            self.assertNotIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
            return native_reply("answer","The paid retrieval needs another decision.")
        goal=self.a.goal("Review own file.",text="Check relevant information.",
            loop=dict(route=route,effort="low",steps=1,budget_micros=100000))
        with patch.object(agent_models,"complete",side_effect=model):
            result=self.a.run(goal=goal,steps=1)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(turns),1)
        self.assertEqual(self.posts,[])

class SemanticAssigned(TestCase):
    connection=SemanticFiles.connection
    call=SemanticFiles.call
    grant=SemanticFiles.grant
    file=SemanticFiles.file

    def check(self,calls,expect,*,paid=True,steps=5,blocked=None,literal=False):
        from tests import test_agent_assignment as assigned
        from tests.borrowed_fixture import setup_fixture
        from studio import agent_assignment
        case=setup_fixture(self,assigned.Assigned())
        approve=case.approve
        case.approve=lambda **kw: approve(allow_paid=paid,**kw)
        case.prepare(calls=calls,model_calls=12)
        self.a=case.agent
        self.posts=[]
        self.on_connect=lambda:None
        self.on_read=lambda:None
        self.bad=""
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":KEY},clear=False))
        self.enterContext(patch.object(semantic,"HTTPSConnection",self.connection))
        self.grant(payer="self",calls=12)
        case.agent.continuation(dict(route=assigned.base.LOCAL,effort="low",steps=steps,budget_micros=100000))
        item=self.file()
        goal=case.start()
        turns=[]
        def choose(route,prompt,**kw):
            if route==ROUTE:
                return assigned._native_complete(route,prompt,**kw)
            turns.append(prompt)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            if len(turns)==1:
                self.assertEqual("semantic" in tool["parameters"]["properties"]["action"]["enum"],expect)
                if literal:
                    action=self.call(item)
                    action["arguments"].update(action="search",name="",text="ocean vessel")
                    return agent_models.native_turn("",action,kw["functions"]),(30,8)
                if not expect:
                    return agent_models.NativeTurn("No remaining paid retrieval allowance."),(30,8)
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=json.loads(prompt)["previous_local_results"][agent_files.NAME]["result"]
            if not literal:
                self.assertEqual(result["state"],"completed")
            self.assertIn("ocean vessel",result["matches"][0]["text"])
            return assigned.task_update("Checked the relevant exact file span."),(30,8)
        case.model.side_effect=choose
        for _ in range(5):
            state=case.wake()
            if state in ("waiting","completed","held","unknown","failed"):
                break
        with self.a.store() as db:
            used,unknown=agent_assignment._counts(db,self.a.actor,goal)
            goal_state=db.execute("SELECT state,reason FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertFalse(unknown)
            self.assertEqual(used,2 if blocked or literal else 3 if expect else 1)
        task=case.history()["task"]["state"]
        print("SEMANTIC_ASSIGNMENT",dict(calls=calls,paid=paid,steps=steps,offered=expect,used=used,
              posts=len(self.posts),model_calls=case.model.call_count,goal=goal_state["state"],reason=goal_state["reason"],task=task),flush=True)
        self.assertEqual(len(self.posts),1 if expect and not literal else 0)
        self.assertEqual(case.model.call_count,4 if blocked or literal else 5 if expect else 3)
        self.assertEqual(task,"submitted" if not blocked and (expect or literal) else "working")
        if blocked:
            self.assertEqual(goal_state["state"],blocked)
        self.assertNotIn("ocean vessel",str(case.history()["events"]))

    def test_exact_assignment_model_call_allowance(self): self.check(5,True)
    def test_last_assignment_decision_does_not_offer_paid_helper(self): self.check(3,False)

    def test_helper_leaves_one_decision_to_use_the_result(self): self.check(4,False)
    def test_helper_needs_another_work_step(self): self.check(5,False,steps=1)
    def test_private_grant_does_not_change_unpaid_participation(self): self.check(5,False,paid=False)
    def test_literal_search_still_finishes_unpaid_assignment_in_four_calls(self): self.check(4,False,paid=False,literal=True)
    def test_literal_search_still_finishes_paid_assignment_in_four_calls(self): self.check(4,False,literal=True)

    def test_exact_two_step_assignment_can_use_paid_helper_result(self): self.check(5,True,steps=2)
