"""Real hosted dispatch against a synthetic HTTPS endpoint and a fresh local workspace."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier,Event
from unittest import TestCase
from unittest.mock import Mock,patch

from studio import (cloud_provider, cloud_usage, org_capacity, org_dispatch, org_knowledge,
                    org_runtime, org_store as store, organization)
from studio.model import StepError
from tests import test_cloud_provider as http


MODEL="gpt-6.3-astra"
PROMPT=dict(system="Check only the arithmetic.",input="17 × 4?",effort="low",query="")
PRIVATE="68, verified in a separate calculation."
END=dict(title="Checked",report="The answer is 68.",focus="Review the findings.",
         outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
         team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""),
         project=dict(action="",id=0,title="",body="",status="",lead_id=""),
         deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))


def invocation(fields=PROMPT, **changes):
    action=dict(type="function_call",name="infer",status="completed",id="fn_1",call_id="request_1",
                arguments=json.dumps(fields))
    action.update(changes)
    return http.response(output=[dict(type="reasoning",id="rs_1",summary=[],encrypted_content="opaque"),
                                 action])


def answer(text=PRIVATE):
    data=http.response(usage={"input_tokens":8,"output_tokens":3,"input_tokens_details":{"cached_tokens":2}})
    data["output"][-1]["content"][0]["text"]=text
    return data


class PrivateInference(TestCase):
    def setUp(self):
        self.f=http.HostedProvider()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.routes=[]
        self.before=self.after=None
        self.f.provider=cloud_provider.Provider(self.f.key,for_sector=self.routed)
        self.swarm=self.f.started()
        self.path=self.swarm.db_path
        self.swarm.org_api_model=MODEL
        self.swarm.org_cloud_engineering=True
        self.swarm.org_parallelism=1
        self.swarm.org_shutdown=Event()
        self.swarm.org_index=None
        self.replies=[invocation(),answer(),http.response(END)]
        self.f.http.getresponse.side_effect=self.respond
        self.reserved=[]

    def routed(self,sector):
        self.routes.append(sector)
        if self.before:
            self.before(len(self.routes))
        return "synthetic-team"

    def respond(self):
        n=self.f.http.request.call_count
        with store.database(self.path) as db:
            self.reserved.append((org_runtime.allowance(db,self.f.now)["calls"],org_dispatch.answers(db,self.f.now)))
        if self.after:
            self.after(n)
        value=self.replies[n-1]
        if isinstance(value,BaseException):
            raise value
        return http.reply(value)

    def send(self,budget=3,*,urgent=True,member="coordinator"):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET budget=?",(budget,))
            db.execute("UPDATE org_api_start SET model=?,budget=?",(MODEL,budget))
            if urgent:
                store.event(db,self.f.now,"owner","message","Question","Check this private draft for me.",
                            peer=member,notify=True)
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.f.now))
        return self.rows()

    def rows(self):
        with store.database(self.path) as db:
            return [dict(row) for row in db.execute("""SELECT t.*,r.effort FROM org_turns t JOIN org_reasoning r
                                                       ON r.turn_id=t.id ORDER BY t.id""")]

    def wire(self):
        return [json.loads(c.kwargs["body"]) for c in self.f.http.request.call_args_list]

    def stop(self):
        with store.database(self.path) as db:
            version=store.settings(db)["version"]
        organization.act(self.swarm,dict(action="stop",request_id="stop-now",version=version),now=self.f.now)

    def notes(self):
        with store.database(self.path,write=True) as db:
            aster=store.member(db,"coordinator")
            other=store.member(db,"engineering")
            other_note=store.remember(db,self.f.now-10,"owner","personal",other,"note",
                                      "Saffron","Engineering-only details.","Private note")
            mine=store.remember(db,self.f.now-9,"owner","personal",aster,"note",
                                "Saffron","The approved cover is blue.","Private note")
            for n in range(12):
                store.remember(db,self.f.now-8,"owner","personal",aster,"note",
                               "Background",f"Unrelated text {n}.","Notebook")
        return mine,other_note

    def test_minimal_payload_private_return_and_all_receipts(self):
        self.notes()
        rows=self.send()
        self.assertEqual([r["status"] for r in rows],["completed"]*3,rows)
        self.assertEqual(self.reserved,[(1,2),(2,1),(3,0)])
        start,thought,finish=self.wire()
        self.assertIn("infer",[t.get("name") for t in start["tools"]])
        self.assertFalse(start["parallel_tool_calls"])
        self.assertEqual(thought,dict(model=rows[0]["model"],store=False,max_output_tokens=1024,
                                     instructions=PROMPT["system"],input=PROMPT["input"],reasoning={"effort":"low"}))
        self.assertEqual(finish["tool_choice"],"none")
        self.assertEqual(finish["input"][-1],dict(type="function_call_output",call_id="request_1",output=PRIVATE))
        self.assertEqual(finish["input"][-3]["encrypted_content"],"opaque")
        self.assertEqual([r["charged"] for r in rows],[1,1,1])
        self.assertEqual([(r["input_tokens"],r["output_tokens"]) for r in rows],[(125,34),(8,3),(125,34)])
        self.assertEqual([r["effort"] for r in rows],[start["reasoning"]["effort"],"low",start["reasoning"]["effort"]])
        self.assertEqual([r["member_id"] for r in rows],["coordinator"]*3)
        self.assertEqual([r["model"] for r in rows],[start["model"]]*3)
        self.assertEqual(self.routes,[self.routes[0]]*3)
        self.f.key.assert_not_called()
        with store.database(self.path) as db:
            self.assertFalse(org_dispatch.blocked(db))
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],1)
            self.assertEqual(cloud_usage.summary(db,self.f.now)["cached"],2)
            saved=" ".join(db.iterdump())
            for private in ("synthetic-team",PRIVATE,PROMPT["input"],PROMPT["system"],"opaque"):
                self.assertNotIn(private,saved)

    def test_optional_query_and_inherited_effort(self):
        self.notes()
        self.replies[0]=invocation(dict(PROMPT,query="saffron",system="",effort=""))
        self.send()
        initial,child,_=self.wire()
        self.assertEqual(child["reasoning"],initial["reasoning"])
        self.assertNotIn("instructions",child)
        memory,prompt=child["input"]
        self.assertEqual(json.loads(memory["content"]),dict(notes=[dict(title="Saffron",
                                                                   body="The approved cover is blue.")]))
        self.assertEqual(prompt,dict(role="user",content=PROMPT["input"]))
        self.assertNotIn("Engineering-only",str(self.wire()))
        self.assertNotIn("Unrelated text",str(child))

    def test_direct_request_without_invocation_costs_one_call(self):
        self.replies=[http.response(END)]
        self.assertEqual(len(self.send(10)),1)
        packet,=self.wire()
        self.assertIn("infer",[t.get("name") for t in packet["tools"]])
        with store.database(self.path) as db:
            self.assertEqual(org_dispatch.answers(db,self.f.now),0)

    def test_two_calls_only_offer_search(self):
        self.replies=[http.response(END)]
        self.send(2)
        primary,=self.wire()
        self.assertEqual([t.get("name") for t in primary["tools"]],["search_studio"])
        self.assertEqual(self.reserved,[(1,1)])

    def test_unoffered_self_call_cannot_spend_a_second_call(self):
        row,=self.send(2)
        self.assertEqual((row["status"],row["charged"]),("failed",1))
        self.assertEqual(len(self.wire()),1)

    def test_last_call_has_no_tools(self):
        self.replies=[http.response(END)]
        self.send(1)
        self.assertNotIn("tools",self.wire()[0])

    def test_withdrawal_before_child_send_keeps_only_first_receipt(self):
        mine,_=self.notes()
        self.replies[0]=invocation(dict(PROMPT,query="saffron"))
        def withdraw(n):
            if n==2:
                with store.database(self.path,write=True) as db:
                    org_knowledge.withdraw(db,mine,now=self.f.now)
        self.before=withdraw
        rows=self.send()
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(0,"interrupted")])
        self.assertEqual(len(self.wire()),1)
        with store.database(self.path) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})

    def test_stop_during_child_retains_its_usage_and_sends_no_answer(self):
        self.after=lambda n:self.stop() if n==2 else None
        rows=self.send()
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],[("completed",34),("interrupted",3)])
        self.assertEqual(len(self.wire()),2)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],0)
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})

    def test_stop_before_final_delivery_holds_preparation(self):
        self.before=lambda n:self.stop() if n==3 else None
        rows=self.send()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],
                         [("completed",1),("completed",1),("interrupted",0)])
        self.assertEqual(len(self.wire()),2)

    def test_unknown_child_receipt_cannot_replay_after_restart(self):
        self.replies[1]=TimeoutError()
        rows=self.send(20)
        self.assertEqual([(r["charged"],r["input_tokens"]) for r in rows],[(1,125),(1,None)])
        store.init(self.path,self.f.now+901)
        with store.database(self.path,write=True) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})
            db.execute("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!='coordinator'",(self.f.now+3600,))
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.f.now+901))
        self.assertEqual(len(self.wire()),2)

    def test_nested_tool_output_is_not_executed(self):
        self.replies[1]=invocation()
        rows=self.send()
        self.assertEqual([r["status"] for r in rows],["completed","failed"])
        self.assertEqual(len(self.wire()),2)
        with store.database(self.path) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})

    def test_child_usage_is_required_even_for_trivial_text(self):
        self.replies[1]=dict(answer(),usage=None)
        rows=self.send()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],[("completed",1),("failed",1)])
        with store.database(self.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.f.now)["awaiting"],1)
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})

    def test_no_tool_can_choose_a_model_actor_program_or_key(self):
        cases=[invocation(dict(PROMPT,**{key:value})) for key,value in (
            ("model",MODEL),("actor","marketing"),("key","placeholder"),("tools",[]),
            ("system","a"*1001),("input",""),("input","a"*3001),("query","q"*301),
            ("effort","persistent"),("effort","max"),("input",True))]
        cases.extend((invocation(caller={"type":"program","caller_id":"foo"}),invocation(namespace="studio_skills"),
                      invocation(arguments='{"system":"","input":"one","input":"two","query":"","effort":""}')))
        for data in cases:
            self.f.http.getresponse.side_effect=None
            self.f.http.getresponse.return_value=http.reply(data)
            with self.assertRaises(StepError) as err:
                self.f.call(lookup=True,infer=True)
            self.assertEqual(err.exception.usage,(125,34))

    def test_escaped_unicode_payload_never_grows_the_hidden_context(self):
        value="🗺"*1450
        self.replies[0]=invocation(dict(PROMPT,system="",input=value))
        self.assertGreater(len(self.replies[0]["output"][-1]["arguments"]),8192)
        self.send()
        child=self.wire()[1]
        self.assertEqual(child["input"],value)
        self.assertEqual(set(child),{"model","input","store","reasoning","max_output_tokens"})

    def test_no_tool_when_reader_or_decision_scope_was_supplied(self):
        for field in ("simulation","decision_request"):
            with self.assertRaises(StepError) as err:
                self.f.call(lookup=True,infer=True,context={field:True})
            self.assertTrue(err.exception.unspent)
        self.assertFalse(self.wire())

    def test_hourly_window_with_two_remaining_still_allows_a_search(self):
        with store.database(self.path,write=True) as db:
            now=self.f.now-1000
            db.executemany("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,sent_at,
                            status,charged,finished_at) VALUES('coordinator',1,?,?,?,?,'completed',1,?)""",
                           [(now,now+10,MODEL,now,now)]*4)
        self.replies=[http.response(END)]
        self.send(36,urgent=False)
        first,=self.wire()
        self.assertEqual([t["name"] for t in first["tools"]],["search_studio"])

    def parallel(self,budget):
        # Both workers leave preflight before either can finish the initial request.
        sent=[]
        barrier=Barrier(2,timeout=8)
        def connect(*args,**kwargs):
            conn=Mock()
            def respond(method,path,*,body,headers):
                item=json.loads(body)
                sent.append(item)
                if "text" not in item:
                    result=answer()
                elif item.get("tool_choice")=="none":
                    result=http.response(END)
                else:
                    barrier.wait()
                    tools=[t.get("name") for t in item.get("tools",())]
                    if "infer" in tools:
                        result=invocation()
                    elif "search_studio" in tools:
                        result=invocation(name="search_studio",arguments='{"query":"saffron"}')
                    else:
                        result=http.response(END)
                conn.getresponse.return_value=http.reply(result)
            conn.request.side_effect=respond
            return conn
        swarm=self.swarm
        swarm.org_parallelism=2
        with store.database(self.path,write=True) as db:
            org_capacity.start(db,2,self.f.now,deployment="",ceiling=2)
            db.execute("UPDATE org_control SET budget=?",(budget,))
            db.execute("UPDATE org_api_start SET model=?,budget=?",(MODEL,budget))
            for member in ("coordinator","engineering"):
                store.event(db,self.f.now,"owner","message","Private","Please check the scale.",
                            peer=member,notify=True)
        with patch.object(cloud_provider,"HTTPSConnection",side_effect=connect),ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(org_runtime.process_one,swarm,clock=lambda:self.f.now) for _ in range(2)]
            self.assertTrue(all(f.result() for f in futures))
        rows=self.rows()
        self.assertEqual(len(sent),budget,rows)
        self.assertEqual(len(rows),budget)
        self.assertTrue(all(row["status"]=="completed" and row["charged"] for row in rows),rows)
        self.assertEqual(sum("text" not in item for item in sent),max(budget-4,0))
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers").fetchone()[0],2)
            self.assertFalse(org_dispatch.blocked(db))
            self.assertEqual(org_dispatch.answers(db,self.f.now),0)

    def test_two_simultaneous_answers(self):
        self.parallel(2)

    def test_one_search_and_two_simultaneous_answers(self):
        self.parallel(3)

    def test_two_simultaneous_searches_and_answers(self):
        self.parallel(4)

    def test_one_inference_one_search_and_two_answers(self):
        self.parallel(5)

    def test_two_simultaneous_inferences_and_answers(self):
        self.parallel(6)

    def test_new_sector_between_preparation_and_dispatch_invalidates_the_private_context(self):
        def move(n):
            if n==2:
                with store.database(self.path,write=True) as db:
                    db.execute("UPDATE org_members SET sector='marketing' WHERE id='protocol'")
        self.before=move
        rows=self.send(member="protocol")
        self.assertEqual(rows[0]["member_id"],"protocol")
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(0,"interrupted")])
        self.assertEqual(len(self.wire()),1)

    def test_withdrawal_during_final_response_prevents_the_commit(self):
        own,_=self.notes()
        self.replies[0]=invocation(dict(PROMPT,query="saffron"))
        def withdraw(n):
            if n==3:
                with store.database(self.path,write=True) as db:
                    org_knowledge.withdraw(db,own,now=self.f.now)
        self.after=withdraw
        rows=self.send()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],
                         [("completed",1),("completed",1),("interrupted",1)])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers").fetchone()[0],0)
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})

    def test_model_grant_revoked_at_private_send_boundary(self):
        def revoke(n):
            if n==2:
                with store.database(self.path,write=True) as db:
                    db.execute("UPDATE org_api_start SET model='another-model'")
        self.before=revoke
        rows=self.send()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],[("completed",1),("interrupted",0)])
        self.assertEqual(len(self.wire()),1)

    def test_sdk_serializes_the_exact_plain_text_payload(self):
        import httpx2
        from openai import OpenAI
        self.send()
        child=self.wire()[1]
        seen=[]
        def handle(request):
            seen.append(json.loads(request.content))
            return httpx2.Response(200,json=dict(answer(),id="resp_mock",object="response"))
        with OpenAI(api_key="fixture",max_retries=0,base_url="https://api.openai.com/v1",
                    http_client=httpx2.Client(transport=httpx2.MockTransport(handle))) as client:
            self.assertEqual(client.responses.create(**child).output_text,PRIVATE)
        self.assertEqual(seen,[child])

    def test_lost_worker_between_private_check_and_answer_never_retries_the_check(self):
        class ProcessLost(BaseException):
            pass
        def crash(n):
            if n==3:
                raise ProcessLost()
        self.before=crash
        with self.assertRaises(ProcessLost):
            self.send(12)
        self.before=None
        self.assertEqual(len(self.wire()),2)
        rows=self.rows()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],
                         [("completed",1),("completed",1),("preparing",0)])
        store.init(self.path,self.f.now+901)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!='coordinator'",(self.f.now+3600,))
            self.assertEqual([e["turn_id"] for e in org_dispatch.held(db,self.f.now+901)],[rows[-1]["id"]])
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.f.now+901))
        self.assertEqual(len(self.wire()),2)

    def test_model_already_chosen_for_the_member_carries_through_all_calls(self):
        reserve=org_runtime._reserve
        assigned="example-model.2"
        def choose(db,ctl,actor,now,**kw):
            if not db.execute("SELECT 1 FROM org_turns").fetchone():
                kw["model"]=assigned
            return reserve(db,ctl,actor,now,**kw)
        with patch.object(org_runtime,"_reserve",choose):
            rows=self.send()
        self.assertEqual([r["model"] for r in rows],[assigned]*3)
        self.assertEqual([m["model"] for m in self.wire()],[assigned]*3)
