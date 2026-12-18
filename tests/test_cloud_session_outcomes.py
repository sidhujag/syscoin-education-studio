"""Public SDK wire contract and the real worker loop, with offline, synthetic history only."""
from copy import deepcopy
import json
from threading import Event
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

from studio import cloud_agents, cloud_sessions, org_capacity, org_growth, org_lineage
from studio import org_quality, org_reviews, org_sessions, org_steering, org_store as store
from tests import test_org_quality as quality, test_org_runtime as scripted

try:
    import openai
    import httpx2
    from openai.types.beta.agents.sessions.outcome_evaluation import OutcomeEvaluation
except ImportError:
    raise SkipTest("The managed evaluation wire checks require openai 3.72.0.")


def evaluation(n=1,verdict="pass",status="completed",**fields):
    return {**dict(id=f"evaluation_{n}",turn_id=f"root_{n}",session_id="session_1",
                   outcome_id="outcome_1",iteration=n,status=status,verdict=verdict,
                   error=None,feedback="Do not expose raw evaluator feedback.",
                   usage=dict(input_tokens=140,output_tokens=32,input_tokens_details={"cached_tokens":24})),
            **fields}


def message(i,body,role="assistant"):
    return dict(id=f"message_{i}_{role}",phase="final_answer",turn_id=f"root_{i}",status="completed",
                role=role,type="message",content=[dict(type="output_text" if role=="assistant" else "input_text",
                                                      text=body)])


class ManagedOutcomes(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path=f.path
        self.now=f.now
        self.plans=[]
        self.events=[]
        self.errors=[]
        self.steers=[]
        self.receipts=[evaluation()]
        self.answers=[quality.REPORT]
        self.pages=quality.PAGES
        self.helper=quality.HELPER
        self.helper_page=quality.PAGES[0]
        self.helper_status="completed"
        self.status="idle"
        self.spent=8
        self.lose=False
        self.paginate=False
        self.delay_clear=False
        self.on_evaluate=None
        self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=self.client))
        self.addCleanup(self.assertEqual,self.errors,[])
        self.worker()
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0",(f.now+3600,))
            db.execute("UPDATE org_minds SET next_at=0 WHERE id=?",(quality.AUTHOR,))
            actor=store.member(db,quality.AUTHOR)
            self.boss=actor["parent_id"]
            name=f.swarm.org_api_model
            org_sessions.configure(db,f.now,dict(revision=0,daily=100,key_revision=1,model=name,
                                    confirm_spend=True),model=name,key_revision=1)
            task=dict(quality.TASK,**quality.assigned(db))
        self.assertTrue(f.tick(task=task))

    def worker(self):
        swarm=self.f.swarm
        swarm.org_cloud_engineering=True
        swarm.org_parallelism=2
        swarm.org_shutdown=Event()
        with store.database(self.path,write=True) as db:
            org_capacity.start(db,2,self.now,deployment="",ceiling=2)
        self.service=SimpleNamespace(swarm=swarm,vault=SimpleNamespace(
            metadata=lambda:dict(revision=1),for_sector=lambda sector:"fixture"))

    def tick(self,after=11):
        self.now+=after
        self.assertTrue(cloud_sessions.tick(self.service,clock=lambda:self.now))
        self.assertFalse(self.errors)
        return dict(self.f.one("SELECT * FROM org_sessions WHERE id=1"))

    def receipt(self):
        return json.loads(self.f.one("SELECT receipt FROM org_task_outcomes WHERE job=1")[0])

    def client(self,**kw):
        return httpx2.Client(transport=httpx2.MockTransport(self.handle),**kw)

    def handle(self,request):
        try:
            return self.respond(request)
        except Exception as exc:
            self.errors.append(str(exc)[:240])
            raise

    def respond(self,request):
        self.assertEqual(request.url.host,"api.openai.com")
        path=request.url.path.removeprefix("/v1/agents/sessions")
        reply=httpx2.Response
        if not path and request.method=="POST":
            body=json.loads(request.content)
            self.plans.append(deepcopy(body))
            event,=body.pop("events")
            self.assertEqual(event["type"],"agent.session.input.set_outcome")
            for tool in body["agent"]["tools"]:
                if tool["type"] in ("memory","history"):
                    tool["store_id"]=tool["type"]+"_1"
            self.remote=dict(body,id="session_1",object="agent.session",status="in_progress",vault_ids=[],
                             required_actions=[],created_at=self.now,last_active_at=self.now,
                             outcome=dict(event["outcome"],id="outcome_1",remaining_iterations=2))
            if self.lose:
                return reply(502,json={"error":{"message":"Lost after acceptance"}})
            return reply(201,json=self.remote)
        if path.endswith("/events"):
            event,=json.loads(request.content)["events"]
            self.events.append((event["type"],request.headers["idempotency-key"]))
            if event["type"]=="agent.session.input.clear_outcome":
                if not self.delay_clear:
                    self.remote.pop("outcome",None)
            if event["type"]=="agent.session.input.message":
                self.steers.append(message(1,event["input"][0]["content"][0]["text"],"user"))
            return reply(202,json={})
        more=False
        self.remote.update(status=self.status,spend_control=dict(limit=20,consumed=self.spent))
        if not path:
            self.assertEqual(request.url.params["metadata[studio_request]"],self.remote["metadata"]["studio_request"])
            data=[self.remote]
        elif path=="/session_1":
            return reply(200,json=self.remote)
        elif path=="/session_1/outcomes/outcome_1/evaluations":
            self.assertEqual(request.url.params["order"],"asc")
            if self.on_evaluate:
                self.on_evaluate()
            data=self.receipts
            if self.paginate and len(data)>1:
                if "after" not in request.url.params:
                    data=data[:1]
                    more=True
                else:
                    self.assertEqual(request.url.params["after"],data[0]["id"])
                    data=data[1:]
        elif path=="/session_1/turns":
            data=[dict(id=f"root_{i}",session_id="session_1",status="completed",agent_id="lead",
                       object="agent.session.turn",created_at=self.now,subagent_id=None)
                  for i in range(len(self.answers),0,-1)]
        elif path=="/session_1/items":
            data=[message(i,answer) for i,answer in reversed(list(enumerate(self.answers,1)))]
            data.extend(self.steers)
            data.append(message(1,quality.BRIEF,"user"))
            data[1:1]=[dict(type="web_search_call",id=f"page_{n}",status="completed",
                            turn_id=f"root_{len(self.answers)}",action=dict(type="open_page",url=url))
                       for n,url in enumerate(self.pages)]
        elif path=="/session_1/subagents":
            data=[dict(id="second",session_id="session_1",parent_agent_id="lead",opened_at=self.now,
                       object="agent.session.subagent",status="closed",closed_at=self.now)]
        elif path=="/session_1/subagents/second/turns":
            data=[dict(id="helper",session_id="session_1",status="completed",agent_id="second",
                       object="agent.session.turn",created_at=self.now,subagent_id="second")]
        elif path=="/session_1/subagents/second/items":
            data=[dict(message(3,self.helper),turn_id="helper"),
                  dict(type="web_search_call",id="helper_page",status=self.helper_status,turn_id="helper",
                       action=dict(type="find_in_page",pattern="RPC",url=self.helper_page))]
        elif path=="/v1/agents/memory_stores/memory_1/notes":
            data=[]
        else:
            raise AssertionError(path)
        return reply(200,json=dict(object="list",has_more=more,data=data))

    def review(self,decision):
        with store.database(self.path,write=True) as db:
            boss=store.member(db,self.boss)
            context=dict(you=dict(id=self.boss))
            org_quality.offer(db,boss,self.now,context,dict(properties={},required=[]),org_lineage.Inputs())
            org_quality.review(db,boss,self.now,context,decision)
            return db.execute("SELECT status FROM org_quality WHERE job=1").fetchone()[0]

    def completed_review(self):
        self.tick()
        task=self.tick()
        self.assertEqual((task["state"],task["helper_count"]),("completed",1))
        self.assertEqual(self.receipt()["status"],"pass")
        self.f.restart()
        self.worker()
        with store.database(self.path) as db:
            context=dict(you=dict(id=self.boss))
            org_quality.offer(db,store.member(db,self.boss),self.now,context,
                              dict(properties={},required=[]),org_lineage.Inputs())
            item,=context["quality_inbox"]
            self.assertEqual(item["assessment"],dict(status="pass",evaluations=1,revised=False))
            self.assertEqual(item["result"],task["answer"])
            self.assertNotIn("session_1",str(item))
            self.assertNotIn("root_1",str(item))
            self.assertNotIn("evaluator feedback",str(item))
            self.assertNotIn(self.helper,str(item))
            self.assertFalse(org_reviews._proof(db,quality.AUTHOR))
            return item

    def test_a_native_pass_and_helper_count_alone_are_not_evidence(self):
        self.answers=[quality.RESULT]
        self.pages=[]
        self.helper="A helper answered."
        self.helper_status="incomplete"
        item=self.completed_review()
        self.assertEqual((item["opened_sources"],item["helper_tests"]),([],[]))
        self.assertEqual(self.review(quality.vote(1)),"pending")
        self.assertEqual(self.review(quality.vote(1,outcome="uncertain",complete=False,evidence=[])),"uncertain")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_milestones WHERE kind='verified'")[0],0)

    def test_native_pass_with_an_unopened_citation_keeps_partial_work_uncredited(self):
        self.pages=quality.PAGES[:-1]
        item=self.completed_review()
        self.assertEqual([r["target"] for r in item["opened_sources"]],[1,2,3])
        self.assertEqual(item["helper_tests"],[[1]])
        self.assertEqual(self.review(quality.vote(1)),"pending")

    def test_root_opens_cannot_replace_the_helpers_own_evidence(self):
        self.helper_status="incomplete"
        item=self.completed_review()
        self.assertEqual([r["target"] for r in item["opened_sources"]],[1,2,3,4])
        self.assertEqual(item["helper_tests"],[])
        self.assertEqual(self.review(quality.vote(1)),"pending")

    def test_supported_negative_is_a_finding_and_can_earn_independent_credit(self):
        self.helper_page=quality.PAGES[1]
        self.helper="[2 no] Blue v7 returned the documented RPC error -32601. "+self.helper_page
        item=self.completed_review()
        self.assertEqual(item["helper_tests"],[[2]])
        for receipt,page in zip(item["opened_sources"],quality.PAGES,strict=True):
            start=receipt["start"]
            self.assertEqual(item["result"][start:start+receipt["length"]],page)
        self.assertEqual(self.review(quality.vote(1)),"met")
        with store.database(self.path) as db:
            findings=json.loads(db.execute("SELECT evidence FROM org_task_tests WHERE job=1").fetchone()[0])
            self.assertEqual([v["disposition"] for v in findings],["yes","no","yes","no"])
            self.assertEqual(dict(org_growth._at_work(db,quality.AUTHOR)),{"verified":1})
            self.assertTrue(org_reviews._proof(db,quality.AUTHOR))

    def revised(self,last="pass"):
        self.answers=["An incomplete initial draft.",quality.REPORT]
        self.receipts=[evaluation(1,"needs_revision"),evaluation(2,last)]
        self.remote["outcome"]["remaining_iterations"]=0

    def test_idle_root_cannot_finish_before_a_helper_only_turn(self):
        self.tick()
        handle=self.handle
        def pending(request):
            response=handle(request)
            if request.url.path.endswith("/subagents/second/turns"):
                data=response.json()
                data["data"].insert(0,dict(data["data"][0],id="later",status=status))
                return httpx2.Response(200,json=data)
            return response
        with patch.object(self,"handle",side_effect=pending):
            for status in ("queued","in_progress","waiting"):
                with self.subTest(status=status):
                    task=self.tick()
                    self.assertEqual((task["state"],task["answer"]),("running",""))
                    self.assertEqual(self.receipt()["status"],"pending")
        self.f.restart()
        self.worker()
        self.assertEqual(self.tick()["state"],"completed")
        self.assertEqual(self.receipt()["status"],"pass")
        self.assertEqual(len(self.plans),1)

    def test_session_usage_survives_lost_helper_history_and_unknown_final_cost(self):
        self.tick()
        self.spent=21
        self.remote["usage"]=dict(input_tokens=751,output_tokens=119,total_tokens=870,
                                  input_tokens_details={"cached_tokens":244})
        handle=self.handle
        def interrupted(request):
            if request.url.path.endswith("/subagents/second/items"):
                raise httpx2.ReadError("Lost helper history",request=request)
            return handle(request)
        with patch.object(self,"handle",side_effect=interrupted):
            waiting=self.tick()
        self.assertEqual((waiting["state"],waiting["note"],waiting["answer"]),("running",None,""))
        self.assertEqual((waiting["spent"],waiting["inputs"],waiting["outputs"],waiting["cached"]),
                         (21,751,119,244))
        self.assertEqual(self.receipt()["status"],"pending")
        self.f.restart()
        self.worker()
        self.spent=self.remote["usage"]=None
        final=self.tick()
        self.assertEqual((final["state"],final["answer"]),("completed",quality.REPORT))
        self.assertEqual((final["spent"],final["inputs"],final["peak_cents"]),(None,None,21))
        self.assertEqual(self.receipt()["status"],"pass")
        self.assertEqual(len(self.plans),1)
        with store.database(self.path) as db:
            self.assertEqual(org_sessions.remaining(db,self.now,org_sessions.policy(db),"marketing"),79)
            self.assertEqual(org_sessions.overview(db,self.now)["teams"]["engineering"]["unknown"],1)

    def test_late_session_get_can_only_raise_the_reservation(self):
        self.tick()
        self.spent=23
        handle=self.handle
        def delayed(request):
            reply=handle(request)
            if request.url.path.endswith("/sessions/session_1") and self.spent==23:
                # Another worker takes the expired lease and confirms a result first.
                self.spent=8
                self.remote["usage"]=dict(input_tokens=300,output_tokens=40,total_tokens=340)
                self.tick(after=121)
            return reply
        with patch.object(self,"handle",side_effect=delayed):
            final=self.tick()
        self.assertEqual((final["state"],final["answer"]),("completed",quality.REPORT))
        self.assertEqual((final["spent"],final["inputs"],final["outputs"],final["peak_cents"]),(8,300,40,23))
        self.assertEqual(self.receipt()["status"],"pass")
        self.assertEqual(len(self.plans),1)
        with store.database(self.path) as db:
            self.assertEqual((org_sessions.reserved(db,self.now),org_sessions.active(db)),(23,0))

    def test_bounded_recovery_and_final_evidence_across_cold_restart(self):
        self.lose=True
        self.assertEqual(self.tick()["state"],"unknown")
        plan,=self.plans
        self.assertEqual(plan["spend_control"],{"limit":20})
        event,=plan["events"]
        spec=event["outcome"]
        self.assertEqual((spec["max_iterations"],spec["model"]),(2,self.f.swarm.org_api_model))
        self.assertIn(quality.BRIEF,spec["input"])
        self.assertIn(quality.CRITERION,spec["input"])
        self.assertIn("Amber",spec["input"])
        self.assertNotIn("outlook",spec["input"])
        self.receipts=[]
        row=self.tick()
        self.assertEqual((row["state"],row["note"],row["answer"]),("running",None,""))
        self.receipts=[evaluation(1,None,"in_progress")]
        self.assertEqual(self.tick()["state"],"running")
        self.receipts=[evaluation(1,"needs_revision")]
        self.assertEqual(self.tick()["state"],"running")
        self.assertEqual(self.receipt()["evaluations"][0]["verdict"],"needs_revision")
        with store.database(self.path) as db:
            self.assertEqual((org_sessions.active(db),org_sessions.reserved(db,self.now)),(2,20))
        self.f.restart()
        self.worker()
        self.paginate=True
        self.revised()
        final=self.tick()
        self.assertEqual((final["state"],final["answer"],final["spent"]),("completed",quality.REPORT,8))
        self.assertEqual(len(self.plans),1)
        self.assertFalse(self.events)
        saved=self.receipt()
        self.assertEqual((saved["turn_id"],saved["status"]),("root_2","pass"))
        self.assertEqual([v["inputs"] for v in saved["evaluations"]],[140,140])
        self.assertNotIn("feedback",str(saved))
        self.assertEqual(self.review(quality.vote(1,outcome="revise",route="helpers",cents=15)),"pending")
        self.assertEqual(self.review(quality.vote(1)),"met")
        with store.database(self.path) as db:
            self.assertTrue(org_reviews._proof(db,quality.AUTHOR))
            promotion=org_reviews._evidence(db,quality.AUTHOR,self.now)["proof"]["task"]
            self.assertEqual((promotion["assessment"],promotion["evaluations"],promotion["assessed"]),
                             ("pass",2,4))
            self.assertNotIn("evaluation_1",str(promotion))
            self.assertNotIn("Amber",str(promotion))
            card,=org_sessions.cards(db,self.now)
            self.assertEqual(card["assessment"],dict(status="pass",evaluations=2,revised=True))
            self.assertNotIn("evaluation_1",str(card))
            self.assertEqual(org_sessions.active(db),0)

    def test_final_needs_revision_blocks_credit_and_another_retry(self):
        self.tick()
        self.revised("needs_revision")
        self.assertEqual(self.tick()["state"],"completed")
        self.assertEqual(self.receipt()["status"],"needs_revision")
        self.assertEqual(self.review(quality.vote(1)),"pending")
        self.assertEqual(self.review(quality.vote(1,outcome="revise",route="helpers",cents=15)),"pending")
        self.assertEqual(self.review(quality.vote(1,outcome="uncertain",complete=False)),"uncertain")
        with store.database(self.path) as db:
            self.assertFalse(org_reviews._proof(db,quality.AUTHOR))
            self.assertFalse(dict(org_growth._at_work(db,quality.AUTHOR)))

    def test_mismatched_outcome_or_root_never_confers_approval(self):
        self.tick()
        self.revised()
        with store.database(self.path) as db:
            row=db.execute("SELECT * FROM org_sessions").fetchone()
            job=dict(row,memory="memory_1",history="history_1",**org_quality.assignment(db,row))
        original=deepcopy(self.remote["outcome"])
        for changes in (dict(id="other"),dict(input="Weaken the original requirement."),dict(model="other"),
                        dict(max_iterations=5),dict(remaining_iterations=-1)):
            self.remote["outcome"]=dict(original,**changes)
            with cloud_agents.connection("fixture") as api:
                self.assertEqual(cloud_agents.observe(api.sessions,job,cancel=False).state,"cancel_pending")
        self.remote["outcome"]=original
        for changes in (dict(session_id="other"),dict(id="evaluation_1"),
                        dict(outcome_id="other"),dict(iteration=4),dict(error=dict(code="bad",message="private"))):
            self.receipts=[evaluation(1,"needs_revision"),evaluation(2,**changes)]
            with cloud_agents.connection("fixture") as api:
                self.assertEqual(cloud_agents.observe(api.sessions,job,cancel=False).state,"cancel_pending")
        self.receipts=[evaluation(1,"needs_revision"),evaluation(2,turn_id="unrelated")]
        with cloud_agents.connection("fixture") as api:
            self.assertEqual(cloud_agents.observe(api.sessions,job,cancel=False).state,"failed")
        self.receipts=[evaluation(),evaluation(2)]
        self.assertEqual(self.tick()["state"],"failed")
        self.assertIsNone(self.f.one("SELECT note FROM org_sessions")[0])

    def test_immutable_evaluation_receipt_and_no_reposts_on_disagreement(self):
        self.tick()
        self.receipts=[evaluation(1,"needs_revision")]
        self.assertEqual(self.tick()["state"],"running")
        self.f.restart()
        self.worker()
        self.receipts=[evaluation(1,"pass")]
        self.assertEqual(self.tick()["state"],"stopping")
        self.assertEqual(self.receipt()["evaluations"][0]["verdict"],"needs_revision")
        self.assertEqual(self.tick()["state"],"cancelled")
        self.assertEqual(len(self.plans),1)
        self.assertEqual(len(self.events),2)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_quality")[0],0)

    def test_stop_at_idle_during_evaluation_waits_for_clear_and_releases_once(self):
        self.tick()
        self.receipts=[evaluation(1,None,"queued")]
        self.tick()
        self.delay_clear=True
        self.f.stop()
        self.assertEqual(self.tick()["state"],"stopping")
        self.assertEqual(self.tick()["state"],"stopping")
        self.assertEqual([op for op,key in self.events],
                         ["agent.session.input.clear_outcome","agent.session.input.cancel"])
        self.assertEqual(len({key for op,key in self.events}),2)
        self.remote.pop("outcome")
        final=self.tick()
        self.assertEqual((final["state"],final["answer"],final["note"]),("cancelled","",None))
        self.assertEqual(len(self.plans),1)
        with store.database(self.path) as db:
            self.assertEqual(org_sessions.active(db),0)

    def test_stop_during_terminal_check_retains_usage_without_a_pass_or_note(self):
        self.tick()
        self.on_evaluate=self.f.stop
        final=self.tick()
        self.assertEqual((final["state"],final["spent"],final["answer"],final["note"]),("cancelled",8,"",None))
        self.assertEqual(self.receipt()["status"],"cancelled")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_quality")[0],0)
        self.assertEqual(len(self.plans),1)

    def test_revoked_allowance_while_waiting_for_revision_cancels_in_place(self):
        self.tick()
        self.receipts=[evaluation(1,"needs_revision")]
        self.assertEqual(self.tick()["state"],"running")
        with store.database(self.path,write=True) as db:
            plan=org_sessions.policy(db)
            org_sessions.configure(db,self.now,dict(revision=plan["revision"],daily=0),
                                   model=plan["model"],key_revision=plan["key_revision"])
        self.assertEqual(self.tick()["state"],"stopping")
        self.assertEqual(self.tick()["state"],"cancelled")
        self.assertEqual((len(self.plans),len(self.events)),(1,2))

    def test_evaluation_visible_before_the_matching_answer_waits_across_restart(self):
        self.tick()
        self.revised()
        self.answers=self.answers[:1]
        job=self.tick()
        self.assertEqual((job["state"],job["answer"],job["note"]),("running","",None))
        self.assertEqual(self.receipt()["status"],"pending")
        self.f.restart()
        self.worker()
        self.answers.append(quality.REPORT)
        self.assertEqual(self.tick()["answer"],quality.REPORT)
        self.assertEqual(self.receipt()["status"],"pass")

    def test_zero_based_iterations_and_equivalent_text_input(self):
        self.tick()
        self.revised()
        outcome=self.remote["outcome"]
        outcome["input"]=[dict(type="input_text",text=outcome["input"])]
        for n,record in enumerate(self.receipts):
            record["iteration"]=n
        self.assertEqual(self.tick()["state"],"completed")
        self.assertEqual(self.receipt()["status"],"pass")

    def test_revision_does_not_extend_its_original_deadline(self):
        self.tick()
        self.receipts=[evaluation(1,None,"queued")]
        self.assertEqual(self.tick()["state"],"running")
        self.assertEqual(self.tick(after=org_sessions.QUICK_WINDOW)["state"],"stopping")
        self.assertEqual(self.tick()["state"],"cancelled")
        self.assertEqual(len(self.plans),1)

    def test_awaiting_revision_at_spending_limit_stops_without_recreating(self):
        self.tick()
        self.spent=20
        self.receipts=[evaluation(1,"needs_revision")]
        self.assertEqual(self.tick()["state"],"stopping")
        self.assertEqual(self.tick()["state"],"cancelled")
        self.assertEqual(len(self.plans),1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_quality")[0],0)
        with store.database(self.path) as db:
            self.assertEqual(org_sessions.reserved(db,self.now),20)

    def test_explicit_steer_then_an_evaluator_revision_retains_both_receipts(self):
        self.tick()
        self.status="in_progress"
        with store.database(self.path,write=True) as db:
            org_steering.queue(db,self.now,"owner",1,"Recheck the version numbers.")
        self.tick()
        self.status="idle"
        self.revised()
        final=self.tick()
        self.assertEqual((final["state"],final["answer"]),("completed",quality.REPORT))
        self.assertEqual(self.f.one("SELECT state FROM org_steers")[0],"accepted")
        self.assertEqual(self.receipt()["status"],"pass")
        self.assertEqual(self.review(quality.vote(1)),"pending")

    def test_unrelated_message_during_native_revision_cannot_be_attributed(self):
        self.tick()
        self.revised()
        self.steers=[message(2,"A different question.","user")]
        self.assertEqual(self.tick()["state"],"failed")

    def test_acknowledged_successor_requires_a_matching_direction_in_that_turn(self):
        self.tick()
        self.status="in_progress"
        with store.database(self.path,write=True) as db:
            org_steering.queue(db,self.now,"owner",1,"Recheck the version numbers.")
        self.tick()
        self.status="idle"
        self.revised()
        self.receipts[0]["verdict"]="pass"
        self.steers[0]["turn_id"]="root_2"
        final=self.tick()
        self.assertEqual((final["state"],final["answer"]),("completed",quality.REPORT))
        self.assertEqual(self.receipt()["turn_id"],"root_2")

    def test_failed_evaluation_still_returns_a_readable_answer_without_credit(self):
        self.tick()
        self.receipts=[evaluation(1,None,"failed")]
        self.assertEqual(self.tick()["answer"],quality.REPORT)
        self.assertEqual(self.receipt()["status"],"failed")
        self.assertEqual(self.review(quality.vote(1)),"pending")
        self.assertEqual(self.review(quality.vote(1,outcome="revise",route="helpers",cents=15)),"revise")
