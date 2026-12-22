"""Portal payloads through the hosted HTTP boundary, using local data and no provider calls."""
from importlib.util import find_spec
import json
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if (not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx","httpx2"))):
    raise SkipTest("Requires the hosted API and test client dependencies.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_routes, org_sessions, org_store
from tests import test_cloud_direct as local


API="/api/studio?op="
ORIGIN="https://studio.example.invalid"


class PortalRequests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("offline")))
        fixture=local.Direct()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.service=service=fixture.s
        service.config=SimpleNamespace(origin=ORIGIN,alias="",model="test-chat",workers=2)
        service.presence=lambda:(fixture.now,True)
        service.swarm.org_deployment="test-build"
        service.swarm.org_routes=(org_routes.Route("openai","test-plus",sectors=("engineering",)),)
        service.identity=Mock()
        self.owner=cloud_identity.Principal("owner@example.invalid","owner",fixture.now+900,fixture.now+300)
        service.identity.validate.return_value=self.owner
        self.client=self.open()
        with org_store.database(fixture.path) as db:
            plan=org_routes.settings(db,service.swarm)
        self.grant=dict(revision=plan["revision"],routes=[plan["choices"][0]["id"]])
        self.start=dict(action="start",request_id="start-1",version=1,goal="Compare the two examples.",
                        budget=12,model="test-chat",key_revision=7,staffing=True,concurrency=2,
                        confirm_spend=True,inference_routes=self.grant)
        self.allow=dict(revision=0,model="test-chat",key_revision=7,daily=405,confirm_spend=True,
                        team_caps={"marketing":0,"engineering":201})
        self.site=dict(job=1,ticket="a"*64,decision="submit",method="form",fields={"label":"synthetic"})

    def open(self):
        return self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN,
            headers={"X-Studio-Request":"1","Origin":ORIGIN}))

    def post(self,op,data,status=200):
        result=self.client.post(API+op,json=data)
        self.assertEqual(result.status_code,status,result.text)
        return result.json()

    def state(self):
        with org_store.database(self.service.swarm.db_path) as db:
            return (org_store.settings(db)["version"],org_routes.settings(db,self.service.swarm)["active"],
                    org_sessions.overview(db,0)["revision"])

    def test_owner_target_survives_the_wire_or_is_rejected_before_retry_lookup(self):
        proposal=dict(decision="assign",title="Check",brief="Measure throughput.",criterion="Check each result.",
                      trial_rule=dict(minimum_executions=2,trial_check="target",comparator="gte",
                                      target="replace",benchmark_minimums={}))
        def submit(token,status,op="research-scope"):
            data=proposal if op=="research-preview" else dict(proposal,version=1,request_id="target-1",
                                                            member_id="protocol-research",subjects=["Throughput"])
            body=json.dumps(data).replace('"replace"',token)
            reply=self.client.post(API+op,content=body,headers={"Content-Type":"application/json"})
            self.assertEqual(reply.status_code,status,reply.text)
            return reply.json()
        rounded="0.37500000000000001"
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        submit(rounded,403)
        self.service.identity.validate.return_value=self.owner
        for op in ("research-preview","research-scope"):
            self.assertEqual(submit(rounded,400,op)["code"],"trial_rule")
        self.assertEqual(submit("0.375",200,"research-preview")["trial_rule"]["target"],0.375)
        first=submit("0.375",200)
        submit(rounded,400)
        submit("0.3750000000000001",409)
        self.assertEqual(submit("375e-3",200),first)
        board=self.client.get(API+"briefing").json()
        item,=board["research"]
        self.assertEqual(item["trial_rule"]["target"],0.375)
        self.assertEqual(sorted(board["measurements"]),board["benchmarks"])
        for info in board["measurements"].values():
            self.assertTrue(info["metric"] and info["unit"])

    def test_check_run_requirements_has_no_effect_and_uses_the_same_split_as_saving(self):
        route="research-preview"
        source="The paper reports these counts: “lookup-v1: 3 trials\nzksys-rpc-v1: 1 trial.”"
        proposal=dict(decision="assign",title="Compare",brief=source,
                      criterion="For our local runs, use those counts. All runs must meet their targets.")
        def ledger():
            with org_store.database(self.service.swarm.db_path) as db:
                return (self.state(),db.execute("SELECT count(*) FROM org_events").fetchone()[0],
                        [tuple(r) for r in db.execute("SELECT id,next_at FROM org_minds ORDER BY id")])
        before=ledger()
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        self.post(route,proposal,403)
        self.service.identity.validate.return_value=self.owner
        for extra in (dict(subjects=["Blue"]),dict(request_id="unused"),dict(decision="confirm"),
                      dict(trial_rule=dict(more={})),dict(title="")):
            self.post(route,dict(proposal,**extra),400)
        self.assertEqual(self.post(route,proposal,400)["code"],"trial_rule")
        self.assertIsNone(self.post(route,dict(proposal,criterion="Cite the findings.",trial_rule=None))["trial_rule"])
        proposal.update(trial_rule=dict(minimum_executions=4,trial_check="meet_target",
                                        benchmark_minimums={"lookup-v1":3,"zksys-rpc-v1":1}))
        over=dict(proposal["trial_rule"],minimum_executions=8,
                  benchmark_minimums={"lookup-v1":7,"zksys-rpc-v1":2})
        warning=self.post(route,dict(proposal,trial_rule=over),400)
        self.assertEqual(warning["field"],"benchmark_minimums")
        self.assertIn("split",warning["error"])
        preview=self.post(route,proposal)
        self.assertEqual(preview["benchmark_minimums"],{"lookup-v1":3,"zksys-rpc-v1":1})
        self.assertEqual(preview["trial_rule"]["minimum_executions"],4)
        self.assertTrue(preview["trial_approved"])
        self.assertEqual(ledger(),before)
        who=dict(version=1,member_id="protocol-research",subjects=["Benchmarks"])
        self.post("research-scope",dict(proposal,**who,request_id="first"))
        item,=self.client.get(API+"briefing").json()["research"]
        self.assertEqual(item["scope_revision"],1)
        self.assertEqual({k:item[k] for k in preview},preview)
        before=ledger()
        edit=dict(decision="amend",member_id=item["author"],scope_id=item["scope_id"],scope_revision=1,
                  brief=source,criterion="Run two fresh trials of each benchmark locally. All runs must meet their targets.",
                  trial_rule=dict(trial_check="meet_target",minimum_executions=4,
                                  benchmark_minimums={"lookup-v1":2,"zksys-rpc-v1":2}))
        self.post(route,dict(edit,scope_revision=2),409)
        self.post(route,dict(edit,scope_id=2),409)
        weak=self.post(route,dict(edit,trial_rule=dict(edit["trial_rule"],minimum_executions=3)),400)
        self.assertEqual(weak["code"],"trial_rule")
        self.assertEqual(weak["field"],"minimum_executions")
        updated=self.post(route,edit)
        self.assertEqual(updated["benchmark_minimums"],{"lookup-v1":2,"zksys-rpc-v1":2})
        self.assertTrue(updated["trial_approved"])
        self.assertEqual(ledger(),before)
        self.post("research-scope",dict({**edit,**who},request_id="second",reason="Use balanced samples."))
        actual,=self.client.get(API+"briefing").json()["research"]
        self.assertEqual(actual["scope_revision"],2)
        self.assertEqual({k:actual[k] for k in updated},updated)
        self.post(route,edit,409)

    def test_owner_research_scope_is_versioned_before_any_session_is_enabled(self):
        payload=dict(version=1,request_id="research-1",member_id="protocol-research",decision="assign",
                     title="Client check",brief="Compare all clients.",criterion="Report method support.",trial_rule=None,
                     subjects=["Red","Blue","Green","Amber"])
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        self.post("research-scope",payload,403)
        self.service.identity.validate.return_value=self.owner
        for bad in ([],["Red"," ＲＥＤ "],["Red",{}],["x"]*9):
            self.post("research-scope",dict(payload,subjects=bad),400)
        receipt=self.post("research-scope",payload)
        self.assertEqual((receipt["scope_id"],receipt["scope_revision"]),(1,1))
        self.client=self.open()
        self.assertEqual(self.post("research-scope",payload),receipt)
        self.post("research-scope",dict(payload,subjects=["Red"]),409)
        item,=self.client.get(API+"briefing").json()["research"]
        self.assertEqual((item["author"],item["subjects"]),(payload["member_id"],payload["subjects"]))
        self.assertIn("Enable managed sessions",item["waiting"])
        amendment=dict(version=1,request_id="research-2",member_id=payload["member_id"],decision="amend",
            scope_id=1,scope_revision=1,subjects=["Red"],brief="Check Red separately.",
            criterion="Report method support for Red.",reason="One client per round.")
        self.post("research-scope",dict(amendment,member_id="engineering"),409)
        changed=self.post("research-scope",amendment)
        self.assertEqual(changed["scope_revision"],2)
        self.post("research-scope",dict(amendment,request_id="stale"),409)
        self.assertEqual(self.post("research-scope",amendment),changed)
        closed=dict(version=1,request_id="research-3",member_id=payload["member_id"],decision="decline",
                    scope_id=1,scope_revision=2,reason="Hold testing.")
        self.assertEqual(self.post("research-scope",closed)["scope_revision"],3)
        self.assertEqual(self.client.get(API+"briefing").json()["research"],[])
        self.assertEqual(self.state(),(1,[],0))

    def test_portal_start_is_pinned_and_replays_once(self):
        first=self.post("control",self.start)
        self.client=self.open()
        self.assertEqual(self.post("control",self.start),first)
        self.post("control",dict(self.start,inference_routes=dict(self.grant,routes=[])),409)
        self.assertEqual(self.state(),(2,self.grant["routes"],0))
        self.post("control",dict(action="stop",request_id="stop-1",version=2))
        self.assertEqual(self.state(),(3,[],0))

    def test_allowance_preserves_zero_and_shared_and_cannot_reuse_a_revision(self):
        saved=self.post("sessions",self.allow)
        self.assertEqual(saved["team_caps"],self.allow["team_caps"])
        self.assertEqual([saved["teams"][team]["remaining"] for team in ("marketing","engineering","studio")],
                         [0,201,405])
        self.client=self.open()
        self.post("sessions",self.allow,409)
        self.post("sessions",dict(self.allow,team_caps={"marketing":10}),409)
        self.assertEqual(self.state(),(1,[],1))
        self.service.identity.validate.side_effect=lambda session,fresh=False:None if fresh else self.owner
        self.assertEqual(self.post("sessions",dict(daily=0,revision=1))["daily"],0)

    def test_nested_values_do_not_replace_owner_or_confirmation_checks(self):
        for role,status in (("viewer",403),("stale",428)):
            self.service.identity.validate.side_effect=lambda session,fresh=False:(
                None if fresh else self.owner if role=="stale" else SimpleNamespace(role=role))
            for op,data in (("control",self.start),("sessions",self.allow),("browser",self.site)):
                self.post(op,data,status)
        self.service.identity.validate.side_effect=None
        for op,data in (("control",self.start),("sessions",self.allow)):
            self.post(op,dict(data,confirm_spend=False),400 if op=="control" else 409)
            self.post(op,dict(data,key_revision=8),409)
            self.post(op,dict(data,model="different-model"),409)
        self.assertEqual(self.state(),(1,[],0))

    def test_invalid_grants_do_not_start_the_team_or_change_limits(self):
        for value in (None,[],{"revision":"a"},{"routes":[{}],"revision":"b"},
                      dict(self.grant,extra=True),dict(self.grant,routes=self.grant["routes"]*2)):
            with self.subTest(grant=value):
                self.post("control",dict(self.start,inference_routes=value),400)
        for value in (dict(self.grant,revision="0"*64),dict(self.grant,routes=["openai:other"])):
            self.post("control",dict(self.start,inference_routes=value),409)
        for value in (None,[],{"marketing":True},{"engineering":406},{"studio":-1},
                      {"unknown":1},{"marketing":"0"},{"developers":{}},{"community":[1]}):
            with self.subTest(caps=value):
                self.post("sessions",dict(self.allow,team_caps=value),400)
        self.assertEqual(self.state(),(1,[],0))

    def test_nested_duplicates_and_cross_operation_objects_stay_invalid(self):
        for op,data,key,part in (("control",self.start,"inference_routes",'"routes":[]'),
                                 ("sessions",self.allow,"team_caps",'"marketing":1'),
                                 ("browser",self.site,"fields",'"label":"other"')):
            raw=json.dumps(data).replace('"'+key+'": {','"'+key+'": {'+part+',')
            result=self.client.post(API+op,content=raw,headers={"Content-Type":"application/json"})
            self.assertEqual(result.status_code,400)
        with patch.object(self.service,"handle",side_effect=AssertionError("Unexpected dispatch")) as handle:
            for op,data in (("control",dict(self.start,action="stop")),("sessions",dict(self.start)),
                            ("message",self.site),("browser",dict(self.site,decision="approve")),
                            ("browser",dict(self.site,fields={"label":{}})),("sessions",dict(self.allow,other={}))):
                self.post(op,data,400)
            handle.assert_not_called()
        self.assertEqual(self.state(),(1,[],0))

    def test_browser_submission_reaches_only_the_bound_prompt(self):
        from tests.test_session_budgets import TeamLimits
        session=TeamLimits()
        self.addCleanup(session.doCleanups)
        session.setUp()
        session.configure()
        job=session.stage(kind="browser")
        session.tick()
        session.remote.status="requires_action"
        session.remote.required_actions=[SimpleNamespace(
            type="computer_use_approval_request",request_id="r1",turn_id="t1",request=SimpleNamespace(
                type="browser_authentication",credential_origin=ORIGIN,reason="Synthetic prompt",
                fields=[SimpleNamespace(id="label",label="Test label",type="text",required=True)],
                options=[SimpleNamespace(id="form",label="Test method",field_ids=["label"])]))]
        session.tick()
        self.service.swarm=session.service.swarm
        self.service.vault=session.service.vault
        with session.db() as db:
            card,=org_sessions.cards(db,session.f.now)
        data=dict(self.site,job=job,ticket=card["browser"]["ticket"])
        self.post("browser",dict(data,fields={"other":"synthetic"}),400)
        self.post("browser",dict(data,method="other"),400)
        self.post("browser",dict(data,ticket="0"*64),409)
        self.assertEqual(session.events,[])
        self.assertEqual(self.post("browser",data),{"accepted":True})
        self.post("browser",data,409)
        self.assertEqual(session.events,["agent.session.input.computer_use_approval_request_result"])

    def test_knowledge_list_and_source_are_repeatable_owner_reads(self):
        before=self.state()
        listing=self.client.get(API+"knowledge&kind=guide")
        self.assertEqual(listing.status_code,200,listing.text[:160])
        body=listing.json()
        self.assertGreater(body["total"],0)
        entry=body["items"][0]
        self.assertNotIn("body",entry)
        request=API+"knowledge&item="+entry["key"]
        first=self.client.get(request).json()
        self.assertEqual(first["item"]["key"],entry["key"])
        self.assertTrue(first["item"]["body"])
        self.assertEqual(first,self.client.get(request).json())
        self.assertEqual(before,self.state())

    def test_knowledge_rejects_invalid_queries_and_unavailable_references(self):
        for query,status in [("kind=role",400),("search="+"a"*241,400),("member=coordinator",400),
                            ("kind=note&kind=guide",400),("item=method:99999",409)]:
            with self.subTest(query=query):
                result=self.client.get(API+"knowledge&"+query)
                self.assertEqual(result.status_code,status,result.text[:160])

    def test_knowledge_and_board_attention_do_not_grant_owner_reads_to_guests(self):
        for role in ("viewer","participant",None):
            self.service.identity.validate.return_value=(
                cloud_identity.Principal("reader@example.invalid",role,self.owner.expires_at,self.owner.fresh_until)
                if role else None)
            for query in ("knowledge","knowledge&item=method:17","peers&resource=attention"):
                with self.subTest(role=role,query=query):
                    result=self.client.get(API+query)
                    self.assertIn(result.status_code,(401,403),result.text[:160])
