"""Permission discovery and private pauses on the scripted hosted worker. No external calls."""
import json
import os
from unittest import TestCase,skipIf
from unittest.mock import patch

from studio import cloud_learning, cloud_requests, cloud_services, cloud_tools
from studio import org_access, org_grants, org_lineage, org_requests, org_store as store
from tests import test_cloud_infer as scripted, test_cloud_learning as desk, test_cloud_provider as http
from tests import test_cloud_session_api as sdk, test_operations, test_org_initiative
from tests import test_org_requests as regular, test_org_runtime as ordinary


PAUSE=dict(id=1,revision=1,cause="a failed verification")


def search(query):
    return http.response(output=[dict(type="function_call",name="search_studio",status="completed",
        id="fn_1",call_id="lookup",arguments=json.dumps(dict(query=query)))])


class MemberAccess(TestCase):
    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def setUp(self):
        self.worker=self.fixture(scripted.PrivateInference)
        self.path=self.worker.path
        self.now=self.worker.f.now

    def db(self):
        return store.database(self.path,write=True)

    def permission(self,actor="rpc",request="example",**changes):
        os.environ.update(CLOUD_SERVICE_CONNECTIONS=json.dumps([regular.profile("service_read")]),
                          STUDIO_CONNECTION_SAMPLE_KEY="synthetic-offline-service")
        with self.db() as db:
            board=cloud_learning.view(db,self.now)
            target=next(t["target"] for t in board["targets"] if t["action"]=="service_read")
            payload=dict(action="grant",request_id=request,scope=board["scope"],operation="service_read",
                   target=target,actor=actor,team=False,day_limit=2,limit_micros=100,max_micros=80,
                   managed=True,evidence="Private owner evidence",remedy="Private owner remedy",
                   expires_at=self.now+3600,confirm=True)
            return dict(payload,**changes)

    def grant(self,*args,**kwargs):
        p=self.permission(*args,**kwargs)
        with self.db() as db:
            return cloud_learning.decide(db,self.now,p)["result"]

    def grants(self):
        with store.database(self.path) as db:
            return org_grants.view(db,self.now)

    def test_group_lookup_never_offers_private_permission_changes(self):
        from tests.test_cloud_context import Packet,content
        member=self.fixture(Packet)
        self.path,self.now=member.f.path,member.f.now
        self.grant("engineering",team=True)
        member.lookup="@access"
        request=member.turn("coordinator",question="@Aster Venn, which members can help?",group=True)
        self.assertTrue(content(request)["group_request"])
        self.assertNotIn("pause_grant",str(member.packets))
        self.assertNotIn("Private owner",str(member.packets))
        self.assertEqual(self.grants()[0]["status"],"active")

    def lookup(self,actor="rpc",context=None,query="@access",inputs=None):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            return cloud_tools.search(db,store.member(db,actor),query,None,
                         inputs or org_lineage.Inputs(),[],self.now,context=context)

    def run_pause(self,choice=PAUSE,*,query="@access",urgent=False):
        self.worker.replies=([search(query)] if query else [])+[http.response(
            dict(scripted.END,pause_grant=choice,report="Unverified success",memory="Unverified success",
                 team_lesson="Unverified success"))]
        return self.worker.send(urgent=urgent)

    def revoke_at(self,phase,key=1):
        def revoke(step):
            if step==2:
                with self.db() as db:
                    cloud_learning.decide(db,self.now,dict(action="revoke",id=key,revision=1,request_id="withdraw"))
        setattr(self.worker,phase,revoke)

    def withdrawn_handoff(self,phase):
        self.grant("engineering",team=True)
        report="Engineering can read the sample service."
        handoff="Use the granted operation to verify the sample."
        self.worker.replies=[search("@access"),http.response(dict(scripted.END,pause_grant=None,
            report=report,memory=report,messages=[ordinary.mail("engineering",handoff)]))]
        self.revoke_at(phase)
        rows=self.worker.send()
        sent=phase=="after"
        self.assertEqual(len(self.worker.wire()),1+sent)
        self.assertEqual([(r["status"],r["charged"]) for r in rows],[("completed",1),("interrupted",int(sent))])
        for field,value in http.USAGE.items():
            self.assertEqual(rows[-1][field],value if sent else None)
        store.init(self.path,self.now)
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body IN (?,?)",(report,handoff)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body=?",(report,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def test_revoke_before_access_continuation_stops_the_send(self):
        self.withdrawn_handoff("before")

    def test_revoke_during_access_continuation_keeps_usage_only(self):
        self.withdrawn_handoff("after")

    def test_private_staff_reply_survives_unrelated_revocation(self):
        self.grant("engineering",team=True)
        self.grant("marketing","second")
        self.revoke_at("after",2)
        answer=dict(scripted.END,service_request=None,report="My read permission is available.")
        for key in ("team_lesson","management"):
            answer.pop(key)
        self.worker.replies=[search("@access"),http.response(answer)]
        self.assertEqual(self.worker.send(member="rpc")[-1]["status"],"completed")
        grants=json.loads(self.worker.wire()[1]["input"][-1]["output"])["access"]["grants"]
        self.assertEqual([g["id"] for g in grants],[1])
        self.assertNotIn("member",grants[0])

    def test_private_access_tracks_visible_changes_and_expiry_only(self):
        self.permission()  # Register the target before the first grant.
        empty=org_lineage.Inputs()
        self.assertEqual(self.lookup("rpc",{},inputs=empty)["access"]["grants"],[])
        self.grant("engineering",team=True)
        team=org_lineage.Inputs()
        self.lookup("engineering",{},inputs=team)
        with self.db() as db:
            self.assertFalse(empty.current(db,self.now))
            self.assertTrue(team.current(db,self.now+3599))
            self.assertFalse(team.current(db,self.now+3600))
            target=org_grants.view(db,self.now)[0]["target"]
            self.assertTrue(org_grants.claim(db,self.now,"rpc","service_read",target,"one",
                                             evidence="receipt",max_micros=80))
            self.assertFalse(team.current(db,self.now))

    def test_discover_scope_limits_and_unavailable_integration_without_secrets(self):
        self.grant()
        mine=self.lookup()["access"]
        self.assertEqual(mine["ready"],["service_read"])
        self.assertTrue(mine["grants"][0]["managed"])
        self.assertIn("service_write",mine["no_integration"])
        for hidden in ("api.example.invalid","STUDIO_CONNECTION","synthetic-offline","Private owner","/items"):
            self.assertNotIn(hidden,str(mine))
        other=self.lookup("marketing")["access"]
        self.assertEqual(other["approval_required"],["service_read"])
        self.assertEqual(other["grants"],[])
        with self.db() as db:
            target=org_grants.view(db,self.now)[0]["target"]
            self.assertTrue(org_grants.claim(db,self.now,"rpc","service_read",target,"one",
                                        evidence="receipt",max_micros=80))
        self.assertEqual(self.lookup()["access"]["limited"],["service_read"])
        del os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]
        self.assertIn("service_read",self.lookup()["access"]["no_integration"])
        self.assertFalse(self.lookup()["access"]["ready"])
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]="synthetic-new-value"
        renewed=self.lookup()["access"]
        self.assertEqual(renewed["approval_required"],["service_read"])
        self.assertFalse(renewed["ready"])

    def test_private_coordinator_only_no_shared_or_simulated_authority(self):
        self.grant()
        for context in ({"group_request":{"posts":[1]}},{"huddle":{}},{"simulation":True},
                        {"decision_request":{"id":1}},{"voice_request":{"source":"Meet"}}):
            self.assertEqual(self.lookup("coordinator",context),{"matches":[]})
            with self.db() as db:
                self.assertFalse(org_access.offer(db,store.member(db,"coordinator"),context,{},self.now))
        # A separate managed job or voice lookup gets only the member's own scope.
        self.assertFalse(self.lookup("coordinator")["access"]["grants"])
        with self.db() as db:
            self.assertFalse(org_access.offer(db,store.member(db,"rpc"),{}, {},self.now))
        self.assertIn("error",self.lookup(query="@access:other")["access"])
        self.assertNotIn("access",self.lookup(query="some ordinary topic"))

    def test_autonomous_allocation_uses_existing_handoff_and_preserves_exact_scope(self):
        self.grant("engineering",team=True)
        body="Check the approved sample and return a receipt."
        self.worker.replies=[search("@access"),http.response(dict(scripted.END,pause_grant=None,
                             messages=[ordinary.mail("engineering",body)]))]
        self.worker.send(urgent=False)
        item=json.loads(self.worker.wire()[1]["input"][-1]["output"])["access"]["grants"][0]
        self.assertEqual((item["member"],item["team"],item["state"]),("engineering",True,"ready"))
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT member_id,peer_id,body FROM org_events WHERE kind='handoff'").fetchone()),
                             ("coordinator","engineering",body))
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())
            lead=store.member(db,"engineering-team")
            hired=store.hire(db,self.now,lead,"staff",role="Release coordinator")
            store.retire(db,self.now,lead,"New role",True,owner=True)
        self.assertFalse(self.lookup("rpc")["access"]["ready"])
        self.assertEqual(self.lookup(hired)["access"]["approval_required"],["service_read"])
        self.assertEqual(self.lookup("auxpow")["access"]["ready"],["service_read"])
        self.assertEqual(self.grants()[0]["status"],"active")

    def test_one_page_can_only_authorize_its_own_visible_ids(self):
        with self.db() as db:
            members=[r[0] for r in db.execute("""SELECT id FROM org_members
                WHERE active AND rank='staff' AND id NOT IN (SELECT member_id FROM org_reading) LIMIT 11""")]
        for i,actor in enumerate(members):
            self.grant(actor,"choice"+str(i))
        inputs=org_lineage.Inputs()
        page=self.lookup("coordinator",{},inputs=inputs)["access"]
        self.assertEqual(len(page["grants"]),10)
        self.assertNotIn(1,inputs.access_grants)
        last=self.lookup("coordinator",{},query=page["next"],inputs=inputs)["access"]
        self.assertEqual([item["id"] for item in last["grants"]],[1])
        self.assertEqual(inputs.access_grants,{1:1})
        self.run_pause()
        self.assertTrue(all(g["status"]=="active" for g in self.grants()))

    @skipIf(not sdk.openai,"Requires the hosted session SDK and a synthetic HTTP transport")
    def test_managed_member_receives_the_same_read_only_answer_after_ack_loss(self):
        session=self.fixture(sdk.Managed)
        self.path=session.t.f.path
        self.grant()
        session.begin()
        call=dict(sdk.call(ident="access"),name="search_studio",arguments={"query":"@access"})
        session.loss="result"
        session.ask(call)
        session.loss=""
        session.ask(call,after=20)
        self.assertEqual(len(session.events),2)
        self.assertEqual(session.events[0],session.events[1])
        access=session.result()["access"]["access"]
        self.assertEqual(access["ready"],["service_read"])
        self.assertNotIn("member",access["grants"][0])
        self.assertNotIn("pause_grant",str(session.plan))

    def test_stop_between_lookup_and_decision_prevents_pause(self):
        self.grant()
        self.worker.after=lambda step:self.worker.stop() if step==2 else None
        rows=self.run_pause()
        self.assertEqual(rows[-1]["status"],"interrupted")
        self.assertEqual(self.grants()[0]["status"],"active")

    @skipIf(getattr(desk.OwnerRoute,"__unittest_skip__",False),"Needs the local hosted HTTP dependencies")
    def test_cold_http_owner_then_no_message_worker_and_reopened_owner_receipt(self):
        owner=self.fixture(desk.OwnerRoute)
        owner.path,owner.swarm,owner.now=self.path,self.worker.swarm,self.now
        owner.restart()
        saved=owner.http(self.permission())
        self.assertEqual(saved["result"],{"id":1,"revision":1})
        self.grant("marketing","second")
        turns=self.run_pause()
        self.assertEqual([r["status"] for r in turns],["completed","completed"])
        first,second=self.worker.wire()
        self.assertNotIn("Private owner",str(first))
        fmt=first["text"]["format"]
        self.assertIn("pause_grant",fmt["schema"]["required"])
        choice=fmt["schema"]["properties"]["pause_grant"]["anyOf"][1]
        self.assertFalse(choice["additionalProperties"])
        self.assertEqual(set(choice["required"]),{"id","revision","cause"})
        grant=json.loads(second["input"][-1]["output"])["access"]["grants"][-1]
        self.assertEqual((grant["id"],grant["member"]),(1,"rpc"))
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='Unverified success'").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_pauses").fetchone()[0],1)
        store.init(self.path,self.now)
        owner.restart()
        owner.http(session="viewer",status=403)
        second,first=owner.http()["grants"]
        self.assertEqual((second["status"],first["status"],first["revision"]),("active","paused",2))
        self.assertEqual(first["pause"],dict(actor="coordinator",at=self.now,cause=PAUSE["cause"]))
        owner.http(dict(action="resume",request_id="resume",id=1,revision=2),status=400)
        owner.http(dict(action="revoke",request_id="remove",id=1,revision=2))
        owner.http(self.permission(request="new"))
        new,other,old=owner.http()["grants"]
        self.assertEqual((new["status"],other["status"],old["status"]),("active","active","revoked"))
        self.assertNotIn("pause",new)
        self.assertEqual(old["pause"],first["pause"])

    def test_no_implicit_pause_by_guessing_a_valid_id(self):
        self.grant()
        self.run_pause(query=None)
        self.assertEqual(self.grants()[0]["status"],"active")
        with self.db() as db:
            report=db.execute("SELECT body FROM org_events WHERE member_id='coordinator' ORDER BY id DESC").fetchone()
            self.assertIn("No permission was paused",report[0])

    def test_owner_replacement_during_the_paid_answer_cannot_be_paused(self):
        self.grant()
        def change(n):
            if n==2:
                with self.db() as db:
                    cloud_learning.decide(db,self.now,dict(action="revoke",id=1,revision=1,request_id="remove"))
                self.grant(request="new")
        self.worker.after=change
        self.run_pause(urgent=True)
        self.assertEqual([r["status"] for r in self.grants()],["active","revoked"])
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Unverified success'").fetchone())

    def test_departed_grantee_does_not_get_an_invented_pause_receipt(self):
        self.grant()
        def change(n):
            if n==2:
                with self.db() as db:
                    store.retire(db,self.now,store.member(db,"rpc"),"Changed role",True,owner=True)
        self.worker.after=change
        self.run_pause()
        grant=self.grants()[0]
        self.assertEqual((grant["revision"],grant["status"]),(1,"paused"))
        self.assertNotIn("pause",grant)

    def test_pause_stops_pending_dispatch_and_retains_reservation_until_settlement(self):
        self.grant()
        with self.db() as db:
            who=store.member(db,"rpc")
            ctx={}
            org_requests.offer(db,who,ctx,{"properties":{},"required":[]},self.now)
            send=dict(action="send",target=ctx["services"][0]["target"],operation="check",
                      arguments='{"id":"public"}',question=0,recipe="")
            self.assertIn("queued",org_requests.apply(db,who,ctx,dict(service_request=send),self.now))
        self.run_pause()
        self.assertEqual(self.grants()[0]["held_micros"],80)
        with patch.object(cloud_services,"execute") as execute:
            self.assertTrue(cloud_requests.tick(self.worker,clock=lambda:self.now))
            execute.assert_not_called()
        self.assertEqual(self.grants()[0]["held_micros"],0)

    def test_dispatching_rpc_pause_is_held_to_allow_verified_rollback(self):
        rpc=self.fixture(test_operations.Rollouts)
        rpc.path=self.path
        rpc.service.swarm=self.worker.swarm
        with self.db() as db:
            db.execute("UPDATE org_control SET budget=3")
            db.execute("UPDATE org_api_start SET model=?,budget=3",(self.worker.swarm.org_api_model,))
        rpc.queue()
        rpc.runner.edits["served"]=dict(target=dict(peers=0))
        def pause(step,reply):
            if step=="drain":
                self.run_pause()
        rpc.runner.fault=pause
        self.assertTrue(rpc.tick())
        self.assertEqual(rpc.runner.log[-4:],["rollback","reverted","recover","recovered"])
        self.assertEqual(rpc.state()[0]["state"],"rolled_back")
        self.assertEqual(self.grants()[0]["status"],"active")
        with self.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE body LIKE '%Check recovery%'").fetchone())

    def test_private_patch_approval_cannot_imply_publication_and_pause_expires_its_queue(self):
        trial=self.fixture(test_org_initiative.Initiatives)
        trial.queue()
        f=trial.f
        f.ask("coordinator","Review this permission.")
        self.worker.path=f.path
        self.worker.f.now=f.now
        self.worker.replies=[search("@access"),http.response(dict(scripted.END,pause_grant=PAUSE))]
        with (patch.object(f.swarm,"org_api_request",self.worker.f.provider),
              patch("studio.org_builder.process",return_value=False)):
            self.assertTrue(f.tick(after=1))
        access=json.loads(self.worker.wire()[1]["input"][-1]["output"])["access"]
        self.assertIn("draft_pr",access["no_integration"])
        self.assertEqual(access["grants"][0]["action"],"private_patch")
        self.assertEqual(access["grants"][0]["state"],"proposal pending")
        self.assertEqual(trial.job()["status"],"stale")
