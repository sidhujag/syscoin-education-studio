"""Parent helper metadata through real managed-session SDK shapes and a local transport."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from types import SimpleNamespace as NS
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_agents, cloud_session_api as reads, cloud_sessions, cloud_tools, cloud_voice
from studio import org_lineage, org_sessions, org_store as store
from tests import test_session_budgets as limits

try:
    import openai
    import httpx2
except ImportError:
    openai=None

SESSION="/v1/agents/sessions/$SESSION_ID"
BASE=SESSION+"/subagents"
SCOPE="/v1/agents/sessions/sess_one"
HELPER=SCOPE+"/subagents"
TURN=SCOPE+"/turns/root"


def call(path=BASE,ident="read_1",**arguments):
    return dict(name=reads.NAME,type="function_call",call_id=ident,turn_id="root",
                arguments=dict({"method":"GET","path":path},**arguments))


class Contract(TestCase):
    def test_discovered_templates_match_parser_and_exclude_writes_or_broader_reads(self):
        group=NS(enabled=True,max_concurrent_subagents=1)
        remote=NS(id="sess_one",agent=NS(id="parent",multi_agent=group,tools=[NS(**reads.schema())]))
        names={op["path"] for op in reads.operations()}
        self.assertEqual(names,{SESSION,BASE,BASE+"/$SUBAGENT_ID",
            *(prefix+suffix for prefix in (SESSION,BASE+"/$SUBAGENT_ID")
              for suffix in ("/turns","/turns/<turn_id>","/items","/turns/<turn_id>/items"))})
        for op in reads.operations():
            self.assertEqual(op["method"],"GET")
            path=op["path"].replace("<turn_id>","example")
            result=reads.arguments(remote,1,call(path)["arguments"])
            self.assertEqual(result.path,path)
        for path in (SESSION+"/artifacts",SESSION+"/turns/x/items/other",SESSION+"/traces",
                     SESSION+"/turns/answer?after=x",SESSION+"/events",SESSION+"/memory",
                     SESSION+"/items/",SESSION+"/turns/other%2Fitems",SESSION+"/turns/../items",
                     "/v1/agents/sessions/another/turns",BASE+"/child/turns/t/items/extra"):
            with self.subTest(path=path),self.assertRaises(ValueError):
                reads.arguments(remote,1,call(path)["arguments"])

    def test_exact_relative_route_allowlist(self):
        group=NS(enabled=True,max_concurrent_subagents=1)
        remote=NS(id="sess_one",agent=NS(id="parent",multi_agent=group,tools=[NS(**reads.schema())]))
        for path in (BASE,BASE+"/$SUBAGENT_ID",HELPER+"/child",BASE[3:]+"/child/turns/t2",
                     BASE+"/child/turns",BASE+"/child/items"):
            result=reads.arguments(remote,1,call(path)["arguments"])
            self.assertEqual(result,reads.Request("sess_one","parent",path))
        for path in ("https://api.openai.com"+BASE,"//elsewhere.invalid"+BASE,BASE+"?after=private",
                     BASE+"#id",BASE+"/../sessions",BASE+"/%2e",BASE+"/a%2fb",BASE+"/child/messages",
                     BASE+"/child/items/all",BASE+"/child/turns/t1/events",BASE+"/child/turns//t1",
                     BASE+"/child\n",BASE+"/child/",HELPER.replace("sess_one","other"),"/v1/agents/sessions",
                     "/v1/agents/memory_stores","/v1/responses",BASE+"/"+("a"*181),None):
            with self.subTest(path=path),self.assertRaises(ValueError):
                reads.arguments(remote,1,call(path)["arguments"])
        for kw in (dict(method="POST"),dict(method="DELETE"),dict(method="get"),dict(headers={}),
                   dict(body=""),dict(limit=100),dict(api_key="private"),dict(url=BASE)):
            with self.assertRaises(ValueError):
                reads.arguments(remote,1,call(**kw)["arguments"])
        for helpers in (0,2):
            with self.assertRaises(ValueError):
                reads.arguments(remote,helpers,call()["arguments"])
        remote.agent.tools=[]
        with self.assertRaises(ValueError):
            reads.arguments(remote,1,call()["arguments"])


@skipUnless(openai,"Needs the hosted SDK and local MockTransport")
class Managed(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{},clear=True))
        for method in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            check=self.enterContext(patch(method,side_effect=AssertionError("Offline only")))
            self.addCleanup(check.assert_not_called)
        original=cloud_agents.connection
        self.t=limits.TeamLimits()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.t.connect.side_effect=original
        self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=lambda **kw:
                          httpx2.Client(transport=httpx2.MockTransport(self.handle),**kw)))
        self.wire=[]
        self.events=[]
        self.failures=[]
        self.addCleanup(self.assertEqual,self.failures,[])
        self.loss=""
        self.hook=None
        self.override={}
        self.depth=0
        database=store.database

        @contextmanager
        def track(*args,**kwargs):
            with database(*args,**kwargs) as db:
                self.depth+=1
                try:
                    yield db
                finally:
                    self.depth-=1
        self.enterContext(patch.object(store,"database",track))
        self.child=dict(id="child",object="agent.session.subagent",parent_agent_id="parent",session_id="sess_one",
                        opened_at=100,closed_at=200,status="closed",name="Private nickname",
                        instructions=[dict(type="input_text",text="Private helper setup")])
        self.turn=dict(id="answer",object="agent.session.turn",session_id="sess_one",agent_id="agent2",
                       subagent_id="child",status="completed",created_at=101,started_at=102,completed_at=199)
        self.root=dict(self.turn,id="root",agent_id="parent",subagent_id=None,status="waiting",completed_at=None)
        self.past=dict(self.turn,id="prior",agent_id="parent",subagent_id=None)
        self.outputs=[dict(type="function_call_output",id="fn",call_id="previous",status="completed",
                           turn_id="root",output="Private notebook match")]
        self.items=[dict(type="message",id="answer1",role="assistant",turn_id="answer",status="completed",
                         phase="final_answer",content=[dict(type="output_text",text="Private helper output")])]

    def handle(self,request):
        try:
            self.assertEqual(self.depth,0)
            self.assertEqual(request.headers.get("openai-beta"),"agents=v1")
            self.assertEqual(request.url.host,"api.openai.com")
            path=request.url.path
            self.wire.append((request.method,path))
            if self.hook:
                self.hook(path)
            if request.method=="POST":
                body=json.loads(request.content)
                if path=="/v1/agents/sessions":
                    self.assertFalse(hasattr(self,"record"))
                    self.plan=deepcopy(body)
                    agent=body["agent"]
                    agent["id"]="parent"
                    for t in agent["tools"]:
                        if t["type"] in ("memory","history"):
                            t["store_id"]=t["type"]+"-one"
                    self.record=dict(body,id="sess_one",object="agent.session",status="in_progress",
                        created_at=self.t.f.now,last_active_at=self.t.f.now,vault_ids=[],required_actions=[])
                    self.record["spend_control"]["consumed"]=0
                    if self.loss=="create":
                        return httpx2.Response(502,json={"error":{"message":"Unknown"}})
                    return httpx2.Response(201,json=self.record)
                self.assertEqual(path,SCOPE+"/events")
                self.events.append((request.headers["idempotency-key"],body["events"]))
                if self.loss=="result":
                    return httpx2.Response(502,json={"error":{"message":"Unknown"}})
                return httpx2.Response(202,json={})
            self.assertEqual(request.method,"GET")
            if path=="/v1/agents/sessions":
                self.assertEqual(request.url.params["metadata[studio_request]"],self.record["metadata"]["studio_request"])
                return httpx2.Response(200,json=dict(object="list",data=[self.record],has_more=False))
            pages={HELPER:[self.child],HELPER+"/child/turns":[self.turn],HELPER+"/child/items":self.items,
                   HELPER+"/child/turns/answer/items":self.items,SCOPE+"/turns":[self.root,self.past],
                   SCOPE+"/items":self.outputs,TURN+"/items":self.outputs,SCOPE+"/turns/prior/items":self.outputs}
            if path in pages:
                self.assertEqual(dict(request.url.params),{"limit":"8","order":"desc"})
                default=dict(object="list",data=pages[path],has_more=False)
            else:
                self.assertFalse(request.url.params)
                default={SCOPE:self.record,TURN:self.root,SCOPE+"/turns/prior":self.past,HELPER+"/child":self.child,
                         HELPER+"/child/turns/answer":self.turn}[path]
            response=self.override.get(path,default)
            if isinstance(response,httpx2.Response):
                return response
            return httpx2.Response(200,json=response)
        except BaseException as e:
            self.failures.append(str(e))
            raise

    def begin(self,helpers=1):
        self.t.configure(20,team_caps={"engineering":20})
        with patch.dict(limits.TASK,helpers=helpers):
            self.t.stage()
        self.assertTrue(self.t.tick())
        self.assertEqual(self.plan["spend_control"],{"limit":20})
        tools=[t for t in self.plan["agent"]["tools"] if t.get("name")==reads.NAME]
        self.assertEqual(tools,[reads.schema()] if helpers else [])
        self.assertEqual(self.t.overview()["reserved"],20)
        self.wire.clear()

    def ask(self,*calls,after=6):
        self.record.update(status="requires_action",required_actions=list(calls))
        self.assertTrue(self.t.tick(after))

    def result(self):
        output={}
        for event in self.events[-1][1]:
            value=json.loads(event["output"]) if event["success"] else {"error":event["error"]}
            self.assertEqual(("error" in event,"output" in event),(not event["success"],event["success"]))
            self.assertEqual((event["type"],event["turn_id"],event["success"]),
                             ("agent.session.input.tool_result","root","error" not in value))
            output[event["call_id"]]=value
        return output

    def test_exact_example_uses_current_session_and_hides_setup(self):
        self.begin()
        self.ask(call(BASE+"/$SUBAGENT_ID"))
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN),("GET",HELPER),
                                    ("GET",HELPER+"/child"),("POST",SCOPE+"/events")])
        self.assertEqual(self.result()["read_1"],dict(id="child",status="closed",opened_at=100,closed_at=200))
        self.assertNotIn("Private",json.dumps(self.events))
        self.assertEqual(self.t.overview()["reserved"],20)

    def test_discovery_uses_current_turn_and_replays_without_an_extra_poll(self):
        self.begin()
        self.loss="result"
        self.ask(call(SESSION))
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN),("POST",SCOPE+"/events")])
        metadata=self.result()["read_1"]
        self.assertEqual(metadata["operations"],list(reads.operations()))
        self.assertEqual(metadata["current_turn"],dict(id="root",status="waiting",created_at=101,started_at=102))
        self.assertNotIn("sess_one",json.dumps(metadata))
        self.loss=""
        self.wire.clear()
        self.ask(call(SESSION),after=20)
        self.assertEqual(self.events[0],self.events[1])
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_session_reads").fetchone()[0],1)

    def test_parent_receipts_keep_tool_status_without_arguments_or_bodies(self):
        self.begin()
        self.outputs.extend([
            dict(self.outputs[0],id="failed",status="failed",error="Private reason",output=None),
            dict(self.outputs[0],id="foreign",session_id="another"),
            dict(self.outputs[0],id="nested",subagent_id="child"),
            dict(type="command_execution",id="check",turn_id="prior",status="completed",command="Private",
                 cwd="Private",output="Private",exit_code=17),
            dict(type="function_call",turn_id="root",status="completed",id="req",name="Private",
                 call_id="previous",arguments={"source":"Private"}),
            dict(type="reasoning",id="hidden",turn_id="root",summary=[]),
            dict(type="web_search_call",id="query",turn_id="root",status="completed",
                 action=dict(type="search",query="Private"))])
        self.ask(call(SESSION+"/turns"),call(SESSION+"/turns/prior","previous"),
                 call(SESSION+"/items","receipts"),call(SESSION+"/turns/root/items","now"))
        results=self.result()
        self.assertEqual(results["read_1"]["data"][1],results["previous"])
        self.assertEqual([row["id"] for row in results["now"]["data"]],["fn","failed","query"])
        self.assertEqual(results["receipts"]["data"][2],dict(id="check",turn_id="prior",status="completed",
                         type="command_execution",exit_code=17))
        self.assertEqual(results["now"]["data"][1],dict(id="failed",turn_id="root",status="failed",
                         type="function_call_output",call_id="previous"))
        self.assertNotIn("Private",json.dumps(results))
        self.assertNotIn(("GET",HELPER),self.wire)
        self.assertEqual(self.wire.count(("GET",SCOPE+"/turns")),1)
        self.assertEqual(self.wire.count(("GET",TURN)),1)
        with self.t.db() as db:
            self.assertNotIn("Private",str([tuple(row) for row in db.execute("SELECT * FROM org_session_reads")]))

    def test_helper_items_are_bound_to_the_listed_turn_and_preserve_unknown_exits(self):
        self.begin()
        command=dict(type="command_execution",turn_id="answer",id="slow",status="in_progress",
                     command="Private",output="Private",exit_code=0)
        self.items.extend([command,dict(command,id="unknown",status="completed",exit_code=None),
                           dict(command,id="exit",status="completed",exit_code=0),
                           dict(command,id="foreign",turn_id="another"),dict(command,id="outside",subagent_id="other"),
                           dict(self.outputs[0],turn_id="answer")])
        path=BASE+"/$SUBAGENT_ID/turns/answer/items"
        self.ask(call(path),call(path,"twice"),call(BASE+"/child/turns/other/items","unknown"))
        result=self.result()
        self.assertIn("error",result["unknown"])
        rows=result["read_1"]["data"]
        self.assertEqual([r["id"] for r in rows],["answer1","slow","unknown","exit"])
        self.assertNotIn("exit_code",rows[1])
        self.assertNotIn("exit_code",rows[2])
        self.assertEqual(rows[3]["exit_code"],0)
        self.assertEqual(result["read_1"],result["twice"])
        self.assertNotIn("Private",json.dumps(result))
        self.assertEqual(self.wire.count(("GET",HELPER+"/child/turns/answer/items")),1)
        self.assertNotIn(("GET",HELPER+"/child/turns/other/items"),self.wire)

    def test_unknown_parent_turn_does_not_reach_the_sdk(self):
        self.begin()
        self.ask(call(SESSION+"/turns/root"),call(SESSION+"/turns/child/items","other"))
        self.assertEqual(self.result()["read_1"]["id"],"root")
        self.assertIn("error",self.result()["other"])
        self.assertNotIn(("GET",SCOPE+"/turns/child/items"),self.wire)

    def test_foreign_parent_turn_page_is_not_delivered(self):
        self.begin()
        self.past["agent_id"]="someone_else"
        self.ask(call(SESSION+"/turns/prior/items"))
        self.assertFalse(self.events)
        self.assertNotIn(("GET",SCOPE+"/turns/prior/items"),self.wire)

    def test_mixed_history_only_projects_the_parent_and_avoids_pagination(self):
        self.begin()
        self.override[SCOPE+"/turns"]=dict(object="list",data=[self.root,self.turn,self.past],
                                           has_more=True,last_id="prior")
        self.outputs.extend([self.items[0],dict(self.outputs[0],turn_id="answer",id="unrelated")])
        self.ask(call(SESSION+"/turns"),call(SESSION+"/items","items"),
                 call(SESSION+"/turns/answer/items","child"))
        result=self.result()
        self.assertEqual([r["id"] for r in result["read_1"]["data"]],["root","prior"])
        self.assertEqual([r["id"] for r in result["items"]["data"]],["fn"])
        self.assertTrue(result["items"]["has_more"])
        self.assertIn("error",result["child"])
        self.assertEqual(self.wire.count(("GET",SCOPE+"/turns")),1)
        self.assertNotIn(("GET",SCOPE+"/turns/answer/items"),self.wire)

    def test_stop_while_inspecting_an_earlier_turn_prevents_the_items_request(self):
        self.begin()
        self.hook=lambda path:self.t.f.stop() if path==SCOPE+"/turns" else None
        self.ask(call(SESSION+"/turns/prior/items"))
        self.assertNotIn(("GET",SCOPE+"/turns/prior/items"),self.wire)
        self.assertFalse(any(e[1][0]["type"].endswith("tool_result") for e in self.events))

    def lookup(self,db,query,actor="rpc",inputs=None,*,notes_only=False):
        return cloud_tools.search(db,store.member(db,actor),query,None,inputs or org_lineage.Inputs(),
                                  [],self.t.f.now,notes_only=notes_only)

    def completed(self,actor="rpc"):
        with patch.dict(limits.TASK,title="Private title",brief="Private brief"):
            key=self.t.stage(actor)
        with self.t.db() as db:
            prior=self.t.f.now-2*store.DAY
            note=store.remember(db,prior,actor,"personal",store.member(db,actor),"note",
                                "Private result "+str(key),"Private text "+str(key),"Private source")
            db.execute("""UPDATE org_sessions SET state='completed',note=?,answer='Private answer',
                spent=0,created=?,started=?,updated=?,session=? WHERE id=?""",
                (note,prior,prior,prior,"provider_"+str(key),key))
        return key,note

    def test_local_history_is_actor_only_bounded_and_allows_one_older_task(self):
        self.t.configure()
        first,_=self.completed()
        other,_=self.completed("engineering")
        for _ in range(8):
            self.completed()
        with self.t.db() as db:
            recent=self.lookup(db,"@tasks")["tasks"]
            self.assertEqual(len(recent),8)
            self.assertEqual([r["id"] for r in recent],list(range(10,2,-1)))
            single=self.lookup(db,"@tasks:"+str(first))["tasks"]
            self.assertEqual(single,[dict(id=first,kind="review",status="completed",created_at=self.t.f.now-2*store.DAY,
                           requested_cents=20,reported_cents=0,helper_limit=0,helpers_used=0)])
            for actor,key in (("rpc",other),("engineering",first),("coordinator",first),("rpc",79)):
                self.assertEqual(self.lookup(db,"@tasks:"+str(key),actor),{"matches":[],"tasks":[]})
            self.assertNotIn("Private",json.dumps(recent))
            self.assertNotIn("provider_",json.dumps(single))
            self.assertEqual(self.lookup(db,"@tasks",notes_only=True),[])
            for query in ("@tasks:rpc","@tasks:0","@tasks:1,2","@tasks:1:other","@tasks:"+"3"*22):
                self.assertIn("error",self.lookup(db,query))
        self.assertEqual(self.wire,[])

    def test_tasks_disappear_on_withdrawal_or_changed_project_scope(self):
        from studio import org_coordination
        self.t.configure()
        key,note=self.completed()
        with self.t.db() as db:
            project=org_coordination.create(db,self.t.f.now,dict(title="Private assignment",
                       body="Check the example.",track="joint"))["project_id"]
            db.execute("INSERT INTO org_brief_links SELECT 'event',event_id,? FROM org_sessions WHERE id=?",
                       (project,key))
            limited=org_lineage.Inputs()
            limited.scope=set()
            self.assertEqual(self.lookup(db,"@tasks",inputs=limited)["tasks"],[])
            inputs=org_lineage.Inputs()
            self.assertEqual(self.lookup(db,"@tasks",inputs=inputs)["tasks"][0]["id"],key)
            self.assertEqual(inputs.sessions,[(key,"completed")])
            self.assertTrue(inputs.current(db,self.t.f.now))
            db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?",(self.t.f.now,note))
            self.assertFalse(inputs.current(db,self.t.f.now))
            self.assertEqual(self.lookup(db,"@tasks")["tasks"],[])
            self.assertEqual(self.lookup(db,"@tasks:"+str(key))["tasks"],[])

    def test_task_history_requires_a_current_same_sector_member_and_configured_workspace(self):
        with self.t.db() as db:
            self.assertEqual(self.lookup(db,"@tasks"),{"matches":[],"tasks":[]})
        self.t.configure()
        self.completed()
        with self.t.db() as db:
            actor=store.member(db,"rpc")
            self.assertEqual(len(reads.tasks(db,actor,"@tasks",org_lineage.Inputs(),self.t.f.now)["tasks"]),1)
            stale=dict(actor,sector="marketing")
            self.assertEqual(reads.tasks(db,stale,"@tasks",org_lineage.Inputs(),self.t.f.now),{"tasks":[]})
            store.retire(db,self.t.f.now,actor,"New assignment",True,owner=True)
            self.assertEqual(reads.tasks(db,actor,"@tasks",org_lineage.Inputs(),self.t.f.now),{"tasks":[]})

    def test_shared_voice_and_simulations_never_receive_personal_task_receipts(self):
        self.t.configure()
        key,_=self.completed()
        with self.t.db() as db:
            member=store.member(db,"rpc")
            private=cloud_voice._memory(db,member,"@tasks",self.t.f.now,None,False)
            self.assertEqual(private["tasks"][0]["id"],key)
            for query in ("@tasks","@tasks:"+str(key)):
                shared=cloud_voice._memory(db,member,query,self.t.f.now,None,True)
                self.assertNotIn("tasks",shared)
                self.assertNotIn("Private",json.dumps(shared))
            db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
            self.assertEqual(self.lookup(db,"@tasks"),{"matches":[]})
            self.assertEqual(reads.tasks(db,member,"@tasks",org_lineage.Inputs(),self.t.f.now),{"tasks":[]})

    def test_managed_task_history_uses_search_only_and_respects_its_saved_note(self):
        self.t.configure()
        prior,note=self.completed()
        self.begin(0)
        lookup=dict(call(ident="local"),name="search_studio",arguments={"query":"@tasks"})
        self.ask(lookup)
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        receipts=self.result()["local"]["tasks"]
        self.assertEqual([r["id"] for r in receipts],[prior+1,prior])
        self.assertIsNone(receipts[0]["reported_cents"])
        self.assertIsNone(receipts[0]["helpers_used"])
        self.assertEqual(receipts[1]["reported_cents"],0)
        self.assertNotIn("Private",json.dumps(receipts))
        self.ask(lookup)
        self.assertEqual(self.events[0],self.events[1])
        with self.t.db() as db:
            job=db.execute("SELECT * FROM org_sessions WHERE id=?",(prior+1,)).fetchone()
            self.assertEqual(org_sessions.references(db,job),[note])
            self.assertTrue(org_sessions.valid(db,job,self.t.f.now,self.t.f.swarm))
            db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?",(self.t.f.now,note))
            self.assertFalse(org_sessions.valid(db,job,self.t.f.now,self.t.f.swarm))
        self.assertEqual(self.t.overview()["reserved"],20)

    def test_list_and_turn_routes_share_bounded_pages_and_reveal_only_final_metadata(self):
        self.begin()
        message=self.items[0]
        self.items.extend([dict(message,id="other",turn_id="different"),dict(message,id="user",role="user"),
                           dict(message,id="unfinished",status="in_progress"),dict(message,id="chat",phase="commentary"),
                           dict(type="reasoning",id="r",turn_id="answer",summary=[]),
                           dict(type="function_call_output",id="fn",call_id="c",turn_id="answer",output="Private")])
        self.ask(call(),call(BASE+"/child/turns","read_2"),
                 call(BASE+"/child/turns/answer","read_3"),call(BASE+"/child/items","read_4"))
        results=self.result()
        self.assertEqual(results["read_1"]["data"][0]["id"],"child")
        self.assertEqual(results["read_2"]["data"],[results["read_3"]])
        self.assertEqual(results["read_3"],dict(id="answer",status="completed",created_at=101,
                                                 started_at=102,completed_at=199))
        self.assertEqual(results["read_4"]["data"],[dict(id="answer1",turn_id="answer",status="completed")])
        self.assertEqual(self.wire.count(("GET",HELPER+"/child/turns")),1)
        self.assertNotIn("Private",json.dumps(results))

    def test_no_helper_task_has_no_tool_and_an_invented_call_never_reads(self):
        self.begin(0)
        self.assertNotIn("multi_agent",self.plan["agent"])
        self.assertNotIn(reads.NAME,json.dumps(self.plan))
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual(self.events[0][1][0]["type"],"agent.session.input.cancel")

    def test_other_or_ambiguous_helpers_cannot_be_selected(self):
        self.begin()
        self.override[HELPER]=dict(object="list",has_more=False,data=[self.child,
            dict(self.child,id="child_2"),dict(self.child,id="nested",parent_agent_id="child")])
        self.ask(call(),call(BASE+"/$SUBAGENT_ID","ambiguous"),call(BASE+"/nested","nested"),
                 call(BASE+"/not_here","missing"))
        result=self.result()
        self.assertEqual([x["id"] for x in result["read_1"]["data"]],["child","child_2"])
        for ident in ("ambiguous","nested","missing"):
            self.assertIn("error",result[ident])
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN),("GET",HELPER),("POST",SCOPE+"/events")])

    def test_no_following_next_page_and_no_guessing_a_placeholder(self):
        self.begin()
        self.override[HELPER]=dict(object="list",has_more=True,data=[self.child],last_id="child")
        self.ask(call(),call(BASE+"/$SUBAGENT_ID","other"))
        self.assertTrue(self.result()["read_1"]["has_more"])
        self.assertIn("error",self.result()["other"])
        self.assertEqual(self.wire.count(("GET",HELPER)),1)

    def test_no_result_for_foreign_or_unadvertised_turn(self):
        self.begin()
        self.root["subagent_id"]="unrelated"
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN),("POST",SCOPE+"/events")])
        self.assertEqual(self.events[0][1][0]["type"],"agent.session.input.cancel")

    def test_no_other_session_data_even_when_sdk_replies_with_the_requested_id(self):
        self.begin()
        self.override[HELPER+"/child"]=dict(self.child,session_id="another")
        self.ask(call(BASE+"/child"))
        self.assertEqual(self.events,[])
        with self.t.db() as db:
            row=db.execute("SELECT * FROM org_session_reads").fetchone()
            self.assertIn("error",json.loads(row["output"]))
            self.assertNotIn("another",str(tuple(row)))
            self.assertNotIn("Private",str(tuple(row)))

    def test_tool_inventory_cap_duplicate_and_reused_call_ids(self):
        self.begin()
        remote=NS(id="sess_one",agent=NS(id="parent",multi_agent=NS(enabled=True,max_concurrent_subagents=1),
            tools=[NS(**reads.schema())]))
        for choices in ([call(),call()],[call(ident="c"+str(n)) for n in range(5)],
                        [call(BASE+"/../secret")],[call(headers={})],
                        [dict(call(),subagent_id="child")],[dict(call(),caller={"type":"program"})],
                        [call(),dict(call(ident="next"),turn_id="other")]):
            remote.required_actions=[NS(**choice) for choice in choices]
            self.assertFalse(cloud_agents._pending(remote,helpers=1))
        self.ask(call())
        self.assertIn("read_1",self.result())
        self.wire.clear()
        self.ask(call(BASE+"/child"))
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual(self.events[-1][1][0]["type"],"agent.session.input.cancel")

    def test_lost_tool_result_uses_same_outputs_and_key_across_cold_worker(self):
        self.begin()
        self.loss="result"
        self.ask(call(),call(BASE+"/child","second"))
        first=self.events[0]
        self.wire.clear()
        self.loss=""
        self.child.update(status="active",closed_at=None)
        self.t.service=NS(**vars(self.t.service))
        self.t.service.swarm=NS(**vars(self.t.service.swarm))
        self.ask(call(BASE+"/child","second"),call(),after=20)
        self.assertEqual(self.events,[first,first])
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual(self.result()["second"]["status"],"closed")
        with self.t.db() as db:
            rows=list(db.execute("SELECT * FROM org_session_reads"))
            self.assertEqual(len(rows),2)
            self.assertNotIn("Private",str([tuple(r) for r in rows]))

    def test_lost_create_is_bound_by_metadata_before_first_read(self):
        self.loss="create"
        self.begin()
        self.loss=""
        self.ask(call(),after=20)
        self.assertEqual(self.wire,[("GET","/v1/agents/sessions")])
        self.assertEqual(self.events,[])
        self.ask(call())
        self.assertEqual(self.result()["read_1"]["data"][0]["id"],"child")

    def test_independent_remote_read_ceiling_survives_polls(self):
        self.begin()
        for n in range(2):
            self.ask(*(call(ident="read_"+str(n*4+i)) for i in range(4)))
            self.assertEqual(len(self.result()),4)
        self.wire.clear()
        self.ask(call(ident="ninth"))
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual(self.events[-1][1][0]["type"],"agent.session.input.cancel")
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_session_reads").fetchone()[0],8)

    def test_closing_allowance_during_helper_list_blocks_the_next_read(self):
        self.begin()
        self.hook=lambda path:self.t.configure(0) if path==HELPER else None
        self.ask(call(BASE+"/child"))
        self.assertNotIn(("GET",HELPER+"/child"),self.wire)
        self.assertEqual([e[1][0]["type"] for e in self.events],["agent.session.input.cancel"])

    def test_disabling_studio_during_the_last_read_withholds_the_answer(self):
        self.begin()
        self.hook=lambda path:self.t.f.update("UPDATE org_control SET enabled=0,epoch=epoch+1") if path==HELPER else None
        self.ask(call())
        self.assertIn(("GET",HELPER),self.wire)
        self.assertEqual([e[1][0]["type"] for e in self.events],["agent.session.input.cancel"])

    def test_reclaimed_lease_never_submits_a_result_with_the_old_token(self):
        self.begin()
        self.hook=lambda path:self.t.f.update("UPDATE org_sessions SET token='successor'") if path==TURN else None
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN)])
        self.assertFalse(self.events)

    def test_rotated_key_during_helper_lookup_cancels_without_further_reads(self):
        self.begin()
        def rotate(path):
            if path==HELPER:
                self.t.revision+=1
        self.hook=rotate
        self.ask(call(BASE+"/child"))
        self.assertEqual(self.wire,[("GET",SCOPE),("GET",TURN),("GET",HELPER),("POST",SCOPE+"/events")])
        self.assertEqual([e[1][0]["type"] for e in self.events],["agent.session.input.cancel"])

    def test_key_removed_during_session_poll_permits_only_cancellation(self):
        self.begin()
        def remove(path):
            if path==SCOPE:
                self.t.service.vault.metadata=lambda:dict(revision=self.t.revision,configured=False)
        self.hook=remove
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual([e[1][0]["type"] for e in self.events],["agent.session.input.cancel"])

    def test_late_rotation_keeps_unconfirmed_marker_and_no_delivery(self):
        self.begin()
        def rotate(path):
            if path==HELPER+"/child":
                self.t.revision+=1
        self.hook=rotate
        self.ask(call(BASE+"/child"))
        self.assertEqual([e[1][0]["type"] for e in self.events],["agent.session.input.cancel"])
        with self.t.db() as db:
            result=json.loads(db.execute("SELECT output FROM org_session_reads").fetchone()[0])
            self.assertEqual(set(result),{"error"})

    def test_successful_get_with_project_limit_prevents_immediate_detail_request(self):
        self.begin()
        self.override[HELPER]=httpx2.Response(200,json=dict(object="list",has_more=False,data=[self.child]),
            headers={"x-ratelimit-remaining-project-tokens":"0","x-ratelimit-reset-project-tokens":"99s"})
        self.ask(call(BASE+"/child"))
        self.assertFalse(self.events)
        self.assertNotIn(("GET",HELPER+"/child"),self.wire)
        self.assertFalse(self.t.tick(98))

    def test_maximum_spend_blocks_helper_reads_even_when_root_waits(self):
        self.begin()
        self.record["spend_control"]["consumed"]=20
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE),("POST",SCOPE+"/events")])
        self.assertEqual(self.events[0][1][0]["type"],"agent.session.input.cancel")
        self.assertEqual(self.t.overview()["reserved"],20)

    def test_rate_limited_read_observes_backoff_and_never_repeats_an_unknown_get(self):
        self.begin()
        self.override[HELPER]=httpx2.Response(429,headers={"Retry-After":"120"},
                                              json={"error":{"message":"Private retry reason"}})
        self.ask(call())
        self.assertFalse(self.events)
        self.assertFalse(self.t.tick(119))
        self.ask(call(),after=2)
        self.assertEqual(self.wire.count(("GET",HELPER)),1)
        self.assertIn("error",self.result()["read_1"])
        self.assertNotIn("Private",json.dumps(self.events))

    def test_mixed_batch_may_reorder_but_cannot_change_its_other_call(self):
        self.begin()
        search=dict(call(ident="local"),name="search_studio",arguments={"query":"Engineering manager"})
        self.ask(call(),search)
        first=self.events[-1]
        self.assertEqual(set(self.result()),{"read_1","local"})
        self.ask(search,call())
        self.assertEqual(first,self.events[-1])
        self.ask(dict(search,arguments={"query":"Community manager"}),call())
        self.assertEqual(self.events[-1][1][0]["type"],"agent.session.input.cancel")
        self.assertEqual(self.wire.count(("GET",HELPER)),1)

    def test_failed_read_cannot_change_to_a_local_search_with_same_call_id(self):
        self.begin()
        self.override[HELPER]=httpx2.Response(502,json={"error":{"message":"unconfirmed"}})
        self.ask(call())
        self.assertFalse(self.events)
        self.ask(dict(call(),name="search_studio",arguments={"query":"Engineering manager"}),after=20)
        self.assertEqual(self.events[-1][1][0]["type"],"agent.session.input.cancel")

    def test_no_lookup_when_actor_retires_after_root_receipt(self):
        self.begin()
        def retire(path):
            if path==TURN:
                with self.t.db() as db:
                    store.retire(db,self.t.f.now,store.member(db,"rpc"),"New assignment",True,owner=True)
        self.hook=retire
        self.ask(call())
        self.assertNotIn(("GET",HELPER),self.wire)
        self.assertFalse(any(e[1][0]["type"].endswith("tool_result") for e in self.events))

    def test_changed_session_metadata_never_unlocks_helper_data(self):
        self.begin()
        self.record["metadata"]["studio_request"]="other"
        self.ask(call())
        self.assertEqual(self.wire,[("GET",SCOPE)])
        self.assertFalse(self.events)

    def test_cost_or_capacity_can_change_between_two_reads(self):
        self.begin()
        self.hook=lambda path:self.t.f.update("UPDATE org_sessions SET peak_cents=20") if path==TURN else None
        self.ask(call())
        self.assertNotIn(("GET",HELPER),self.wire)
        self.assertEqual(self.events[-1][1][0]["type"],"agent.session.input.cancel")

    def test_nonexistent_turn_is_never_requested_and_unrelated_items_are_not_evidence(self):
        self.begin()
        self.ask(call(BASE+"/child/turns/outside"))
        self.assertIn("error",self.result()["read_1"])
        self.assertNotIn(("GET",HELPER+"/child/turns/outside"),self.wire)
        self.turn["subagent_id"]="other"
        self.events.clear()
        self.ask(call(BASE+"/child/items","new"))
        self.assertNotIn(("GET",HELPER+"/child/items"),self.wire)
        self.assertFalse(self.events)
