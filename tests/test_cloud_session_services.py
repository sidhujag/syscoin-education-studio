"""Actual managed SDK serialization, simulated service adapter and disposable workspace."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_learning, cloud_requests, cloud_session_services as services
from studio import org_grants, org_requests, org_store as store
from tests import test_cloud_session_api as sdk, test_org_requests as regular


def action(ident="request1",mode="request",connection="sample",operation="check",arguments='{"id":"public"}'):
    return dict(type="function_call",call_id=ident,turn_id="root",name=services.NAME,
                arguments=dict(action=mode,connection=connection,operation=operation,arguments=arguments))


@skipUnless(sdk.openai,"Requires installed session SDK and synthetic HTTP transport")
class SessionServices(TestCase):
    def setUp(self):
        self.h=sdk.Managed()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.t=self.h.t
        self.f=self.t.f
        self.t.configure(20,team_caps={"engineering":20})
        self.key="synthetic-offline-service"
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]=self.key
        self.sent=[]
        self.after=lambda:None
        self.response={"state":"dry","unlisted":"private","cost":23}
        self.enterContext(patch("studio.cloud_services._exchange",self.transport))

    def transport(self,row,key,method,path,body,current):
        if key!=self.key or self.h.depth or not current():
            raise AssertionError("Not authorized at dispatch")
        self.sent.append((method,path))
        self.after()
        return 200,json.dumps(self.response).encode()

    def grant(self,operation="service_read",managed=True,**extra):
        fixture=regular.profile(operation)
        if operation=="service_compute":
            path=fixture["spec"]["paths"]["/items/{id}"]
            path["post"]=path.pop("get")
        os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([fixture])
        with self.t.db() as db:
            now=self.f.now
            board=cloud_learning.view(db,now)
            self.target=next(t["target"] for t in board["targets"] if t["action"]==operation)
            data=dict(action="grant",request_id="permission"+str(len(board["grants"])),scope=board["scope"],
                      operation=operation,target=self.target,actor="rpc",team=False,day_limit=2,
                      limit_micros=100,max_micros=80,evidence="Check a receipt",remedy="Reconcile before retrying",
                      expires_at=now+3600,confirm=True)
            if managed is not None:
                data["managed"]=managed
            data.update(extra)
            result=cloud_learning.decide(db,now,data)
            self.assertEqual(result,cloud_learning.decide(db,now,data))
            self.permission=result["result"]
            self.assertEqual(org_grants.view(db,now)[0].get("managed"),managed)

    def revoke(self):
        with self.t.db() as db:
            org_grants.manage(db,self.f.now,dict(self.permission,action="revoke"),[])

    def begin(self,*,helpers=1,visible=True,normal=None):
        self.f.ask("rpc","Check the public example with the approved connection if useful.")
        self.assertTrue(self.f.tick(task=dict(sdk.limits.TASK,helpers=helpers),service_request=normal))
        self.assertTrue(self.t.tick())
        self.assertEqual(self.h.plan["spend_control"],{"limit":20})
        tools=[t for t in self.h.plan["agent"]["tools"] if t.get("name")==services.NAME]
        self.assertEqual(tools,[services.schema()] if visible else [])
        self.assertNotIn(self.key,str(self.h.plan))
        self.h.wire.clear()

    def dispatch(self):
        return cloud_requests.tick(self.t.service,clock=lambda:self.f.now)

    def claims(self):
        return [tuple(r) for r in self.f.rows("SELECT outcome,max_micros,spent_micros FROM org_grant_claims")]

    def test_real_sdk_discovers_only_bounded_signatures_and_can_reuse_a_recipe(self):
        self.grant()
        with self.t.db() as db:
            person=store.member(db,"rpc")
            ctx={}
            org_requests.offer(db,person,ctx,{"properties":{},"required":[]},self.f.now)
            shared=dict(action="share",target=self.target,operation="check",arguments="{}",
                        question=0,recipe="Use the saffron station for a dry run.")
            self.assertIn("Shared recipe",org_requests.apply(db,person,ctx,dict(service_request=shared),self.f.now))
        self.begin()
        self.h.ask(dict(action("recipe"),name="search_studio",arguments={"query":"saffron station"}))
        self.assertIn("saffron station",str(self.h.result()))
        self.h.ask(action("list","discover","","","{}"))
        self.assertEqual(self.h.result()["list"]["operations"],[
            dict(connection="sample",operation="check",kind="service_read",max_micros=80)])
        self.h.ask(action("details","discover",arguments="{}"))
        spec=self.h.result()["details"]
        self.assertEqual(spec["fields"],["state"])
        self.assertTrue(spec["arguments"]["id"]["required"])
        self.h.ask(action("local","preview"))
        self.assertEqual(self.h.result()["local"]["state"],"preview")
        for hidden in ("api.example.invalid","/items/",self.key,"sess_one","STUDIO_CONNECTION","Reconcile before retrying"):
            self.assertNotIn(hidden,str(self.h.events))
        self.assertFalse(self.dispatch())
        self.assertFalse(self.claims())
        self.assertFalse(self.sent)

    def test_managed_compute_waits_for_receipt_and_joins_after_worker_loss(self):
        self.grant("service_compute")
        self.begin()
        self.h.ask(action())
        self.assertFalse(self.h.events)
        self.assertEqual(self.claims(),[("pending",80,None)])
        self.assertFalse(self.sent)
        store.init(self.f.path,self.f.now)
        self.h.ask(action())
        self.assertEqual(self.h.wire.count(("GET",sdk.TURN)),1)
        self.assertFalse(self.h.events)
        self.assertTrue(self.dispatch())
        self.assertFalse(self.dispatch())
        self.assertEqual(self.claims(),[("succeeded",80,23)])
        self.h.loss="result"
        self.h.ask(action())
        result=self.h.result()["request1"]
        self.assertEqual(result["response"],{"state":"dry"})
        self.assertEqual(result["spent_micros"],23)
        self.assertEqual(len(result["receipt"]),64)
        self.h.loss=""
        self.h.ask(action(),after=60)
        self.assertEqual(self.h.events[0],self.h.events[1])
        self.h.ask(action("same"),after=10)
        self.assertEqual(self.h.result()["same"],result)
        self.h.ask(action("different",arguments='{"id":"another"}'),after=10)
        self.assertIn("error",self.h.result()["different"])
        self.assertEqual(self.sent,[("POST","/items/public")])
        self.assertEqual(self.t.overview()["reserved"],20)
        self.assertEqual(self.claims(),[("succeeded",80,23)])

    def test_legacy_grant_stays_local_and_write_never_acquires_managed_scope(self):
        for flag in (True,1,"yes"):
            with self.assertRaises(ValueError):
                self.grant("service_write",managed=flag)
        self.grant(managed=None)
        self.begin(visible=False)
        self.h.ask(action())
        self.assertFalse(self.claims())
        self.assertNotIn(("GET",sdk.TURN),self.h.wire)
        self.assertIn("input.cancel",str(self.h.events))

    def test_ordinary_and_managed_turn_cannot_commission_the_same_request(self):
        self.grant()
        self.begin(visible=False,normal=dict(action="send",target=self.target,operation="check",
                    arguments='{"id":"public"}',question=0,recipe=""))
        self.assertTrue(self.dispatch())
        self.assertEqual(self.claims(),[("succeeded",80,23)])
        self.assertEqual(len(self.sent),1)

    def test_helper_turn_cannot_authorize_its_own_service_request(self):
        self.grant()
        self.begin()
        self.h.root["subagent_id"]="child"
        self.h.ask(action())
        self.assertIn(("GET",sdk.TURN),self.h.wire)
        self.assertIn("input.cancel",str(self.h.events))
        self.assertFalse(self.claims())
        self.assertFalse(self.dispatch())

    def test_malformed_arguments_do_not_queue_or_echo_hidden_context(self):
        self.grant()
        self.begin(helpers=0)
        for i,change in enumerate([dict(operation="GET /items/{id}"),dict(connection="another"),
                dict(arguments='{"id":"https://example.invalid"}'),dict(arguments='{"id":"sess_one"}'),
                dict(arguments='{"id":"x","id":"y"}'),dict(arguments=json.dumps({"id":self.key}))]):
            key="invalid"+str(i)
            self.h.ask(action(key,**change))
            self.assertIn("error",self.h.result()[key])
        self.assertNotIn(self.key,str(self.h.events))
        self.assertNotIn("sess_one",str(self.h.events))
        self.assertFalse(self.claims())
        self.h.ask(action())
        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.sent),1)

    def test_revocation_before_commit_or_regrant_never_inherits_authority(self):
        self.grant()
        self.begin()
        def change(path):
            if path==sdk.TURN:
                self.revoke()
                self.grant()
        self.h.hook=change
        self.h.ask(action())
        self.assertIn("input.cancel",str(self.h.events))
        self.assertFalse(self.claims())

    def test_recovery_binds_the_provider_session_before_queuing_once(self):
        self.grant()
        self.h.loss="create"
        self.begin()
        self.h.loss=""
        self.h.ask(action(),after=20)
        self.assertEqual(self.h.wire,[("GET","/v1/agents/sessions")])
        self.assertFalse(self.claims())
        self.h.ask(action())
        self.assertTrue(self.dispatch())
        self.h.ask(action())
        self.assertEqual(self.h.result()["request1"]["response"],{"state":"dry"})
        self.assertEqual(self.sent,[("GET","/items/public")])

    def test_changed_call_cannot_repeat_a_settled_request_or_obtain_its_result(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.assertTrue(self.dispatch())
        self.h.ask(action(arguments='{"id":"different"}'))
        self.assertIn("input.cancel",str(self.h.events))
        self.assertNotIn("dry",str(self.h.events))
        self.assertEqual(self.claims(),[("succeeded",80,23)])
        self.assertFalse(self.dispatch())

    def test_second_worker_joins_an_inflight_attempt_without_a_second_send(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        def overlapping_poll():
            self.h.ask(action("joined"))
            self.assertFalse(self.dispatch())
            self.assertFalse(self.h.events)
        self.after=overlapping_poll
        self.assertTrue(self.dispatch())
        self.h.ask(action("joined"))
        self.assertEqual(self.h.result()["joined"]["response"],{"state":"dry"})
        self.assertEqual(self.claims(),[("succeeded",80,23)])
        self.assertEqual(len(self.sent),1)

    def test_revocation_between_settlement_and_delivery_suppresses_replay(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.assertTrue(self.dispatch())
        self.revoke()
        store.init(self.f.path,self.f.now)
        self.h.ask(action())
        self.assertNotIn("dry",str(self.h.events))
        self.assertIn("input.cancel",str(self.h.events))
        self.assertEqual(self.claims(),[("succeeded",80,23)])

    def test_rotation_between_queue_and_dispatch_releases_the_unsent_reservation(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]="different-offline-value"
        self.assertTrue(self.dispatch())
        self.assertEqual(self.claims(),[("failed",80,0)])
        self.assertFalse(self.sent)

    def test_projection_cannot_republish_session_ids_in_member_receipts(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.response["state"]="sess_one"
        self.assertTrue(self.dispatch())
        self.assertEqual(tuple(self.f.one("SELECT state,response FROM org_service_requests")),("withheld",None))
        self.h.ask(action())
        self.assertEqual(self.h.result()["request1"]["state"],"withheld")
        self.assertNotIn("sess_one",str(self.h.events))
        self.assertEqual(self.claims(),[("succeeded",80,23)])

    def test_detached_stores_invalidate_pending_service_work(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.f.update("DELETE FROM org_member_stores WHERE actor='rpc'")
        self.assertTrue(self.dispatch())
        self.assertFalse(self.sent)
        self.assertEqual(self.claims(),[("failed",80,0)])

    def test_shared_assignments_cannot_inherit_a_private_offer(self):
        self.grant()
        ctx=self.t.offer("rpc")
        with self.t.db() as db:
            org_requests.offer(db,store.member(db,"rpc"),ctx,{"properties":{},"required":[]},self.f.now)
        self.assertTrue(ctx["services"][0]["managed"])
        ctx["group_request"]={"id":3}
        self.t.stage(ctx=ctx)
        self.assertTrue(self.t.tick())
        self.assertNotIn(services.NAME,str(self.h.plan["agent"]["tools"]))

    def test_exhausted_hosted_session_cannot_claim_service_funds(self):
        self.grant()
        self.begin()
        self.h.record["spend_control"]["consumed"]=20
        self.h.ask(action())
        self.assertIn("input.cancel",str(self.h.events))
        self.assertNotIn(("GET",sdk.TURN),self.h.wire)
        self.assertFalse(self.claims())

    def test_mixed_batch_queues_nothing(self):
        self.grant()
        self.begin()
        self.h.ask(action(),sdk.call())
        self.assertIn("input.cancel",str(self.h.events))
        self.assertNotIn(("GET",sdk.TURN),self.h.wire)
        self.assertFalse(self.claims())

    def test_stop_before_queued_service_dispatch_refunds_only_the_service(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.f.stop()
        self.assertTrue(self.dispatch())
        self.assertFalse(self.sent)
        self.assertEqual(self.claims(),[("failed",80,0)])
        self.assertEqual(self.t.overview()["reserved"],20)

    def test_revoke_during_dispatch_preserves_spend_and_withholds_data(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        self.after=self.revoke
        self.assertTrue(self.dispatch())
        self.assertEqual(self.claims(),[("succeeded",80,23)])
        self.assertEqual(tuple(self.f.one("SELECT state,response FROM org_service_requests")),("withheld",None))
        self.h.ask(action())
        self.assertNotIn("dry",str(self.h.events))
        self.assertIn("input.cancel",str(self.h.events))

    def test_lost_service_receipt_keeps_hold_never_resends(self):
        self.grant()
        self.begin()
        self.h.ask(action())
        def lost():
            raise regular.PowerLoss()
        self.after=lost
        with self.assertRaises(regular.PowerLoss):
            self.dispatch()
        self.f.now+=121
        self.assertTrue(self.dispatch())
        self.h.ask(action())
        self.assertEqual(self.h.result()["request1"]["state"],"unknown")
        self.h.ask(action("retry"),after=10)
        self.assertEqual(self.h.result()["retry"]["state"],"unknown")
        self.assertFalse(self.dispatch())
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.claims(),[("unknown",80,None)])

    def test_real_grant_limit_binds_before_dispatch(self):
        self.grant()
        self.begin()
        with self.t.db() as db:
            org_grants.claim(db,self.f.now,"rpc","service_read",self.target,"reserved",
                             evidence="other operation",max_micros=80)
        self.h.ask(action())
        self.assertIn("error",self.h.result()["request1"])
        self.assertFalse(self.dispatch())
        self.assertEqual(self.claims(),[("pending",80,None)])
