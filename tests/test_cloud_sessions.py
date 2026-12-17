"""Two actual cloud workers, disposable Postgres, official SDK using only MockTransport."""
from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase, SkipTest
from unittest.mock import patch

from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply
from studio import cloud_sessions, cloud_briefing, org_store, org_sessions

try:
    import openai
    import httpx2
except ImportError:
    raise SkipTest("Install the cloud worker's OpenAI SDK for isolated session tests.")


class Sessions(TestCase):
    def setUp(self):
        f=self.f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.transport
        f.setUp()
        self.now=f.now
        self.path=f.worker.swarm.db_path
        self.requests=[]
        self.plans=[]
        self.sessions=[]
        self.task=dict(kind="review",brief="Check the readme and diagram separately.",
                       title="Review the quickstart",helpers=1,cents=25,verify="",targets=[])
        self.answer="Use eight decimals for the example."
        self.remote_status="idle"
        self.started=None
        self.lose=False
        self.second_session=False
        self.wire=[]
        self.errors=[]
        self.notes={}
        self.refuse=None
        self.tool_results=[]
        self.steered={}
        self.keys_sent=[]
        self.lose_steer=False
        self.idle_race=False
        self.steer=None
        self.quality=dict(task_id=0,outcome="",reason="",complete=False,evidence=[],route="",cents=0)
        self.on_poll=None
        self.api=self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=self.client))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No external calls")))
        self.addCleanup(self.assertEqual,self.errors,[])

    def client(self,**kw):
        return httpx2.Client(transport=httpx2.MockTransport(self.handle),**kw)

    def handle(self,request):
        try:
            self.assertEqual(request.headers["openai-beta"],"agents=v1")
            self.assertEqual(request.url.host,"api.openai.com")
            if request.url.path.startswith("/v1/agents/memory_stores/"):
                path=request.url.path.split("/")
                records=self.notes.get(path[4],[])
                if path[-1]=="notes":
                    return httpx2.Response(200,json=dict(data=records,has_more=False,object="list"))
                return httpx2.Response(200,json=next(r for r in records if r["id"]==path[-1]))
            path=request.url.path.removeprefix("/v1/agents/sessions")
            self.wire.append((request.method,path))
            if not path and request.method=="POST":
                if self.refuse:
                    return httpx2.Response(self.refuse,json={"error":{"message":"Private fixture detail"}})
                body=json.loads(request.content)
                self.plans.append(body)
                self.assertTrue(0<body["spend_control"]["limit"]<=100)
                i=len(self.plans)
                for item in body["agent"]["tools"]:
                    if item["type"] in ("history","memory"):
                        item.setdefault("store_id",item["type"]+"-member-"+str(i))
                record=dict(body,id="sess_"+str(i),object="agent.session",status="in_progress",
                     required_actions=[],vault_ids=[],created_at=self.now,last_active_at=self.now)
                if body.get("events"):
                    event,=body["events"]
                    self.assertEqual(event["type"],"agent.session.input.set_outcome")
                    record["outcome"]=dict(event["outcome"],id="outcome_"+str(i),
                                           remaining_iterations=event["outcome"]["max_iterations"])
                record["spend_control"]["consumed"]=getattr(self,"provisional_cost",None)
                self.sessions.append(record)
                if self.started:
                    self.started()
                if self.lose:
                    return httpx2.Response(502,json={"error":{"message":"Lost response after commit"}})
                return httpx2.Response(201,json=record)
            if not path:
                nonce=request.url.params["metadata[studio_request]"]
                rows=[s for s in self.sessions if s["metadata"]["studio_request"]==nonce]
                return httpx2.Response(200,json=dict(data=rows,has_more=False,object="list"))
            ident=path.split("/")[1]
            record=next(s for s in self.sessions if s["id"]==ident)
            if path.endswith("/evaluations"):
                outcome=record["outcome"]
                self.assertEqual(path,f"/{ident}/outcomes/{outcome['id']}/evaluations")
                rows=[dict(id="eval_1",session_id=ident,outcome_id=outcome["id"],turn_id="root",
                           iteration=1,status="completed",verdict="pass")]
            elif path.endswith("/subagents"):
                rows=[]
            elif path.endswith("/turns"):
                rows=[dict(id="root",session_id=ident,status="completed",subagent_id=None),
                      dict(id="child",session_id=ident,status="completed",subagent_id="helper")]
                if self.idle_race:
                    rows.insert(0,dict(id="root2",session_id=ident,status="completed",subagent_id=None))
            elif path.endswith("/items"):
                def message(turn,text,phase="final_answer"):
                    return dict(id="msg",turn_id=turn,status="completed",role="assistant",phase=phase,
                                type="message",content=[dict(type="output_text",text=text)])
                rows=[message("child","[1 yes] Precision. Independently rendered 1.20000000 SYS."),message("root","Thinking.","commentary"),
                      message("root",self.answer),
                      dict(type="web_search_call",id="web",status="completed",action=dict(type="search")),
                      dict(type="web_search_call",id="web-open",status="completed",action=dict(type="open_page")),
                      dict(type="web_search_call",id="web-lost",status="incomplete",action=dict(type="search")),
                      dict(type="command_execution",id="cmd")]
                if self.idle_race:
                    rows.insert(0,message("root2","Rechecked the correction with a second fixture."))
                if not self.lose_steer:
                    for i,events in enumerate(reversed(self.steered.values())):
                        text=events[0]["input"][0]["content"][0]["text"]
                        if getattr(self,"history_gap",False):
                            text="A different direction"
                        rows.append(dict(id=f"direction_{i}",status="completed",type="message",role="user",
                            turn_id="root2" if self.idle_race else "root",
                            content=[dict(type="input_text",text=text)]))
            elif path.endswith("/events"):
                events=json.loads(request.content)["events"]
                if events[0]["type"]=="agent.session.input.clear_outcome":
                    record.pop("outcome",None)
                    return httpx2.Response(202,json={})
                elif events[0]["type"]=="agent.session.input.tool_result":
                    self.tool_results.extend(events)
                elif events[0]["type"]=="agent.session.input.computer_use_approval_request_result":
                    self.browser_events.extend(events)
                    if getattr(self,"lost_browser",False):
                        return httpx2.Response(502,json={"error":{"message":"Lost reply to browser"}})
                    self.remote_status="in_progress"
                    return httpx2.Response(202,json={})
                elif events[0]["type"]=="agent.session.input.message":
                    key=request.headers["idempotency-key"]
                    self.keys_sent.append(key)
                    self.assertEqual(self.steered.setdefault(key,events),events)
                    if self.lose_steer:
                        return httpx2.Response(502,json={"error":{"message":"Ack lost"}})
                    return httpx2.Response(202,json={})
                else:
                    self.assertEqual(events,[{"type":"agent.session.input.cancel"}])
                self.remote_status="idle"
                return httpx2.Response(202,json={})
            else:
                if self.on_poll:
                    self.on_poll()
                return httpx2.Response(200,json=dict(record,status=self.remote_status,
                       spend_control=dict(limit=record["spend_control"]["limit"],consumed=getattr(self,"final_cost",9)),
                       usage=dict(input_tokens=208,output_tokens=20,total_tokens=228,
                            input_tokens_details=dict(cached_tokens=128))))
            return httpx2.Response(200,json=dict(data=rows,has_more=False,object="list"))
        except Exception as e:
            self.errors.append(str(e)[:220])
            raise

    def transport(self,*args,**kwargs):
        conn=dispatch.SharedDispatch.transport(self.f,*args,**kwargs)
        original=conn.request.side_effect
        def send(method,path,*,body,headers):
            original(method,path,body=body,headers=headers)
            packet=json.loads(body)
            self.requests.append(dict(packet,input=dispatch.turn_input(packet)))
            doc=json.loads(conn.getresponse.return_value.getvalue())
            part=doc["output"][-1]["content"][0]
            fields=packet["text"]["format"]["schema"]["properties"]
            if "management" not in fields:
                obj=json.loads(part["text"])
                obj.pop("management",None)
                obj.pop("team_lesson",None)
                part["text"]=json.dumps(obj)
            if "task" in fields:
                task=self.task
                if "followup" in fields["task"]["properties"]:
                    task=dict(followup=0,**task) if "followup" not in task else task
                part["text"]=json.dumps(dict(json.loads(part["text"]),task=task))
            if "quality" in fields:
                part["text"]=json.dumps(dict(json.loads(part["text"]),quality=self.quality))
            if "steer" in fields:
                part["text"]=json.dumps(dict(json.loads(part["text"]),steer=self.steer or dict(task_id=0,body="")))
            doc["usage"]["input_tokens_details"]={"cached_tokens":60,"cache_write_tokens":8}
            conn.getresponse.return_value=reply(doc)
        conn.request.side_effect=send
        return conn

    def enable(self,daily=100):
        self.f.action("sessions",daily=daily,model=self.f.config.model,key_revision=1,
                      confirm_spend=True,revision=0)

    def assign(self):
        self.enable()
        self.f.start(50)
        self.assertTrue(self.f.tick(self.f.worker))
        self.assertIn("session_offer",self.requests[0]["input"])
        self.assertEqual(self.rows()[0]["state"],"queued")

    def rows(self):
        with org_store.database(self.f.cold().swarm.db_path) as db:
            return [dict(row) for row in db.execute("SELECT * FROM org_sessions ORDER BY id")]

    def tick(self,service=None,*,after=8):
        self.now+=after
        return cloud_sessions.tick(service or self.f.cold(),clock=lambda:self.now)

    def test_missing_final_cost_is_unknown_even_if_creation_reported_zero(self):
        self.provisional_cost=0
        self.final_cost=None
        self.assign()
        self.tick()
        self.tick()
        self.assertIsNone(self.rows()[0]["spent"])
        self.assertEqual(self.f.cold().settings()["sessions"]["reserved"],25)

    def test_provisional_overrun_still_holds_budget_when_final_cost_is_unavailable(self):
        self.provisional_cost=104
        self.final_cost=None
        self.assign()
        self.tick()
        self.tick()
        self.assertIsNone(self.rows()[0]["spent"])
        self.assertEqual(self.f.cold().settings()["sessions"]["reserved"],104)

    def test_durable_owner_scope_spend_and_answer(self):
        self.assign()
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"running")
        self.assertEqual(self.f.owner.settings()["active"],2)
        self.assertEqual(self.plans[0]["environment"]["type"],"none")
        self.assertEqual(self.plans[0]["agent"]["multi_agent"]["max_concurrent_subagents"],1)
        self.assertEqual(self.plans[0]["input"],self.task["brief"])
        self.assertNotIn("org_control",str(self.plans))
        self.tick()
        saved,=self.rows()
        self.assertEqual(saved["state"],"completed")
        self.assertEqual(saved["answer"],"Use eight decimals for the example.")
        self.assertEqual((saved["helper_count"],saved["turn_count"],saved["searches"],saved["commands"]),(1,2,1,1))
        self.assertEqual(self.f.owner.settings()["active"],0)
        usage=self.f.owner.settings()["usage"]
        self.assertEqual((usage["inputs"],usage["cached"],usage["writes"],usage["outputs"]),(333,188,8,54))
        self.assertEqual(self.f.owner.settings()["sessions"]["reserved"],25)
        brief=cloud_briefing.read(self.f.cold().swarm)
        self.assertEqual(brief["items"][0]["title"],self.task["title"])
        self.assertNotIn(self.task["brief"],str(brief))
        self.assertNotIn("member-1",str(brief))
        with org_store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT member_id,body FROM org_notes WHERE id=?",
                 (saved["note"],)).fetchone()),("coordinator",saved["answer"]))

    def target(self,who):
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0",(self.now+3600,))
            db.execute("UPDATE org_minds SET next_at=0 WHERE id=?",(who,))
        self.assertTrue(self.f.tick(self.f.cold(),after=self.now-self.f.now))

    def test_same_member_across_workers_different_member_gets_distinct_stores(self):
        self.assign()
        self.tick()
        self.tick()
        self.task.update(kind="research",helpers=0)
        self.target("coordinator")
        self.assertIn("Use eight decimals",self.requests[1]["input"])
        self.tick()
        self.tick()
        self.assertNotIn("multi_agent",self.plans[1]["agent"])
        self.assertEqual(self.plans[1]["agent"]["tools"][-1]["type"],"web_search")
        self.assertEqual(self.plans[1]["agent"]["tools"][:2],self.plans[0]["agent"]["tools"][:2])
        self.task.update(kind="check")
        manager=self.f.rows(self.f.worker,"SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 1")[0][0]
        self.target(manager)
        self.assertNotIn("Use eight decimals",self.requests[2]["input"])
        self.tick()
        self.assertEqual(self.plans[2]["environment"]["network"]["access"],"disabled")
        self.assertNotIn("member-1",str(self.plans[2]))
        self.tick()
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_member_stores"),[(2,)])

    def test_lost_creation_reconciles_by_nonce_never_reposts(self):
        self.assign()
        self.lose=True
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"unknown")
        self.now+=15
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"running")
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"completed")
        self.assertEqual(self.wire.count(("POST","")),1)

    def test_two_dispatchers_one_reservation(self):
        self.assign()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda w:cloud_sessions.tick(w,clock=lambda:self.now+1),[self.f.worker,self.f.cold()]))
        self.assertEqual(len(self.plans),1)
        self.assertEqual(self.f.owner.settings()["sessions"]["reserved"],25)

    def test_no_worker_permission_no_delegation(self):
        self.f.start(50)
        self.f.tick(self.f.worker)
        self.assertNotIn("session_offer",self.requests[0]["input"])
        self.assertFalse(self.tick())
        self.assertEqual(self.wire,[])

    def test_uncapped_session_is_durable_before_cancel_and_retries_only_cancel(self):
        self.assign()
        self.remote_status="in_progress"
        self.provisional_cost=37
        self.started=lambda:self.sessions[0]["spend_control"].update(limit=None)
        original=self.handle
        keys=[]
        def transport(request):
            if request.method=="POST" and request.url.path.endswith("/events"):
                keys.append(request.headers["idempotency-key"])
                if len(keys)==1:
                    return httpx2.Response(429,headers={"retry-after":"120"},
                        json={"error":{"message":"Wait before retrying"}})
            return original(request)
        with patch.object(self,"handle",side_effect=transport):
            self.tick()
            row,=self.rows()
            self.assertEqual((row["session"],row["state"],row["cancel"]),("sess_1","running",1))
            self.assertGreater(row["started"],0)
            self.assertGreaterEqual(row["due"],self.now+120)
            self.assertEqual(self.f.cold().settings()["sessions"]["reserved"],37)
            self.assertFalse(self.tick())
            self.now=row["due"]-8
            self.assertTrue(self.tick())
            self.assertEqual(self.rows()[0]["state"],"stopping")
            self.assertTrue(self.tick())
        self.assertEqual(keys,["stop-"+row["nonce"]]*2)
        self.assertEqual(self.wire.count(("POST","")),1)
        self.assertNotIn(("GET",""),self.wire)
        self.assertEqual(self.rows()[0]["state"],"cancelled")

    def test_lost_creation_and_worker_loss_during_cancel_preserve_discovered_id(self):
        class WorkerLost(BaseException):
            pass
        self.assign()
        self.lose=True
        self.remote_status="in_progress"
        self.started=lambda:self.sessions[0].pop("spend_control")
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"unknown")
        original=self.handle
        def interrupted(request):
            if request.method=="POST" and request.url.path.endswith("/events"):
                raise WorkerLost
            return original(request)
        self.now+=10
        with patch.object(self,"handle",side_effect=interrupted),self.assertRaises(WorkerLost):
            self.tick()
        row,=self.rows()
        self.assertEqual((row["session"],row["cancel"],row["state"]),("sess_1",1,"running"))
        self.assertEqual(self.f.cold().settings()["sessions"]["reserved"],25)
        self.assertFalse(self.tick())
        self.sessions[0]["spend_control"]={"limit":None}
        self.now=row["due"]
        self.tick()
        self.tick()
        self.assertEqual(self.wire.count(("POST","")),1)
        self.assertEqual(self.wire.count(("GET","")),1)
        self.assertEqual(self.rows()[0]["state"],"cancelled")

    def test_stop_mid_create_cancels_and_never_applies_text(self):
        self.assign()
        self.started=self.f.stop
        self.remote_status="in_progress"
        self.tick()
        self.tick()
        self.tick()
        job,=self.rows()
        self.assertEqual((job["state"],job["answer"],job["note"]),("cancelled","",None))
        self.assertEqual(self.wire.count(("POST","/sess_1/events")),1)
        self.assertEqual(self.f.owner.settings()["active"],0)

    def test_queue_revision_prevents_sending(self):
        self.assign()
        self.f.action("sessions",daily=0,revision=1)
        self.tick()
        self.assertEqual(self.wire,[])
        self.assertEqual(self.rows()[0]["state"],"cancelled")

    def test_no_second_job_over_committed_window(self):
        self.task["cents"]=100
        self.assign()
        self.tick()
        self.tick()
        self.target("coordinator")
        self.assertNotIn("session_offer",self.requests[-1]["input"])
        self.assertEqual(len(self.rows()),1)

    def test_declined_session_releases_capacity_without_guessing_on_transport_errors(self):
        self.assign()
        self.refuse=429
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"rejected")
        self.assertEqual(self.f.owner.settings()["sessions"]["reserved"],0)
        self.assertEqual(self.f.owner.settings()["active"],0)
        self.assertNotIn("Private fixture detail",str(self.rows()))
        self.assertFalse(self.tick())

    def test_rotating_the_provider_key_requires_a_new_allowance(self):
        self.enable()
        self.f.action("save-key", value="sk-test-"+"Z"*36, revision=1)
        state=self.f.owner.settings()
        self.assertEqual(state["sessions"]["daily"],0)
        self.assertEqual(state["sessions"]["revision"],2)

    def request_lookup(self):
        self.assign()
        self.tick()
        self.assertIn("search_studio",[t.get("name") for t in self.plans[0]["agent"]["tools"]])
        self.remote_status="requires_action"
        self.sessions[0]["required_actions"]=[
            dict(type="function_call",name="search_studio",arguments={"query":"marigold"},
                 turn_id="root",call_id="read_one")]
        with org_store.database(self.path,write=True) as db:
            other=db.execute("SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 1").fetchone()[0]
            for actor,body in ((other,"Do not return this other member's note."),("coordinator","Use cool colors.")):
                note=org_store.remember(db,self.now-1,"owner","personal",org_store.member(db,actor),
                                        "note","Marigold",body,"Notebook")
            return note

    def test_native_session_can_request_scoped_recall_and_rechecks_before_saving(self):
        from studio import org_knowledge
        mine=self.request_lookup()
        self.assertNotIn("Use cool colors",str(self.plans))
        self.tick()
        result,=self.tool_results
        self.assertEqual((result["call_id"],result["turn_id"]),("read_one","root"))
        self.assertEqual([r["id"] for r in json.loads(result["output"])["matches"]],[mine])
        self.assertIn("Use cool colors.", result["output"])
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,mine,now=self.now+1)
        self.tick()
        row,=self.rows()
        self.assertEqual((row["state"],row["answer"],row["note"]),("cancelled","",None))
        self.assertEqual(row["spent"],9)

    def test_another_identity_cannot_be_injected_by_a_tool_argument(self):
        self.request_lookup()
        self.sessions[0]["required_actions"][0]["arguments"]["member_id"]="engineering"
        self.tick()
        self.assertEqual(self.tool_results,[])
        self.assertEqual(self.rows()[0]["state"],"stopping")

    def test_withdrawn_task_result_is_absent_from_briefing_and_member_context(self):
        from studio import org_knowledge
        self.assign()
        self.tick()
        self.tick()
        row,=self.rows()
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,row["note"],now=self.now+1)
        self.assertNotIn(row["answer"],str(cloud_briefing.read(self.f.cold().swarm)))
        self.target("coordinator")
        self.assertNotIn(row["answer"],self.requests[-1]["input"])

    def test_owner_can_ask_aster_about_another_members_numbered_task(self):
        self.enable()
        self.f.start(50)
        member=self.f.rows(self.f.worker,"SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 1")[0][0]
        self.target(member)
        self.tick()
        self.tick()
        self.f.action("message",member_id="coordinator",body="Catch me up on task #1",
                      version=self.f.owner.settings()["version"],request_id="ask-once")
        self.target("coordinator")
        context=json.loads(self.requests[-1]["input"])
        self.assertEqual(context["requested_tasks"][0]["lead"],member)
        self.assertIn("eight decimals",context["requested_tasks"][0]["result"])
        self.assertNotIn(self.task["brief"],str(context))
    def test_joint_workflow_revisions_preserve_the_new_dependency(self):
        from studio import cloud_memory, org_knowledge
        self.assign()
        with org_store.database(self.path,write=True) as db:
            who = org_store.member(db,"coordinator")
            def save(names, rev, refs):
                items={"workflows/"+name+".md":(name,rev,name+" revision "+str(rev)) for name in names}
                cloud_memory.reconcile(db,who,self.now,(items,None),refs)
                return [r[0] for r in db.execute("SELECT note FROM org_agent_notes ORDER BY path")]
            a, = save(["alpha"],1,[])
            _,b = save(["bravo"],1,[a])
            new_a,new_b = save(["alpha","bravo"],2,[a,b])
            self.assertGreater(new_a,b)
            self.assertGreater(new_b,b)
            self.assertEqual({new_a,new_b},{n for n,_ in cloud_memory.workspace(db,who,self.now)})
            org_knowledge.withdraw(db,new_a,now=self.now)
            self.assertEqual([],cloud_memory.workspace(db,who,self.now))

    def test_workflow_written_in_session_reaches_same_members_fresh_sandbox_and_search(self):
        import base64
        from studio import org_lineage, cloud_tools, org_knowledge
        self.assign()
        self.tick()
        content="Before rehearsing a clean install, run the lantern check."
        self.notes["memory-member-1"]=[dict(id="note_abc",path="workflows/onboarding.md",
            revision=1,created_at=self.now,updated_at=self.now,content=content)]
        self.tick()
        with org_store.database(self.path) as db:
            def find(actor):
                return cloud_tools.search(db,org_store.member(db,actor),"lantern",None,org_lineage.Inputs(),[],self.now)
            self.assertIn(content,str(find("coordinator")))
            lead=db.execute("SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 1").fetchone()[0]
            self.assertNotIn(content,str(find(lead)))
        self.task.update(kind="check",helpers=0)
        self.target("coordinator")
        self.tick()
        file,=self.plans[-1]["environment"]["files"]
        self.assertEqual(file["path"],"/workspace/memories/workflows/onboarding.md")
        self.assertEqual(base64.b64decode(file["data"]).decode(),content)
        self.tick()
        answer=self.rows()[-1]["note"]
        with org_store.database(self.path,write=True) as db:
            origin=db.execute("SELECT note FROM org_agent_notes").fetchone()[0]
            org_knowledge.withdraw(db,origin,now=self.now+1)
            self.assertIsNotNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=?",(answer,)).fetchone()[0])
        self.target("coordinator")
        self.tick()
        self.assertNotIn("files",self.plans[-1]["environment"])
        self.tick()
        with org_store.database(self.path) as db:
            self.assertNotIn(content,str(find("coordinator")))


    def test_managed_result_and_verified_workflow_are_available_to_private_voice(self):
        from studio import cloud_voice, org_knowledge
        self.assign()
        self.tick()
        workflow="Lantern walkthrough starts by confirming the denomination."
        self.notes["memory-member-1"]=[dict(id="note_voice",path="workflows/onboarding.md",
            revision=1,created_at=self.now,updated_at=self.now,content=workflow)]
        self.tick()
        def context(db,actor,shared=False):
            who=org_store.member(db,actor)
            session=cloud_voice.setup(db,who,self.now,self.f.config.model,shared=shared)
            query=cloud_voice._memory(db,who,"Tarea #1 Lantern",self.now,None,shared)
            return session,query
        with org_store.database(self.f.cold().swarm.db_path,write=True) as db:
            setup,lookup=context(db,"coordinator")
            self.assertIn("eight decimals",setup["instructions"])
            self.assertEqual(lookup["tasks"][0]["status"],"completed")
            self.assertIn(workflow,str(lookup))
            self.assertNotIn(self.task["brief"],str((setup,lookup)))
            for pair in (context(db,"engineering"),context(db,"coordinator",True)):
                self.assertNotIn("eight decimals",str(pair))
                self.assertNotIn(workflow,str(pair))
            job=db.execute("SELECT * FROM org_sessions").fetchone()
            org_knowledge.withdraw(db,job["note"],now=self.now)
            self.assertNotIn("eight decimals",str(context(db,"coordinator")))


    def astra(self,effort="persistent"):
        from dataclasses import replace
        f=self.f
        f.config=replace(f.config,model="gpt-6.3-astra")
        f.owner=f.cold()
        f.worker=f.cold()
        f.worker.heartbeat()
        self.task.update(effort=effort,verify="Reproduce and recheck the disagreeing example." if effort else "",
                         targets=[dict(subject="Precision",test="Are eight decimals required?",accept="yes")]
                         if effort else [])

    def test_persistent_parallel_check_lives_through_restart_and_returns_to_member(self):
        from studio import cloud_view
        self.astra()
        self.assign()
        self.tick()
        first=self.rows()[0]
        plan,=self.plans
        worker=plan["agent"]
        self.assertEqual(worker["reasoning"],{"effort":"persistent"})
        self.assertEqual(worker["multi_agent"],dict(enabled=True,max_concurrent_subagents=1))
        self.assertEqual(plan["spend_control"]["limit"],25)
        self.assertIn(self.task["verify"],worker["instructions"])
        self.assertIn("independent helpers",worker["instructions"])
        self.assertNotIn("persistent",str(self.requests[0]["reasoning"]))
        self.now+=4*3600
        self.remote_status="in_progress"
        self.assertTrue(self.tick())
        with org_store.database(self.path) as db:
            self.assertTrue(next(m["working"] for m in cloud_view._members(db,self.now)
                                 if m["id"]=="coordinator"))
            self.assertEqual(org_sessions.reserved(db,self.now),25)
        self.assertEqual(first["session"],self.rows()[0]["session"])
        self.remote_status="idle"
        self.now+=30
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"completed")
        item=cloud_briefing.read(self.f.cold().swarm)["items"][0]
        self.assertEqual((item["effort"],item["verify"],item["helper_count"]),
                         ("persistent",self.task["verify"],1))
        self.task.update(effort="",verify="",targets=[],helpers=0)
        self.target("coordinator")
        task=json.loads(self.requests[-1]["input"])["my_tasks"][0]
        self.assertEqual((task["verify"],task["helpers_used"]),(item["verify"],1))
        self.tick()
        self.assertNotIn("reasoning",self.plans[-1]["agent"])
        self.assertNotIn("multi_agent",self.plans[-1]["agent"])
        self.assertEqual(len(self.plans),2)

    def test_persistent_deadline_cannot_be_reset_by_polling_or_restart(self):
        self.astra()
        self.assign()
        self.tick()
        start=self.now
        self.remote_status="in_progress"
        self.now=start+86400-16
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"running")
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"stopping")
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"cancelled")
        self.assertEqual(len(self.plans),1)
        self.assertEqual(sum(p.endswith("/events") for m,p in self.wire),2)  # Clear evaluation and cancel.

    def test_short_max_task_does_not_extend_30_min_window(self):
        self.astra("max")
        self.assign()
        self.tick()
        self.assertEqual(self.plans[0]["agent"]["reasoning"],{"effort":"max"})
        self.remote_status="in_progress"
        self.tick(after=1799)
        row,=self.rows()
        self.assertEqual((row["state"],row["due"]),("running",row["started"]+1800))
        # The writer is idle but its evaluator can still request another turn.
        self.remote_status="idle"
        self.tick(after=1)
        row,=self.rows()
        self.assertEqual((row["state"],row["cancel"],row["answer"],row["note"]),("stopping",1,"",None))
        self.assertEqual(self.f.cold().settings()["active"],2)
        # Both cancellation events returned 202. Confirm idle and outcome removal by GET.
        self.tick()
        row,=self.rows()
        self.assertEqual((row["state"],row["answer"],row["note"]),("cancelled","",None))
        self.assertEqual(self.f.cold().settings()["active"],0)
        self.assertEqual(self.wire,[("POST",""),("GET","/sess_1"),("GET","/sess_1"),
                                   ("POST","/sess_1/events"),("POST","/sess_1/events"),("GET","/sess_1")])

    def test_persistent_work_honors_stop_mid_session(self):
        self.astra()
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.f.stop()
        self.tick()
        self.tick()
        job,=self.rows()
        self.assertEqual((job["state"],job["note"],job["answer"]),("cancelled",None,""))
        self.assertEqual(len(self.plans),1)

    def test_persistent_requires_a_check_and_cannot_spend_on_repeated_rejections(self):
        self.astra()
        self.task.update(verify="")
        self.enable()
        self.f.start(50)
        self.assertTrue(self.f.tick(self.f.worker))
        self.assertEqual(self.rows(),[])
        self.assertFalse(self.tick())
        self.assertEqual(self.plans,[])


    def direct(self, *, request_id="direction0001", actor="coordinator", job=1, body="Check both operating systems."):
        return self.f.action("steer",task_id=job,member_id=actor,body=body,request_id=request_id,
                             version=self.f.owner.settings()["version"])

    def inbound(self, actor="coordinator"):
        return json.loads(self.f.cold().owner_action("messages",{},actor).body)

    def test_owner_can_steer_active_task_and_normal_dm_never_forwards(self):
        self.astra()
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.assertEqual(self.inbound()["task"]["id"],1)
        self.f.action("message",body="Unrelated private note",member_id="coordinator",
                      version=self.f.owner.settings()["version"],request_id="private-message")
        reply=self.direct()
        self.assertEqual(self.direct(),reply)
        self.assertEqual(self.inbound()["directions"][str(reply["event_id"])]["status"],"queued")
        self.tick()
        event,=self.steered.values()
        self.assertIn("Check both operating systems.",str(event))
        self.assertNotIn("Unrelated private",str(event))
        self.assertEqual(self.inbound()["directions"][str(reply["event_id"])]["status"],"accepted")
        self.remote_status="idle"
        self.tick()
        self.assertEqual(len(self.plans),1)
        self.assertNotIn("task",self.inbound())
        with self.assertRaises(org_store.Conflict):
            self.direct(request_id="late-direction")

    def test_lost_steer_ack_after_restart_reuses_key_and_does_not_start_a_new_task(self):
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.direct()
        self.lose_steer=True
        self.tick()
        self.lose_steer=False
        self.now+=12
        self.tick()
        self.assertEqual(self.keys_sent,[self.keys_sent[0]]*2)
        self.assertEqual(len(self.steered),1)
        self.remote_status="idle"
        self.tick()
        self.assertEqual(self.rows()[0]["state"],"completed")
        self.assertEqual(len(self.plans),1)

    def test_task_already_idle_never_restarts_on_late_direction(self):
        self.assign()
        self.tick()
        receipt=self.direct()
        self.tick()
        self.assertEqual(self.steered,{})
        self.assertEqual(self.rows()[0]["state"],"completed")
        self.assertEqual(self.inbound()["directions"][str(receipt["event_id"])]["status"],"missed")

    def test_lost_steer_ack_then_idle_never_retried(self):
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.lose_steer=True
        receipt=self.direct()
        self.tick()
        self.remote_status="idle"
        self.now+=12
        self.tick()
        self.assertEqual(len(self.keys_sent),1)
        self.assertEqual(self.inbound()["directions"][str(receipt["event_id"])]["status"],"unconfirmed")

    def test_direction_crosses_turn_boundary_use_newest_confirmed_root(self):
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.direct()
        self.tick()
        self.idle_race=True
        self.remote_status="idle"
        self.tick()
        self.assertIn("Rechecked the correction",self.rows()[0]["answer"])
        self.assertEqual(len(self.plans),1)

    def test_acknowledgement_does_not_authorize_an_unrelated_answer(self):
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.direct()
        self.tick()
        self.idle_race=self.history_gap=True
        self.remote_status="idle"
        self.tick()
        result=self.rows()[0]
        self.assertFalse(result["note"])
        self.assertFalse(result["answer"])
        self.assertEqual(len(self.plans),1)

    def test_manager_can_steer_own_reports_no_peer_access_or_private_input(self):
        from studio import org_steering
        self.enable()
        self.f.start(50)
        with org_store.database(self.path) as db:
            lead,other=[r[0] for r in db.execute("SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 2")]
        self.task.update(helpers=0,cents=100)
        self.target(lead)
        self.tick()
        self.remote_status="in_progress"
        self.steer=dict(task_id=1,body="Recheck the second platform.")
        with org_store.database(self.path,write=True) as db:
            with self.assertRaises(org_store.Conflict):
                org_steering.queue(db,self.now,other,1,"Unauthorized peer change")
        with self.assertRaises(org_store.Conflict):
            self.direct(actor=other)
        self.target("coordinator")
        context=json.loads(self.requests[-1]["input"])
        self.assertEqual(context["steerable_tasks"][0]["lead"],lead)
        self.assertNotIn("session_offer",context)
        self.tick()
        self.assertIn("Recheck the second platform.",str(self.steered))
        self.assertNotIn("Unauthorized",str(self.steered))
        from studio import org_chat
        pair=cloud_briefing.conversation(self.f.cold().swarm,org_chat.pair("coordinator",lead),None)
        self.assertEqual(pair["items"][-1]["direction"],dict(task=1,status="accepted"))

    def test_member_can_steer_own_task_from_a_new_observation(self):
        self.task.update(helpers=0)
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.steer=dict(task_id=1,body="Consider the signed display as well.")
        self.target("coordinator")
        self.tick()
        self.assertIn("signed display",str(self.steered))
        self.assertEqual(len(self.plans),1)

    def test_stop_after_poll_before_steering_does_not_post_owner_update(self):
        self.assign()
        self.tick()
        self.remote_status="in_progress"
        self.direct()
        self.on_poll=self.f.stop
        self.tick()
        self.on_poll=None
        self.tick()
        self.tick()
        self.assertFalse(self.steered)
        self.assertEqual(self.rows()[0]["state"],"cancelled")


    def quality_case(self):
        self.astra()
        self.answer="[1 yes] Precision. Use eight decimals for the example."
        self.enable()
        self.f.start(200)
        requested=self.task.copy()
        empty=dict(kind="",brief="",title="",helpers=0,cents=0,effort="",verify="",targets=[])
        self.task=empty
        self.assertTrue(self.f.tick(self.f.worker))
        actor,boss=self.f.rows(self.f.owner,"""SELECT id,parent_id FROM org_members
            WHERE rank='staff' AND sector='engineering' ORDER BY id LIMIT 1""")[0]
        self.task=requested
        self.review_turn(actor)
        self.tick()
        self.tick()
        self.task=empty
        self.assertEqual(self.rows()[0]["state"],"completed")
        saved=self.f.rows(self.f.cold(),"SELECT status,reviewer FROM org_quality")
        self.assertEqual(saved,[("pending",boss)])
        return actor,boss,requested

    def review_turn(self,actor):
        self.now+=20
        self.target(actor)

    def test_execution_is_not_a_pass_and_followup_cannot_exceed_manager_mandate(self):
        actor,boss,requested=self.quality_case()
        self.quality.update(task_id=1,outcome="revise",reason="Reproduce the second example.",
                            route="max",cents=15)
        self.review_turn(boss)
        receipt=json.loads(self.requests[-1]["input"])["quality_inbox"][0]
        self.assertEqual(receipt["author"],actor)
        self.assertEqual(receipt["answers_from_helpers"],1)
        self.assertEqual(receipt["criterion"],requested["verify"])
        self.assertEqual(receipt["brief"],requested["brief"])
        self.assertEqual(receipt["targets"],requested["targets"])
        self.task=dict(requested,followup=1,helpers=0,effort="max",cents=16)
        self.review_turn(actor)
        self.assertEqual(len(self.rows()),1)
        self.task.update(cents=14,effort="persistent")
        self.review_turn(actor)
        self.assertEqual(len(self.rows()),1)
        self.task.update(effort="max",verify="A different, easier test.")
        self.review_turn(actor)
        self.assertEqual(len(self.rows()),1)
        self.task.update(verify=requested["verify"])
        self.review_turn(actor)
        self.assertEqual(self.rows()[1]["cents"],14)
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT job,followup FROM org_quality"),[(1,2)])
        self.tick()
        self.tick()
        self.task.update(kind="",followup=0,cents=0,helpers=0,effort="",verify="",targets=[])
        self.quality.update(task_id=2)
        self.review_turn(boss)
        self.assertEqual(json.loads(self.requests[-1]["input"])["quality_inbox"][0]["previous"],1)
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT status FROM org_quality WHERE job=2"),[("pending",)])
        self.assertEqual(len(self.plans),2)

    def test_deferred_author_followups_rotate_across_restarts(self):
        actor,boss,requested=self.quality_case()
        idle=self.task.copy()
        for job in range(1,5):
            if job>1:
                self.task=dict(requested,title=f"Independent example {job}")
                self.review_turn(actor)
                self.tick()
                self.tick()
                self.task=idle
            self.quality.update(task_id=job,outcome="revise",reason="Recheck this example.",
                                route="max",cents=15)
            self.review_turn(boss)
        pages=[]
        for _ in range(2):
            self.review_turn(actor)
            pages.append([t["task_id"] for t in json.loads(self.requests[-1]["input"])["quality_followup"]])
        self.assertEqual(len(pages[0]),3)
        self.assertEqual(set(pages[0]+pages[1]),{1,2,3,4})
        self.assertEqual(len(self.plans),4)

    def test_unreconciled_command_failure_does_not_earn_verified_credit(self):
        from studio import org_quality
        actor,boss,_=self.quality_case()
        self.quality.update(task_id=1,outcome="met",reason="Both commands succeeded.",
                            complete=True,evidence=[dict(target=1,disposition="yes",quote="Use eight decimals")])
        for exits in ((1,0),(0,1),(None,0),(0,0)):
            with org_store.database(self.path,write=True) as db:
                db.execute("UPDATE org_sessions SET kind='check',verify='Both commands must exit 0.',commands=2")
                org_quality.checks(db,1,exits)
            self.review_turn(boss)
            self.assertEqual(self.f.rows(self.f.cold(),"SELECT status FROM org_quality"),
                             [("met" if exits==(0,0) else "pending",)])

    def test_manager_needs_real_evidence_and_one_result_cannot_be_credited_twice(self):
        actor,boss,requested=self.quality_case()
        self.quality.update(task_id=1,outcome="met",reason="Rechecked the example's precision.",
                            complete=True,evidence=[dict(target=1,disposition="yes",quote="Unrelated, made-up answer.")])
        self.review_turn(boss)
        self.assertEqual(self.f.rows(self.f.worker,"SELECT status FROM org_quality"),[("pending",)])
        self.quality["evidence"][0]["quote"]="Use eight decimals"
        self.review_turn(boss)
        self.assertEqual(self.f.rows(self.f.worker,"SELECT status FROM org_quality"),[("met",)])
        self.review_turn(boss)
        self.assertNotIn("quality_inbox",json.loads(self.requests[-1]["input"]))
        self.assertEqual(self.f.rows(self.f.worker,
            "SELECT member_id FROM org_milestones WHERE kind='verified'"),[(actor,)])
        from studio import org_reviews,org_knowledge
        with org_store.database(self.path,write=True) as db:
            before=org_reviews._evidence(db,actor)
            self.assertEqual(before["proof"]["kind"],"verified")
            note=db.execute("SELECT note FROM org_sessions WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,note,now=self.now+1)
            self.assertIsNone(org_reviews._evidence(db,actor)["milestone"])
            from studio import org_growth, org_brain
            person=org_store.member(db,actor)
            self.assertNotIn("verified",dict(org_growth._at_work(db,actor)))
            self.assertNotIn("Manager checked a task",str(org_growth.history(db,person)["milestones"]))
            prompt,_,_=org_brain.prepare(db,person,{},self.now+2)
            self.assertNotIn("Manager checked a task",str(prompt.get("practice")))
            self.assertFalse(org_reviews._advance(db,org_store.member(db,actor),boss,self.now+2,
                                                  before["milestone"],"This proof was withdrawn."))

    def test_escalation_keeps_the_success_criterion_and_evidence(self):
        actor,boss,requested=self.quality_case()
        self.quality.update(task_id=1,outcome="escalate",reason="Confirm the precision with Engineering.")
        self.review_turn(boss)
        grand=self.f.rows(self.f.worker,"SELECT parent_id FROM org_members WHERE id='"+boss+"'")[0][0]
        self.quality.update(task_id=0,outcome="",reason="")
        self.review_turn(grand)
        item=json.loads(self.requests[-1]["input"])["quality_inbox"][0]
        self.assertIn("Use eight decimals",item["result"])
        self.assertEqual(item["criterion"],requested["verify"])
        self.assertIn("Confirm the precision",item["prior_reason"])

    def test_withdrawing_result_hides_it_from_the_reviewing_manager(self):
        from studio import org_knowledge
        actor,boss,_=self.quality_case()
        note=self.rows()[0]["note"]
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,note,now=self.now+1)
        self.review_turn(boss)
        self.assertNotIn("quality_inbox",json.loads(self.requests[-1]["input"]))
        self.assertNotIn("eight decimals",self.requests[-1]["input"])

    def test_requested_helper_without_finished_answer_is_not_independent_evidence(self):
        with patch.object(self,"client",wraps=self.client):
            self.astra()
            self.answer="[1 yes] Precision. Use eight decimals for the example."
            self.assign()
            self.tick()
            from studio import cloud_agents
            retrieve=cloud_agents.pages
            def empty_child(*a,**kw):
                items,ok=retrieve(*a,**kw)
                return [i for i in items if getattr(i,"turn_id",None)!="child"],ok
            with patch.object(cloud_agents,"pages",side_effect=empty_child):
                self.tick()
        self.assertEqual(self.rows()[0]["helper_count"],0)
        self.quality.update(task_id=1,outcome="met",reason="Claimed agreement.",complete=True,
                            evidence=[dict(target=1,disposition="yes",quote="Use eight decimals")])
        self.task.update(kind="",helpers=0,cents=0,effort="",verify="",targets=[])
        self.review_turn("coordinator")
        self.assertEqual(self.f.rows(self.f.worker,"SELECT status FROM org_quality"),[("pending",)])

    def browser_prompt(self):
        self.browser_events=[]
        self.task.update(kind="browser",title="Check the docs in the browser",helpers=0)
        self.assign()
        self.tick()
        self.assertEqual(self.plans[0]["environment"],
            dict(type="openai_hosted",desktop=dict(enabled=True),network=dict(access="enabled")))
        self.assertIn("computer_use",{t["type"] for t in self.plans[0]["agent"]["tools"]})
        self.remote_status="requires_action"
        self.sessions[0]["required_actions"]=[dict(type="computer_use_approval_request",request_id="app_1",
            turn_id="root",request=dict(type="browser_origin_access",origin="https://docs.example.test",
                                       reason="Check the linked guide."))]
        self.tick()
        return self.browser_card()

    def browser_card(self):
        return cloud_briefing.read(self.f.worker.swarm,now=self.now)["items"][0].get("browser")

    def test_hosted_browser_site_signin_then_finish(self):
        p=self.browser_prompt()
        self.assertEqual(p["origin"],"https://docs.example.test")
        self.assertEqual(self.browser_events,[])
        self.assertTrue(self.f.action("browser",ticket=p["ticket"],job=1,decision="approve")["accepted"])
        self.assertEqual(self.browser_events[0]["response"],dict(type="browser_origin_access",decision="approve"))
        self.assertEqual(self.browser_card()["stage"],"accepted")
        self.remote_status="requires_action"
        self.sessions[0]["required_actions"]=[dict(type="computer_use_approval_request",request_id="auth2",
            turn_id="root",request=dict(type="browser_authentication",credential_origin="https://docs.example.test",
                fields=[dict(id="mail",type="email",label="Email",required=True),
                        dict(id="code",type="verification_code",label="Code",required=True)],
                options=[dict(id="email",field_ids=["mail"],label="Email me"),
                         dict(id="pass",field_ids=["code"],label="Code")]))]
        self.tick()
        args=dict(job=1,ticket=self.browser_card()["ticket"],decision="submit",method="pass")
        with self.assertRaises(ValueError):
            self.f.action("browser",**args,fields={"mail":"wrong-field"})
        secret="only-in-provider-event"
        self.f.action("browser",**args,fields={"code":secret})
        self.assertEqual(self.browser_events[-1],dict(type="agent.session.input.computer_use_approval_request_result",
            request_id="auth2",response=dict(type="browser_authentication",action="submit",selected_option="pass",
                fields=[dict(field_id="code",value=secret)])))
        self.remote_status="idle"
        self.tick()
        self.assertIsNone(self.browser_card())
        self.assertEqual(self.rows()[0]["state"],"completed")
        with org_store.database(self.path) as db:
            self.assertNotIn(secret,"".join(db.iterdump()))
        self.assertEqual(len(self.plans),1)

    def test_hosted_browser_lost_response_never_resubmits(self):
        p=self.browser_prompt()
        self.lost_browser=True
        for _ in range(2):
            with self.assertRaises(org_store.Conflict):
                self.f.action("browser",job=1,ticket=p["ticket"],decision="deny")
            self.tick()
        self.assertEqual(self.browser_card()["stage"],"sent")
        self.assertEqual(len(self.browser_events),1)
        self.assertEqual(self.browser_events[0]["response"]["decision"],"deny")

    def test_hosted_browser_stale_provider_and_stopped(self):
        p=self.browser_prompt()
        action=self.sessions[0]["required_actions"][0]
        action["request"]["origin"]="https://new.example.test"
        with self.assertRaises(org_store.Conflict):
            self.f.action("browser",job=1,ticket=p["ticket"],decision="approve")
        action["request"]["origin"]=p["origin"]
        self.f.stop()
        with self.assertRaises(org_store.Conflict):
            self.f.action("browser",job=1,ticket=p["ticket"],decision="approve")
        self.assertIsNone(self.browser_card())
        self.assertEqual(self.browser_events,[])
