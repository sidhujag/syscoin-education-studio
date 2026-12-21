"""Scripted Responses and managed-session transports over real synthetic workspaces."""
import json
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from studio import (cloud_agents, cloud_provider, cloud_sessions, cloud_skill_tools as wire, cloud_turn,
                    org_runtime, org_sessions, org_skills as skills, org_store as store)
from studio.model import StepError
from tests import test_cloud_provider as http
from tests.test_org_skills import NOW, PUBLIC, approved

MODEL = "gpt-6.3-astra"
SKILL = dict(id=1,revision=1,field="source_words",steps=["delta","absolute","max"])
END = dict(title="Checked",report="Compared the public excerpts.",focus="Review the findings.",
           outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
           team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""),
           project=dict(action="",id=0,title="",body="",status="",lead_id=""),
           deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))


def loaded():
    return [dict(type="reasoning",id="rs_1",summary=[],encrypted_content="opaque"),
            dict(type="tool_search_call",id="ts_1",execution="server",status="completed",
                 call_id=None,arguments={"paths":[wire.NAMESPACE]}),
            dict(type="tool_search_output",id="tso_1",execution="server",status="completed",
                 call_id=None,tools=wire.tools([SKILL])[:1])]


def program():
    return dict(type="program",id="prog_1",call_id="call_prog",fingerprint="opaque",
                code="text(await tools.studio_skills.skill_1_v1({refs:['aida-memory','architecture']}))")


def finished():
    return dict(type="program_output",id="out_1",call_id="call_prog",result='{"ok":true}',status="completed")


def function(n=1, nested=True):
    data = dict(type="function_call",id=f"fc_{n}",call_id=f"call_{n}",namespace=wire.NAMESPACE,
                name="skill_1_v1",arguments=json.dumps({"refs":PUBLIC}))
    if nested:
        data["caller"] = {"type":"program","caller_id":"call_prog"}
    return data


def final():
    value = http.response(END)
    value["output"].insert(0,finished())
    return value


class CloudSkillTools(TestCase):
    def setUp(self):
        self.f = http.HostedProvider()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.settings.update(model=MODEL,context={"skills":[SKILL]})

    def _call(self, output, **kwargs):
        self.f.http.getresponse.return_value = http.reply(http.response(output=output))
        return self.f.call(lookup=True,**kwargs)[0]

    def _payload(self, n=-1):
        return json.loads(self.f.http.request.call_args_list[n].kwargs["body"])

    def test_native_deferred_search_only_when_supported_and_authorized(self):
        self._call(http.response()["output"])
        tools = self._payload()["tools"]
        self.assertEqual([t["type"] for t in tools],["function","namespace","tool_search","programmatic_tool_calling"])
        self.assertNotIn("allowed_callers",tools[0])
        fn = tools[1]["tools"][0]
        self.assertEqual(fn["name"],"skill_1_v1")
        self.assertTrue(fn["defer_loading"] and fn["strict"])
        self.assertEqual(fn["allowed_callers"],["direct","programmatic"])
        for kwargs in (dict(model="test"),dict(context={"skills":[SKILL],"simulation":True}),dict(context={})):
            self._call(http.response()["output"],**kwargs)
            self.assertEqual(len(self._payload()["tools"]),1)
        self.f.gate.return_value = cloud_provider.WITHOUT_LOOKUP
        self._call(http.response()["output"])
        self.assertNotIn("tools",self._payload())
        with self.assertRaises(StepError):
            self._call([*loaded(),function(nested=False)])

    def test_direct_call_preserves_hosted_search_and_reasoning(self):
        output = [*loaded(),function(nested=False)]
        batch = self._call(output)
        self.assertFalse(batch.another_batch)
        self.f.http.getresponse.return_value = http.reply(http.response())
        result,_ = self.f.call(continuation=(batch,[{"ok":True}]))
        self.assertEqual(http.RESULT,result)
        body = self._payload()
        self.assertEqual(body["input"][1:-1],output)
        self.assertEqual(body["input"][-1]["call_id"],"call_1")
        self.assertEqual(body["tool_choice"],"none")

    def test_search_and_skill_calls_use_the_same_completed_commentary_rules(self):
        progress = dict(type="message",role="assistant",phase="commentary",status="completed",
                        content=[dict(type="output_text",text="Looking up the topic.")])
        search = dict(type="function_call",call_id="search",name="search_studio",arguments='{"query":"notes"}')
        for action in (search,function(nested=False)):
            accepted = self._call([*loaded(),progress,action])
            self.assertEqual(accepted.items[-2:], [progress,action])
            for change in (dict(status="incomplete"),dict(role="user"),dict(content=[])):
                with self.subTest(action=action["name"],change=change),self.assertRaises(StepError) as got:
                    self._call([*loaded(),dict(progress,**change),action])
                self.assertEqual(got.exception.usage,(125,34))

    def test_reject_unknown_version_missing_inventory_unexpected_arguments_or_caller(self):
        for output in ([function(nested=False)], [*loaded(),function()],
                       [*loaded(),program(),dict(function(),caller={"type":"program","caller_id":"wrong"})],
                       [*loaded(),program(),dict(function(),arguments='{"refs":["a"],"actor":"marketing"}')],
                       [*loaded(),program(),dict(function(),arguments='{"refs":["a"],"refs":["b"]}')],
                       [*loaded(),program(),dict(function(),name="skill_1_v2")],
                       [*loaded(),program(),dict(function(),name="search_studio")],
                       [*loaded(),program(),function(),function()],
                       [*loaded(),program(),*[function(i) for i in range(5)]],
                       [*loaded(),dict(program(),fingerprint=""),function()],
                       [*loaded(),program(),dict(finished(),status="incomplete"),*http.response()["output"]]):
            with self.subTest(count=len(output)),self.assertRaises(StepError) as got:
                self._call(output)
            self.assertEqual(got.exception.usage,(125,34))

    def _started(self, budget):
        swarm = self.f.started()
        swarm.org_api_model = MODEL
        swarm.org_cloud_engineering = True
        swarm.org_parallelism = 1
        swarm.org_shutdown = Event()
        with store.database(swarm.db_path,write=True) as db:
            db.execute("UPDATE org_control SET budget=?",(budget,))
            db.execute("UPDATE org_api_start SET model=?,budget=?",(MODEL,budget))
            approved(db)
        return swarm

    def worker(self, budget, replies, before=None):
        swarm = self._started(budget)
        with store.database(swarm.db_path,write=True) as db:
            store.event(db,NOW,"owner","message","Compare","Compare source word counts.",peer="coordinator",notify=True)
        def scripted():
            i = self.f.http.getresponse.call_count-1
            if before:
                before(swarm,i)
            return http.reply(replies[i])
        self.f.http.getresponse.side_effect = scripted
        self.assertTrue(org_runtime.process_one(swarm,clock=lambda:NOW))
        with store.database(swarm.db_path) as db:
            turns = list(db.execute("SELECT status,result,charged FROM org_turns ORDER BY id"))
            calls = db.execute("SELECT count(*) FROM org_skill_trials WHERE phase='run'").fetchone()[0]
            return turns,calls

    def test_two_program_pauses_then_final_have_three_individual_usage_receipts(self):
        first = [*loaded(),program(),function(),function(2)]
        second = [function(3)]
        turns,calls = self.worker(3,[http.response(output=first),http.response(output=second),final()])
        self.assertEqual([t["status"] for t in turns],["completed"]*3,[tuple(t) for t in turns])
        self.assertEqual(sum(t["charged"] for t in turns),3)
        self.assertEqual(calls,3)
        self.assertEqual(self.f.http.request.call_count,3)
        final_body = self._payload()
        self.assertEqual(final_body["tool_choice"],"none")
        self.assertEqual(final_body["input"][2:2+len(first)],first)
        prior = [t for t in final_body["input"] if t.get("type")=="function_call_output"]
        self.assertEqual([t["call_id"] for t in prior],["call_1","call_2","call_3"])
        self.assertTrue(all(t["caller"]==function()["caller"] for t in prior))
        self.assertTrue(all(json.loads(t["output"])["ok"] for t in prior))

    def test_two_call_budget_keeps_one_answer_and_no_extra_program(self):
        turns,calls = self.worker(2,[http.response(output=[*loaded(),program(),function()]),final()])
        self.assertEqual([t["status"] for t in turns],["completed"]*2,[tuple(t) for t in turns])
        self.assertEqual(self._payload()["tool_choice"],"none")
        self.assertEqual(calls,1)

    def test_one_call_budget_withholds_all_paid_continuations(self):
        turns,calls = self.worker(1,[http.response(END)])
        self.assertEqual([t["status"] for t in turns],["completed"])
        self.assertNotIn("tools",self._payload())
        self.assertEqual(calls,0)

    def test_rollback_before_commit_interrupts_the_answer_but_preserves_usage(self):
        def rollback(swarm,i):
            if i==1:
                with store.database(swarm.db_path,write=True) as db:
                    skills.adopt(db,"protocol",NOW,1,1,"rollback","Evidence changed.")
        turns,calls = self.worker(2,[http.response(output=[*loaded(),program(),function()]),final()],rollback)
        self.assertEqual([t["status"] for t in turns],["completed","interrupted"],[tuple(t) for t in turns])
        self.assertEqual(sum(t["charged"] for t in turns),2)
        self.assertEqual(calls,1)

    def managed(self):
        swarm = self._started(96)
        with store.database(swarm.db_path,write=True) as db:
            db.execute("UPDATE org_events SET unread=0 WHERE kind='control'")
            org_sessions.configure(db,NOW,dict(revision=0,daily=100,model=MODEL,key_revision=1,
                                   confirm_spend=True),model=MODEL,key_revision=1)
            actor = store.member(db,"rpc")
            key = org_runtime._reserve(db,store.settings(db),"rpc",NOW,model=MODEL)[0]
            db.execute("UPDATE org_turns SET status='completed',finished_at=? WHERE id=?",(NOW,key))
            context = {}
            org_sessions.attach(db,actor,NOW,context,{"properties":{},"required":[]})
            org_sessions.stage(db,actor,key,NOW,context,dict(kind="review",title="Compare source word counts",
                              brief="Review the excerpts.",cents=10,helpers=0))
        job = cloud_sessions._claim(swarm,lambda:NOW)
        self.assertTrue(cloud_sessions._begin(NS(swarm=swarm),job,lambda:NOW))
        return swarm,job

    def test_managed_pins_retries_and_revocation(self):
        swarm,job = self.managed()
        with store.database(swarm.db_path) as db:
            self.assertEqual(skills.session_tools(db,job),job["skills"])
        tools = cloud_agents.plan(job)["agent"]["tools"]
        self.assertEqual([t["type"] for t in tools[-3:]],["function","tool_search","programmatic_tool_calling"])
        self.assertNotIn("allowed_callers",tools[-3])
        action = NS(type="function_call",turn_id="t1",call_id="c1",name="skill_1_v1",arguments=dict(refs=PUBLIC))
        remote = NS(required_actions=[action])
        self.assertEqual(cloud_agents._pending(remote),[])
        calls = cloud_agents._pending(remote,job["skills"])
        self.assertEqual(len(calls),1)
        answer = cloud_sessions._lookup(swarm,job,lambda:NOW,calls)
        self.assertTrue(json.loads(answer[0])["ok"])
        self.assertEqual(answer,cloud_sessions._lookup(swarm,job,lambda:NOW,calls))
        with store.database(swarm.db_path,write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_skill_outputs").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_skill_trials WHERE phase='run'").fetchone()[0],1)
            skills.adopt(db,"protocol",NOW,1,1,"rollback","Not useful.")
            self.assertFalse(skills.session_current(db,job))
        self.assertIsNone(cloud_sessions._lookup(swarm,job,lambda:NOW,calls))

    def test_official_managed_sdk_round_trip_on_mock_transport(self):
        try:
            import httpx2
            import openai
        except ImportError:
            self.skipTest("Needs the worker's OpenAI SDK.")
        swarm,job = self.managed()
        record,acks = {},[]
        def handle(request):
            path = request.url.path.removeprefix("/v1/agents/sessions")
            if request.method=="POST" and not path:
                body = json.loads(request.content)
                self.assertEqual(body["agent"]["tools"][-3]["name"],"skill_1_v1")
                self.assertTrue(body["agent"]["tools"][-3]["defer_loading"])
                for tool in body["agent"]["tools"]:
                    if tool["type"] in ("history","memory"):
                        tool["store_id"] = "example_"+tool["type"]
                record.update(body,id="sess_test",object="agent.session",status="in_progress",
                              required_actions=[],vault_ids=[],created_at=NOW,last_active_at=NOW)
                return httpx2.Response(201,json=record)
            if request.method=="GET" and path=="/sess_test":
                needed = dict(type="function_call",name="skill_1_v1",arguments=dict(refs=PUBLIC),
                              turn_id="t1",call_id="c1")
                return httpx2.Response(200,json=dict(record,status="requires_action",required_actions=[needed]))
            self.assertEqual(path,"/sess_test/events")
            acks.append((request.headers["idempotency-key"],json.loads(request.content)["events"]))
            return httpx2.Response(202,json={})
        client = httpx2.Client(transport=httpx2.MockTransport(handle))
        with openai.OpenAI(api_key="mock",http_client=client,max_retries=0) as sdk:
            api = sdk.beta.agents.sessions
            created = cloud_agents.create(api,job)
            job["session"] = created.session
            for _ in range(2):
                out = cloud_agents.observe(api,job,cancel=False,lookup=lambda calls:
                         cloud_sessions._lookup(swarm,job,lambda:NOW,calls))
                self.assertEqual(out.state,"running")
        self.assertEqual(len(acks),2)
        self.assertEqual(acks[0],acks[1])
        receipt = acks[0][1][0]
        self.assertTrue(json.loads(receipt["output"])["ok"])
        self.assertEqual((receipt["turn_id"],receipt["call_id"]),("t1","c1"))

    def test_official_responses_sdk_preserves_program_call_and_deferred_schema(self):
        try:
            import httpx2
            import openai
        except ImportError:
            self.skipTest("Needs the worker's OpenAI SDK.")
        items = [*loaded(),program(),function()]
        self._call(items)
        packet = self._payload()
        def handle(request):
            self.assertEqual(request.url.path,"/v1/responses")
            self.assertEqual(json.loads(request.content)["tools"],packet["tools"])
            return httpx2.Response(200,json=dict(http.response(output=items),id="resp_1",
                                                object="response",created_at=NOW,model=MODEL))
        client = httpx2.Client(transport=httpx2.MockTransport(handle))
        with openai.OpenAI(api_key="mock",http_client=client,max_retries=0) as sdk:
            received = sdk.responses.create(**packet)
        self.assertEqual(received.output[-1].caller.caller_id,"call_prog")
        self.assertEqual(received.output[-2].fingerprint,"opaque")
        self.assertEqual(received.output[-3].tools[0].name,"studio_skills")
