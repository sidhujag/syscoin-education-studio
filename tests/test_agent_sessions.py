"""Exercise the personal worker through the installed SDK, with all HTTP kept in memory."""
from copy import deepcopy
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_managed as managed, agent_session_controls as controls, agent_wasm
from studio.agent import Agent
from tests import test_agent_managed as fixture
from tests.test_agent_session_skills import echo


@skipUnless(fixture.openai, "Install the OpenAI SDK for managed session checks.")
class Extended(TestCase):
    def setUp(self):
        s = fixture.Sessions()
        self.addCleanup(s.doCleanups)
        s.setUp()
        self.attach(s)

    def attach(self,s):
        self.s = s
        self.base = s.handle
        self.agent = s.agent
        s.handle = self.handle
        s.started = self.initial
        self.writes, self.reads, self.sent = [], [], []
        self.lose_event = self.wrong_root = False
        self.exhaust = False
        self.exhaust_turn = False
        self.override = None

    def grant(self,*options,agent=None):
        tools = [managed.TOOL,*options]
        if agent:
            self.s.f.grant(agent,private=True,tools=tools,budget_micros=500000)
        else:
            self.s.grant(tools=tools)

    def initial(self):
        remote = self.s.records[-1]
        agent = remote["agent"]
        agent["id"] = "root_agent"
        for tool in agent["tools"]:
            if tool["type"] in ("memory","history"):
                tool.setdefault("store_id",tool["type"]+"_"+remote["id"])
        if self.override:
            self.override(remote)

    def handle(self,request):
        path = request.url.path.removeprefix("/v1/agents/sessions")
        if not path and request.method=="POST":
            self.sent.append(deepcopy(json.loads(request.content)))
            return self.base(request)
        if path.endswith("/events"):
            events = json.loads(request.content)["events"]
            if events[0]["type"]=="agent.session.input.tool_result":
                self.writes.append((path,request.headers["idempotency-key"],events))
                return fixture.httpx2.Response(502 if self.lose_event else 202,json={})
        if not path:
            return self.base(request)
        sid = path.split("/")[1]
        if self.exhaust and path=="/"+sid:
            response = self.base(request)
            response.headers["x-ratelimit-remaining-requests"] = "0"
            response.headers["Retry-After"] = "120"
            return response
        if path.endswith("/turns/parent"):
            self.reads.append(path)
            headers = {"x-ratelimit-remaining-requests":"0","Retry-After":"120"} if self.exhaust_turn else {}
            return fixture.httpx2.Response(200,headers=headers,json=dict(id="parent",status="waiting",session_id=sid,
                agent_id="root_agent",subagent_id="wrong_child" if self.wrong_root else None,created_at=self.s.now))
        if "/subagents" in path:
            self.reads.append(path)
            if path.endswith("/subagents"):
                rows = [dict(id="childA",parent_agent_id="root_agent",session_id=sid,status="active",
                             opened_at=self.s.now)]
            elif path.endswith("/childA/turns"):
                rows = [dict(id="subturn",session_id=sid,status="completed",subagent_id="childA")]
            elif path.endswith("/childA/items"):
                rows = [dict(id="submsg",turn_id="subturn",session_id=sid,status="completed",role="assistant",
                             phase="final_answer",type="message",content=[dict(type="output_text",text="Unpublished")])]
            else:
                self.s.errors.append("Unexpected helper path")
                return fixture.httpx2.Response(400,json={})
            return fixture.httpx2.Response(200,json=dict(data=rows,has_more=False,object="list"))
        if path=="/"+sid+"/items":
            response = self.base(request)
            data = response.json()
            if self.s.records[-1]["environment"]["type"]=="none":
                data["data"].append(dict(type="web_search_call",id="lookup_one",turn_id="root",
                    status="completed",action=dict(type="search",query="public documentation")))
            return fixture.httpx2.Response(200,json=data)
        return self.base(request)

    def poll(self):
        self.s.now += 61
        return managed.reconcile(Agent(self.agent.path))

    def ask(self,name,args,**fields):
        remote = self.s.records[-1]
        remote["status"]="requires_action"
        action = dict(type="function_call",turn_id="parent",call_id="call_1",name=name,arguments=args)
        remote["required_actions"]=[dict(action,**fields)]
        return self.poll()

    def test_base_grant_never_implies_optional_authority(self):
        self.grant()
        self.assertNotIn("options",self.s.entry)
        for request in (dict(helpers=1),dict(kind="research"),dict(continuity=True),
                        dict(skills=True),dict(programmatic=True,skills=True),
                        dict(tools=[{"type":"web_search"}]),dict(kind="browser")):
            self.assertEqual(self.s.use(**request),{"state":"held"})
        self.assertEqual(self.sent,[])
        self.assertEqual(self.s.window(),(0,0,0))

    def test_extended_grants_are_opt_in_per_job_and_require_exact_fields(self):
        self.grant(*managed.OPTIONS)
        for changes in (dict(programmatic=True),dict(helpers=True),dict(helpers=1.5),
                        dict(continuity=1),dict(skills="True"),dict(authorization="override")):
            self.assertEqual(self.s.use(**changes),{"state":"held"})
        self.s.use()
        body, = self.sent
        self.assertEqual(body["agent"]["tools"],[])
        self.assertNotIn("multi_agent",body["agent"])
        self.assertEqual(body["environment"]["network"],dict(access="disabled"))

    def test_research_delegation_and_parent_read_round_trip_and_meter(self):
        self.grant("managed_research","managed_helpers")
        options = dict(kind="research",helpers=2)
        self.assertEqual(self.s.use(**options)["state"],"waiting")
        body, = self.sent
        self.assertEqual(body["environment"],dict(type="none"))
        config = body["agent"]
        self.assertEqual(config["multi_agent"],dict(enabled=True,max_concurrent_subagents=2))
        self.assertEqual([t["type"] for t in config["tools"]],
                         ["web_search","function","programmatic_tool_calling"])
        self.assertIs(config["tools"][-1]["enabled"],False)
        self.assertNotIn("search_studio",str(body))
        args = dict(method="GET",path="/v1/agents/sessions/$SESSION_ID/subagents")
        self.assertEqual(self.ask("openai_request",args),"unknown")
        self.assertEqual(self.s.cancels,[])
        output = json.loads(self.writes[0][2][0]["output"])
        self.assertEqual(output["data"][0]["id"],"childA")
        self.assertEqual(self.s.settle(),"completed")
        self.assertEqual(self.s.use(**options)["response"],self.s.answer)
        counts = managed.status(self.agent,"sample")["observed"]
        self.assertEqual((counts["searches"],counts["helpers"]),(1,1))
        self.assertNotIn("Unpublished",str(self.s.use(**options)))
        self.assertEqual(self.s.window(),(1,30000,0))

    def test_idle_parent_overrun_waits_for_helper_execution_and_exact_final_meter(self):
        self._idle_helper_terminal(paused=False)

    def test_paused_parent_idle_waits_for_helper_and_settles_exact_meter(self):
        self._idle_helper_terminal(paused=True)

    def test_idle_parent_active_helper_without_turn_waits(self):
        self._idle_helper_terminal(paused=False, empty=True)

    def _idle_helper_terminal(self, *, paused, empty=False):
        self.grant("managed_helpers")
        self.assertEqual(self.s.use(helpers=1)["state"],"waiting")
        base=self.s.handle
        state=["empty" if empty else "in_progress"]
        attempted=[]
        def execution(request):
            if request.url.path.endswith("/childA/turns"):
                sid=self.s.records[0]["id"]
                rows=[] if state[0]=="empty" else [dict(id="subturn",session_id=sid,
                    status=state[0],subagent_id="childA")]
                return fixture.httpx2.Response(200,json=dict(data=rows,has_more=False,object="list"))
            if request.url.path.endswith("/items"):
                attempted.append(request.url.path)
                raise TimeoutError("Irrelevant result text unavailable")
            return base(request)
        if paused:
            self.assertEqual(self.agent.pause(),{"paused":True})
        final=12 if paused else 11
        with patch.object(self.s,"handle",side_effect=execution):
            self.assertEqual(self.s.settle(9),"unknown")
            with self.agent.store() as db:
                job=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
                self.assertEqual((job["state"],job["peak"],job["cost"]),("unknown",9,None))
            state[0]="completed"
            self.assertEqual(self.s.settle(final),"failed")
            self.assertNotIn("response",self.s.use(helpers=1))
        self.assertFalse(attempted)
        self.assertEqual(self.s.window(),(1,final*10000,0))
        self.assertEqual(len(self.s.records),1)

    def test_closed_never_used_helper_does_not_hold_terminal_meter(self):
        self.grant("managed_helpers")
        self.assertEqual(self.s.use(helpers=1)["state"],"waiting")
        base=self.s.handle
        def closed(request):
            path=request.url.path
            if path.endswith("/subagents"):
                response=base(request)
                data=response.json()
                data["data"][0]["status"]="closed"
                data["data"][0]["closed_at"]=self.s.now
                return fixture.httpx2.Response(200,json=data)
            if path.endswith("/childA/turns"):
                return fixture.httpx2.Response(200,json=dict(data=[],has_more=False,object="list"))
            return base(request)
        with patch.object(self.s,"handle",side_effect=closed):
            self.assertEqual(self.s.settle(9),"failed")
            self.assertNotIn("response",self.s.use(helpers=1))
        self.assertEqual(self.s.window(),(1,90000,0))
        self.assertEqual(len(self.s.records),1)

    def test_idle_helper_finishes_during_execution_read_refresh_original_meter(self):
        self._helper_final_meter(9,12)

    def test_initial_under_cap_final_helper_overrun(self):
        self._helper_final_meter(7,9)

    def test_initial_exact_cap_final_helper_overrun(self):
        self._helper_final_meter(8,9)

    def test_final_helper_meter_at_cap_releases_authorized_report(self):
        self._helper_final_meter(7,8)

    def _helper_final_meter(self, first, final):
        self.grant("managed_helpers")
        self.assertEqual(self.s.use(helpers=1)["state"],"waiting")
        base=self.s.handle
        def execution(request):
            if request.url.path.endswith("/childA/turns"):
                # This helper finishes after the initial idle-parent meter
                # snapshot. Its final charge belongs to the original job.
                self.s.records[0]["spend_control"]["consumed"]=final
            return base(request)
        with patch.object(self.s,"handle",side_effect=execution):
            self.assertEqual(self.s.settle(first),"failed" if final>8 else "completed")
        if final>8:
            self.assertNotIn("response",self.s.use(helpers=1))
        else:
            self.assertEqual(self.s.use(helpers=1)["response"],self.s.answer)
        self.assertEqual(self.s.window(),(1,final*10000,0))
        self.assertEqual(len(self.s.records),1)
        self.assertEqual(sum(path.endswith("/childA/turns") for path in self.reads),1)
        self.assertEqual(sum(path.endswith("/subagents") for path in self.reads),1)
        self.assertEqual(sum(path.endswith("/childA/items") for path in self.reads),int(final<=8))

    def test_read_cannot_leave_this_session(self):
        self.grant("managed_helpers")
        self.s.use(helpers=2)
        self.ask("openai_request",dict(method="GET",path="/v1/agents/sessions/sess_foreign/items"))
        self.assertEqual((self.reads,self.writes),([],[]))
        self.assertEqual(len(self.s.cancels),1)

    def test_helper_may_not_act_as_the_session_parent(self):
        self.grant("managed_helpers")
        self.s.use(helpers=1)
        self.wrong_root = True
        self.ask("openai_request",dict(method="GET",path="/v1/agents/sessions/$SESSION_ID"))
        self.assertEqual(self.writes,[])
        self.assertEqual(len(self.s.cancels),1)

    def test_helper_limit_mismatch_stops_instead_of_dispatch(self):
        self.grant("managed_helpers")
        self.override = lambda remote: remote["agent"]["multi_agent"].update(max_concurrent_subagents=8)
        self.s.use(helpers=2)
        self.assertEqual(len(self.s.cancels),1)
        self.assertEqual((self.writes,self.reads),([],[]))

    def test_continuity_uses_only_the_original_agent_and_project_after_restart(self):
        self.grant("managed_continuity")
        self.agent.remember("Local writing preference for this editor.")
        self.s.use(continuity=True)
        self.assertEqual(self.s.settle(),"completed")
        project = self.s.wire[0][-1]
        with patch.object(managed.pools,"select",side_effect=AssertionError("Changing the original store")):
            self.s.use("follow-up",continuity=True)
        self.assertEqual(self.s.wire[-1][-1],project)
        pair = [t.get("store_id") for t in self.sent[-1]["agent"]["tools"] if t["type"] in ("memory","history")]
        self.assertEqual(pair,["memory_sess_1","history_sess_1"])
        self.grant("managed_continuity",agent=self.s.f.b)
        item, = managed.menu(self.s.f.b)
        managed.use(self.s.f.b,item,fixture.PURPOSE,dict(fixture.ARGS,continuity=True),"third",current=lambda db:True)
        self.assertEqual(len(self.sent),3)
        self.assertNotIn("store_id",str(self.sent[-1]))
        self.assertNotIn("Local writing preference",str(self.sent))

    def test_public_job_never_attaches_private_continuity(self):
        self.grant("managed_continuity","managed_skills","managed_programmatic")
        self.s.use(continuity=True)
        self.assertEqual(self.s.settle(),"completed")
        item, = managed.menu(self.agent,public=True)
        self.assertNotIn("skills",item["options"])
        self.assertNotIn("programmatic",item["options"])
        managed.use(self.agent,item,fixture.PURPOSE,dict(fixture.ARGS,continuity=True),"outside",current=lambda db:True)
        self.assertEqual(len(self.sent),2)
        self.assertNotIn("store_id",str(self.sent[-1]))

    def test_store_rebinding_is_rejected_on_reconciliation(self):
        self.grant("managed_continuity")
        self.s.use(continuity=True)
        self.s.records[0]["agent"]["tools"][0]["store_id"]="unrelated_store"
        self.assertEqual(self.s.settle(),"failed")
        self.assertEqual(self.s.use(continuity=True)["state"],"failed")

    def test_lost_creation_receipt_then_fresh_continuity_never_posts_twice(self):
        self.grant("managed_continuity")
        self.s.lose=True
        self.s.use(continuity=True)
        self.assertEqual(self.s.settle(),"completed")
        self.assertEqual(self.s.use(continuity=True)["state"],"succeeded")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(len({w[-1] for w in self.s.wire}),1)

    def test_plain_job_reopens_with_its_original_plan_and_settles_once(self):
        self.grant()
        self.assertEqual(self.s.use()["state"], "waiting")
        cold = Agent(self.agent.path)
        self.assertEqual(self.s.use(brief="A different assignment.")["state"], "held")
        with cold.store() as db:
            plan, = db.execute("SELECT settings FROM agent_session_plans")
            settings = json.loads(plan[0])
            self.assertEqual(settings["brief"], fixture.ARGS["brief"])
            self.assertEqual(settings["kind"], "check")
            self.assertFalse(settings["skills"])
        self.assertEqual(self.s.settle(), "completed")
        self.assertEqual(self.s.use()["response"], self.s.answer)
        self.assertEqual(controls.steer(cold, "sample", "Another check.", request_id="done")["state"], "held")
        self.assertIn("observed", managed.status(cold, "sample"))
        self.assertEqual(len(self.sent), 1)

    def test_missing_current_plan_never_creates_a_replacement(self):
        self.grant()
        self.assertEqual(self.s.use()["state"], "waiting")
        with self.agent.store(write=True) as db:
            original, = db.execute("DELETE FROM agent_session_plans RETURNING request,settings")
        cold = Agent(self.agent.path)
        self.assertEqual(controls.steer(cold, "sample", "Another check.", request_id="later")["state"], "held")
        self.assertEqual(self.s.use()["state"], "held")
        self.assertIsNone(self.s.settle())
        self.assertEqual(managed.status(cold, "sample")["state"], "unknown")
        self.assertEqual(self.s.use()["state"], "held")
        with cold.store(write=True) as db:
            self.assertEqual(db.execute("SELECT lease FROM agent_sandboxes").fetchone()[0], "")
            db.execute("INSERT INTO agent_session_plans(request,settings) VALUES(?,?)", tuple(original))
        self.assertEqual(managed.reconcile(cold), "completed")
        self.assertEqual(self.s.use()["response"], self.s.answer)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.writes, [])

    def skill(self):
        if not agent_wasm.engine_path():
            self.skipTest("Requires the worker's real isolated Wasm engine.")
        self.grant("managed_skills","managed_programmatic")
        self.version = self.agent.author(echo(),objective="Practice")
        self.assertTrue(self.version["ok"])
        self.s.use(skills=True,programmatic=True,brief="Repeat compiler tests.")
        tools = self.sent[0]["agent"]["tools"]
        self.assertEqual([t["type"] for t in tools],["function","tool_search","programmatic_tool_calling"])
        self.assertTrue(tools[0]["defer_loading"])
        self.assertNotIn("Saturday",str(self.sent))
        return tools[0]["name"]

    def runs(self):
        with self.agent.store() as db:
            return db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0]

    def test_programmatic_callback_and_lost_ack_replay_one_actual_wasm_run(self):
        name = self.skill()
        self.lose_event=True
        self.ask(name,dict(value="alpha"))
        self.lose_event=False
        self.poll()
        self.poll()
        self.assertEqual(self.runs(),1)
        self.assertEqual(self.reads,["/sess_1/turns/parent"])
        first,second = self.writes
        self.assertEqual(first,second)
        self.assertEqual(json.loads(first[2][0]["output"]),dict(ok=True,value="alpha"))
        self.assertEqual(self.s.settle(),"completed")

    def test_changed_callback_cannot_reuse_old_output(self):
        name = self.skill()
        self.ask(name,dict(value="alpha"))
        self.ask(name,dict(value="other"))
        self.assertEqual(self.runs(),1)
        self.assertEqual(len(self.writes),1)
        self.assertEqual(len(self.s.cancels),1)

    def test_rolled_back_version_holds_the_outstanding_callback(self):
        name = self.skill()
        self.agent.rollback_tool(self.version["id"],self.version["version"],reason="Recheck")
        self.ask(name,dict(value="alpha"))
        self.assertEqual(self.runs(),0)
        self.assertEqual(len(self.writes),0)
        self.assertEqual(len(self.s.cancels),1)

    def signed(self, *, lose=False):
        from tests.test_agent_resource_turn import Resources
        flow = Resources()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.agent = self.s.agent = flow.f.agent
        self.grant(*managed.OPTIONS)
        flow.method = managed.TOOL
        flow.args = json.dumps(dict(brief="Compare public release dates.",cents=8,
                                    kind="research",helpers=2,continuity=True))
        flow.result = self.s.answer = "Two release dates are documented."
        self.s.lose = lose
        note = "Use the private Cedar template for this editor."
        note_id = self.agent.remember(note)
        self.agent.memory(enabled=True,profile="Answer precisely.",core=[note_id])
        flow.ask("Lena asks about the dates. Please compare the published releases.")
        self.assertEqual(flow.wake(),"ready")
        self.assertEqual(flow.wake(),"waiting")
        self.assertIn(note,str(flow.calls[0]))
        # Both decisions run inside the same approved private model. The
        # separate managed service receives only the chosen public brief.
        reminder, = [row for row in flow.calls[1]["your_memory"]["reminders"]
                     if row.get("source_id") == note_id]
        self.assertEqual((reminder["source_kind"],reminder["audience"],reminder["thought"]),
                         ("note","agent_private",note))
        self.assertNotIn(note,str(flow.f.sent))
        self.assertNotIn(note,str(self.sent))
        self.assertNotIn("Lena",str(self.sent))
        return flow

    def reservations(self, *, payer="builds", offset=0):
        with Agent(self.agent.path).store() as db:
            return managed.live_reservations(db,self.agent.actor,payer,self.s.now+offset)

    def test_signed_owner_can_choose_enhanced_session_and_collect_one_answer(self):
        flow = self.signed()
        entry, = [r for r in flow.calls[-1]["resources"] if r["method"]==managed.TOOL]
        self.assertEqual(set(entry["options"]),{"kind","helpers","skills","programmatic","continuity"})
        body, = self.sent
        self.assertEqual(body["input"],json.loads(flow.args)["brief"])
        self.assertEqual([t["type"] for t in body["agent"]["tools"]],
                         ["web_search","memory","history","function","programmatic_tool_calling"])
        self.assertEqual(self.reservations(),1)
        self.assertEqual(self.reservations(offset=61),0)
        self.assertEqual(self.reservations(offset=-1),0)
        self.assertEqual(self.reservations(payer="unrelated"),0)
        self.assertEqual(self.s.window(),(1,80000,1))
        self.assertEqual(flow.wake(),"waiting")
        self.assertEqual(flow.answers(),[])
        self.assertEqual(self.s.settle(),"completed")
        self.assertEqual(self.reservations(),0)
        self.assertEqual(flow.wake(),"completed")
        self.assertEqual(flow.wake(),"idle")
        self.assertEqual(flow.answers(),[self.s.answer])
        self.assertNotIn("Use the private Cedar template for this editor.",str(flow.f.sent))
        self.assertEqual(self.s.window(),(1,30000,0))
        self.assertEqual(len(self.sent),1)
        for name in ("sess_1","childA","root_agent","Unpublished","studio_request"):
            self.assertNotIn(name,str(flow.f.sent))

    def test_signed_owner_ambiguous_create_and_active_lease_do_not_relax_a_payer_hold(self):
        self.signed(lose=True)
        self.assertEqual(self.reservations(),0)
        self.assertEqual(self.s.window(),(1,80000,1))
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(self.reservations(),1)
        self.s.now += 11
        claimed = managed._claim(self.agent)
        self.assertEqual(self.reservations(),0)
        self.assertEqual(self.s.window(),(1,80000,1))
        managed._step(self.agent,claimed)
        self.assertEqual(self.reservations(),1)
        self.agent.pause()
        self.agent.resume()
        self.assertEqual(self.reservations(),0)
        self.assertEqual(len(self.sent),1)

    def test_unsigned_in_progress_has_no_owner_exception(self):
        self.grant("managed_helpers")
        self.s.use(helpers=2)
        self.assertEqual(self.reservations(),0)
        self.assertEqual(self.s.window(),(1,80000,1))

    def test_temporary_cooldown_and_regressed_meter_defer_new_callbacks(self):
        self.grant("managed_helpers")
        self.s.use(helpers=2)
        self.assertEqual(self.s.settle(2,"in_progress"),"unknown")
        self.exhaust = True
        self.ask("openai_request",dict(method="GET",path="/v1/agents/sessions/$SESSION_ID"))
        self.exhaust = False
        wire = len(self.s.wire)
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(len(self.s.wire),wire)
        for invalid in (None,1,-1):
            self.assertEqual(self.s.settle(invalid,"requires_action"),"unknown")
        self.assertEqual((self.reads,self.writes,self.s.cancels),([],[],[]))
        self.assertEqual(self.s.settle(2,"requires_action"),"unknown")
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.s.settle(3),"completed")

    def test_unselected_environment_and_vault_cannot_enable_an_operation(self):
        self.grant("managed_helpers")
        self.s.use(helpers=2)
        self.s.records[0]["environment"]["network"]["access"]="enabled"
        self.ask("openai_request",dict(method="GET",path="/v1/agents/sessions/$SESSION_ID"))
        self.assertEqual(len(self.s.cancels),1)
        self.assertEqual((self.reads,self.writes),([],[]))
        self.assertEqual(self.s.settle(),"failed")
        self.override = lambda r: r.update(vault_ids=["vault_unwanted"])
        self.s.use("vault")
        self.assertEqual(len(self.s.cancels),2)
        self.assertEqual(self.s.window(),(2,110000,1))

    def test_newly_created_store_handles_stay_private_in_updates_and_results(self):
        self.grant("managed_continuity")
        self.s.use(continuity=True)
        for name in ("memory","history"):
            ref = name+"_sess_1"
            self.assertEqual(controls.steer(self.agent,"sample","Check "+ref,request_id=name),
                             {"state":"held"})
        self.s.answer = "Found history_sess_1."
        self.assertEqual(self.s.settle(),"failed")
        self.assertNotIn("response",self.s.use(continuity=True))

    def test_unsent_expired_lease_cannot_create_a_session(self):
        self.grant("managed_helpers")
        args = dict(fixture.ARGS,helpers=1)
        current = lambda db:True
        job,fresh = managed._reserve(self.agent,self.s.entry,fixture.PURPOSE,args,"late",current)
        self.assertTrue(fresh)
        self.s.now += managed._LEASE
        managed._step(self.agent,job,brief=args["brief"],current=current)
        self.assertEqual(self.sent,[])
        self.assertEqual(managed.status(self.agent,"late")["state"],"failed")
        self.assertEqual(self.s.window(),(1,0,0))

    def test_server_can_normalize_the_request_only_tool_search_marker(self):
        def normalized(remote):
            tools = remote["agent"]["tools"]
            tools[:] = [t for t in tools if t["type"]!="tool_search"]
        self.override = normalized
        name = self.skill()
        self.ask(name,dict(value="alpha"),caller=dict(type="program",caller_id="programA"))
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.runs(),1)
        self.assertEqual(self.s.settle(),"completed")

    def test_parent_identity_rollover_never_releases_a_cached_output(self):
        name = self.skill()
        self.lose_event = True
        self.ask(name,dict(value="alpha"))
        self.s.records[0]["agent"]["id"]="changed_parent"
        self.lose_event=False
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.runs(),1)
        self.assertEqual(len(self.s.cancels),1)

    def test_turn_read_exhausting_the_pool_preserves_one_replayable_skill_result(self):
        name = self.skill()
        self.exhaust_turn = True
        self.ask(name,dict(value="alpha"))
        self.exhaust_turn = False
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(self.writes,[])
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.runs(),1)
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.s.settle(),"completed")

    def test_many_distinct_callback_batches_are_bounded_but_replays_are_free(self):
        name = self.skill()
        remote = self.s.records[0]
        remote["status"]="requires_action"
        for i in range(8):
            remote["required_actions"]=[dict(type="function_call",turn_id="parent",name=name,
                call_id=f"call_{i}_{j}",arguments=dict(value="alpha")) for j in range(4)]
            self.assertEqual(self.poll(),"unknown")
        self.assertEqual(self.poll(),"unknown")
        self.assertEqual(self.runs(),32)
        self.assertEqual(len(self.writes),8)
        self.assertEqual(len(self.s.cancels),0)
        self.ask(name,dict(value="alpha"),call_id="one_too_many")
        self.assertEqual(self.runs(),32)
        self.assertEqual(len(self.writes),8)
        self.assertEqual(len(self.s.cancels),1)
