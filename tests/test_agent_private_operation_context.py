"""Actual signed local owner operation with same actor private cognition."""
from contextlib import ExitStack
import json
import time
from unittest import TestCase
from unittest.mock import patch
from tests.test_agent_owner_unified import OwnerUnified, ROUTE
from tests.native_work_fixture import actual_functions
from tests.borrowed_fixture import setup_fixture
from tests.received_speech_fixture import received,SPEECH
from studio import agent_app_turn,agent_app_tools,agent_memory_mail,agent_resource_turn,agent_shared,agent_store,agent_models,agent_memory,agent_inference,agent_arrival as wire

class OperationContext(TestCase):
    def fixture(self,kind):
        f=setup_fixture(self,OwnerUnified())
        request=f.begin_tool(kind)
        source=received(f.agent)
        key=request.split(":",1)[1]
        def current(db,destination=None):
            selected=agent_inference.choose(db,f.agent.actor,objective="owner-calibration",route=ROUTE,
                    context="private",match_structure=True)
            return (selected["available"] and selected["structured"] and destination in (None,ROUTE)
                    and agent_memory_mail.current(db,request))
        return f,request,source,key,current

    def context(self, route,prompt,kw,source,operation):
        self.assertEqual(route,ROUTE)
        self.assertIn(SPEECH,prompt)
        rows=json.loads(prompt)["your_memory"]["recent_observations"]
        row,=[r for r in rows if r["id"]==source]
        self.assertEqual((row["source"],row["audience"],row["direction"]),
                         ("studio_calls","private_call","incoming"))
        self.assertEqual(set(actual_functions(kw)),{operation,"remember_reflection","write_notepad","local_file"})
        self.assertEqual(prompt.count("Review the Marigold controller calibration."),1)

    def native_resource(self,withdraw,aged=False,revoked=False):
        f,request,source,key,current=self.fixture("resources")
        entry,binding=agent_shared._offer("calibrate","Calibration check",dict(kind="host",grant="fixture-grant",host="fixture-host"),server="Lab")
        operation_request="mail-tool:"+key
        calls=[]
        def choose(route,prompt,**kw):
            self.context(route,prompt,kw,source,"use_resource")
            self.assertIn(entry["key"],actual_functions(kw)["use_resource"]["properties"]["choice"]["enum"])
            return agent_models.NativeTurn("",dict(id="fixture-resource",name="use_resource",
                arguments=dict(choice=entry["key"],purpose="Check calibration",arguments_json='{"build":"735"}'))),(30,10)
        def transport(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            data=req["data"]
            if req["action"]!="resource":
                return f.send(packet)
            self.assertEqual((req["workspace"],req["reference"]),f.scope[:2])
            self.assertEqual(data["action"],"host_request")
            self.assertEqual({k:v for k,v in data.items() if k!="operation"},
                dict(action="host_request",method="calibrate",arguments={"build":"735"},
                     purpose="Check calibration",grant="fixture-grant",host="fixture-host"))
            self.assertNotIn(SPEECH,str(data))
            calls.append(data)
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=dict(state="queued",id=6)))
        def verify():
            with f.agent.store() as db:
                self.assertTrue(agent_memory_mail.current(db,request))
        origin=agent_inference.infer
        def infer(*a,**kw):
            result=origin(*a,**kw)
            if withdraw:
                f.agent.consume_observations([source],retain=False)
            if revoked:
                with f.agent.store(write=True) as db:agent_inference.revoke(db,f.agent.actor,ROUTE)
            if aged:
                future=time.time()+3600
                with f.agent.store(write=True) as db:agent_memory.compact(db,int(future))
                self.enterContext(patch("time.time",return_value=future))
            return result
        f.model.side_effect=choose
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"_catalog",return_value=[(entry,binding)]),patch.object(agent_inference,"infer",side_effect=infer):
            result=agent_resource_turn.advance(f.agent,transport,dict(subject="Calibration",message=f.question,page={}),dict(route=ROUTE,effort="low"),dict(objective="owner-calibration"),operation_request,current=current,verify=verify,answer=lambda x:x,frame=agent_memory_mail.resume(f.agent,f.msg,request))
        self.assertEqual(result["state"],"completed" if withdraw or revoked else "waiting",result)
        self.assertEqual(len(calls),0 if withdraw or revoked else 1)
        self.assertEqual(f.model.call_count,2)
        self.assertFalse(f.delivered)
        self.assertIn(operation_request,agent_resource_turn.requests(key,request))

    def test_resource_current(self):self.native_resource(False)
    def test_resource_withdrawn_before_effect(self):self.native_resource(True)
    def test_resource_ordinary_aging_preserves_effect(self):self.native_resource(False,aged=True)
    def test_resource_revoked_grant_blocks_effect(self):self.native_resource(False,revoked=True)

    def native_app(self,withdraw,aged=False,revoked=False):
        f,request,source,key,current=self.fixture("apps")
        turn=agent_app_turn.Turn(f.agent,f.send,f.msg,dict(route=ROUTE,effort="low"),dict(objective="owner-calibration"),key,current)
        app=dict(id="forge",revision=1,native=False,provider="Lab",name="Builds")
        tool=dict(name="build_status",version="b"*64,approval="a"*64,title="Build status",description="Read build",inputSchema=dict(type="object",properties={"build":{"type":"string"}},required=["build"],additionalProperties=False),protocol={},form_ref="")
        def choose(route,prompt,**kw):
            self.context(route,prompt,kw,source,"call_app")
            return agent_models.NativeTurn("I selected the exact approved build.",dict(id="fixture-app",name="call_app",arguments=dict(arguments_json='{"build":"735"}'))),(30,10)
        f.model.side_effect=choose
        result=turn._decide("form",lambda:agent_app_tools.form(app,tool))
        self.assertEqual(result["state"],"ready",result)
        with f.agent.store() as db:
            saved=agent_inference.receipt(db,f.agent.actor,"mail-app-form:"+key)
            self.assertEqual(saved["state"],"completed")
            plan=saved["proposal"]
        self.assertEqual(plan["arguments"],{"build":"735"})
        self.assertNotIn(SPEECH,str(plan["arguments"]))
        if withdraw:
            f.agent.consume_observations([source],retain=False)
        if revoked:
            with f.agent.store(write=True) as db:agent_inference.revoke(db,f.agent.actor,ROUTE)
        if aged:
            future=time.time()+3600
            with f.agent.store(write=True) as db:agent_memory.compact(db,int(future))
            self.enterContext(patch("time.time",return_value=future))
        turn.evidence.append(dict(app=app["id"],revision=app["revision"],request_id="app-"+agent_store.digest([key,"read"]),approval=tool["approval"]))
        with ExitStack() as running:
            if withdraw or revoked:
                with self.assertRaisesRegex(ValueError,"private memory source changed" if withdraw else "current placement and model"):
                    turn._read("read",plan,running)
            else:
                task,offer=turn._read("read",plan,running)
                self.assertIn(f.provider_body,str(task))
        self.assertEqual(len(f.app_calls),0 if withdraw or revoked else 1)
        if not (withdraw or revoked):
            self.assertEqual(f.app_calls[0]["arguments"],{"build":"735"})
            self.assertNotIn(SPEECH,str(f.app_calls[0]))
        self.assertEqual(f.model.call_count,2)
        self.assertFalse(f.delivered)
    def test_app_current(self):self.native_app(False)
    def test_app_withdrawn_before_effect(self):self.native_app(True)
    def test_app_ordinary_aging_preserves_effect(self):self.native_app(False,aged=True)
    def test_app_revoked_grant_blocks_effect(self):self.native_app(False,revoked=True)

    def test_previous_native_action_is_one_exact_source(self):
        f,request,source,key,current=self.fixture("apps")
        turn=agent_app_turn.Turn(f.agent,f.send,f.msg,dict(route=ROUTE,effort="low"),dict(objective="owner-calibration"),key,current)
        prose="My preceding private calibration reasoning is limited to the exact build."
        app=dict(id="forge",revision=1,native=False)
        first=agent_app_tools.offer("",{"inspect:1":dict(action="describe",app=app,tool={"name":"build_status"})})
        def choose(route,prompt,**kw):
            self.context(route,prompt,kw,source,"select_app_operation")
            return agent_models.NativeTurn(prose,dict(id="fixture-select",name="select_app_operation",
                arguments=dict(choice="inspect:1",query=""))),(30,10)
        f.model.side_effect=choose
        self.assertEqual(turn._decide("find",lambda:(dict(choices={"inspect:1":"Build status"}),first))["state"],"ready")
        prior_id="model:mail-app-find:"+key
        prior=f.agent.open_observations([prior_id])["items"]
        self.assertEqual(len(prior),1)
        self.assertIn(prose,prior[0]["text"])
        follow=agent_app_tools.offer("",{})
        def answer(route,prompt,**kw):
            self.assertIn(SPEECH,prompt)
            body=json.loads(prompt)
            self.assertEqual(body["previous_action_text"]["source_id"],prior_id)
            self.assertEqual(prompt.count(prose),1)
            return agent_models.NativeTurn("No further action is needed."),(30,10)
        f.model.side_effect=answer
        result=turn._decide("form",lambda:(dict(choices={}),follow))
        self.assertEqual(result["state"],"completed")
        with f.agent.store() as db:
            data=agent_memory.pending(db,"mail-app-form:"+key)
            self.assertIn(prior_id,str(data))
        self.assertEqual(len(f.app_calls),0)
        self.assertEqual(f.model.call_count,3)

    def test_local_session_control_honors_pending_context_but_retains_settled_receipt(self):
        from studio import agent_session_controls as control
        f=setup_fixture(self,OwnerUnified())
        entry=dict(key="fixture-control",kind="local",method="sandbox_cancel")
        with f.agent.store(write=True) as db:
            db.execute("""CREATE TABLE agent_sandboxes(
                request TEXT PRIMARY KEY,nonce TEXT UNIQUE,generation TEXT,epoch INTEGER,
                position INTEGER,cents INTEGER,session TEXT DEFAULT '',cancel INTEGER DEFAULT 0,
                due INTEGER,lease TEXT,peak INTEGER DEFAULT 0)""")
            db.execute("INSERT INTO agent_sandboxes(request,due,lease) VALUES('sample',0,'')")
        def action(allowed):
            return agent_shared.use(f.agent,f.send,entry,"Cancel approved sample.",{},"fixture-cancel",
                current=lambda db:True,owner=True,before_submit=lambda db:allowed)
        with patch.object(control,"_offers",return_value=[(entry,{"request":"sample"})]):
            self.assertEqual(action(False),dict(state="held"))
            with f.agent.store() as db:
                self.assertEqual(db.execute("SELECT cancel FROM agent_sandboxes").fetchone()[0],0)
            first=action(True)
            self.assertEqual(first["state"],"succeeded")
            self.assertEqual(action(False),first)
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT cancel FROM agent_sandboxes").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_session_commands").fetchone()[0],1)
