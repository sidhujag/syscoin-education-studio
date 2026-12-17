"""Synthetic service worker, private lookups and owner evidence. No remote calls."""
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, cloud_services, cloud_tools, org_grants, org_lineage
from studio import org_store as store
from tests import test_org_requests as fixture

ACTOR=fixture.ACTOR
FINGERPRINT=sha256(b"synthetic-service-record-19").hexdigest()


class Receipts(TestCase):
    def setUp(self):
        self.f=fixture.Requests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def lookup(self,query="@receipts:1",actor=ACTOR,inputs=None,context=True,**options):
        if context is True:
            context={"you":{"id":actor}}
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            who=store.member(db,actor,active=False)
            return cloud_tools.search(db,who,query,None,inputs or org_lineage.Inputs(),[],
                                      self.f.now,context=context,**options)

    def current(self,inputs):
        with store.database(self.f.path) as db:
            return inputs.current(db,self.f.now)

    def read(self):
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            return cloud_learning.view(db,self.f.now)["service_reviews"]

    def record(self,data):
        with store.database(self.f.path,write=True) as db:
            return cloud_learning.decide(db,self.f.now,data)

    def lost(self,*,args='{"id":"private-input"}'):
        def crash():
            raise fixture.PowerLoss
        self.assertIn("queued",self.f.submit(arguments=args))
        self.f.callback=crash
        with self.assertRaises(fixture.PowerLoss):
            self.f.tick()
        self.f.now+=121
        store.init(self.f.path,self.f.now)
        self.assertTrue(self.f.tick())
        self.assertFalse(self.f.tick())
        self.f.callback=lambda:None

    def review(self,index=0,**fields):
        row=self.read()[index]
        return dict(dict(action="service_review",id=row["id"],binding=row["binding"],
            evidence=FINGERPRINT,observation="recorded",confirm=True,request_id="owner-review"),**fields)

    def accounting(self):
        with store.database(self.f.path) as db:
            return tuple(org_grants._usage(db,self.f.now,self.f.grant["id"]))

    def test_lost_write_review_cannot_settle_refund_retry_or_create_work(self):
        f=self.f
        f.permit(action="service_write",limit_micros=500)
        self.lost()
        self.assertEqual(self.accounting(),(0,80,1))
        self.assertEqual(f.rows("SELECT plan,state,receipt,response FROM org_service_requests"),
                         [("","unknown","",None)])
        f.update("UPDATE org_events SET unread=0 WHERE kind='service'")
        self.assertNotIn("service_receipts",f.offer())
        inputs=org_lineage.Inputs()
        self.assertEqual(self.lookup(inputs=inputs)["service_receipts"][0]["state"],"unknown")
        row,=self.read()
        self.assertEqual((row["actor"],row["grant_id"],row["connection"],row["operation"]),
                         (ACTOR,f.grant["id"],"sample","check"))
        for value in ("private-input","synthetic-offline-example","api.example.invalid"):
            self.assertNotIn(value,str(row))
        request=self.review()
        receipt=self.record(request)
        self.assertFalse(self.current(inputs))
        self.assertEqual(self.accounting(),(0,80,1))
        store.init(f.path,f.now+5)
        self.assertEqual(self.record(request),receipt)
        self.assertEqual(receipt["result"]["status"],"reviewed")
        self.assertNotIn("binding",self.read()[0])
        self.assertEqual(self.read()[0]["evidence"],FINGERPRINT)
        scoped=self.lookup()["service_receipts"][0]
        self.assertEqual((scoped["state"],scoped["owner_observation"]),("unknown","recorded"))
        self.assertNotIn(FINGERPRINT,str(scoped))
        with self.assertRaises(store.Conflict):self.record(dict(request,observation="declined"))
        with self.assertRaises(store.Conflict):self.record(dict(request,request_id="new"))
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertIn("held",f.submit())
        self.assertEqual(self.accounting(),(0,80,1))
        f.revoke()
        f.permit(action="service_write",limit_micros=500,expires_at=f.now+3600)
        self.assertIn("held",f.submit())
        self.assertEqual(self.accounting(),(0,0,0))
        self.assertFalse(f.tick())
        self.assertEqual(f.calls,1)
        self.assertEqual(f.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("unknown",None)])
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        self.assertFalse(f.rows("SELECT message FROM org_chat_answers"))

    def test_partial_cost_late_signed_worker_receipt_remains_authoritative(self):
        f=self.f
        f.permit(action="service_compute")
        self.assertIn("queued",f.submit())
        def expire():
            f.now+=121
            self.assertTrue(f.tick())
            self.assertEqual(self.read()[0]["state"],"unknown")
            self.record(self.review(observation="declined"))
            self.assertEqual(self.accounting(),(0,80,1))
        f.callback=expire
        self.assertTrue(f.tick())
        self.assertEqual(self.accounting(),(25,0,1))
        self.assertEqual(f.calls,1)
        row,=self.read()
        self.assertEqual((row["state"],row["spent_micros"],row["observation"]),("withheld",25,"declined"))
        self.assertNotIn("binding",row)
        self.assertNotIn("response",self.lookup()["service_receipts"][0])
        self.assertFalse(f.rows("SELECT id FROM org_work"))

    def test_owner_cannot_inject_results_or_reuse_another_file(self):
        f=self.f
        self.assertEqual(self.read(),[])
        f.permit(limit_micros=500)
        self.lost()
        original=self.review()
        for fields in ({"id":2},{"id":True},{"confirm":1},{"binding":"old"},{"observation":"succeeded"},
                       {"evidence":"raw provider details"},{"evidence":"0"*64},{"evidence":sha256(b"").hexdigest()},
                       {"evidence":original["binding"]},{"spent_micros":0},{"response":{"ok":True}}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.record(dict(original,**fields))
        self.assertEqual(f.rows("SELECT count(*) FROM org_receipts"),[(0,)])
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.lost(args='{"id":"second"}')
        self.record(original)
        self.assertEqual(self.read()[0]["id"],2)
        with self.assertRaises(store.Conflict):
            self.record(self.review(request_id="second"))
        self.assertEqual(self.accounting(),(0,160,2))
        self.assertEqual(f.calls,2)

    def test_partial_known_charge_and_unknown_delivery_stay_held(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        with patch.object(cloud_services,"_exchange",return_value=(202,b'{"cost":23,"state":"pending"}')):
            self.assertTrue(f.tick())
        self.assertEqual(self.accounting(),(23,57,1))
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(23,57,1))
        self.assertFalse(f.tick())

    def test_recent_vs_one_projection_and_scope_changes(self):
        f=self.f
        f.permit(day_limit=8,limit_micros=800)
        for n in range(4):
            self.assertIn("queued",f.submit(arguments=json.dumps({"id":str(n)})))
            self.assertTrue(f.tick())
            f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        f.update("UPDATE org_events SET unread=0 WHERE kind='service'")
        store.init(f.path,f.now)
        recent=self.lookup("@receipts")["service_receipts"]
        self.assertEqual([row["id"] for row in recent],[4,3,2])
        self.assertNotIn("private-result",str(recent))
        self.assertEqual(self.read(),[])
        inputs=org_lineage.Inputs()
        detail,=self.lookup(inputs=inputs)["service_receipts"]
        self.assertEqual(detail["response"],{"state":"private-result"})
        self.assertNotIn("ignored",str(detail))
        self.assertTrue(self.current(inputs))
        self.assertIn("queued",f.submit(arguments='{"id":"more"}'))
        self.assertTrue(f.tick())
        self.assertTrue(self.current(inputs))
        f.revoke()
        self.assertFalse(self.current(inputs))
        self.assertNotIn("response",self.lookup()["service_receipts"][0])
        f.permit()
        self.assertNotIn("private-result",str(self.lookup()))
        f.update("UPDATE org_members SET role='Changed' WHERE id=?",ACTOR)
        self.assertFalse(self.lookup()["service_receipts"])

    def test_no_group_voice_inference_managed_reader_or_cross_member_view(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.assertTrue(f.tick())
        for context in (None,{},{"you":{"id":"rpc"}},*({"you":{"id":ACTOR},k:{"source":"Studio call"}}
                         for k in ("group_request","simulation","huddle","voice_request","voice_followup","team_result"))):
            with self.subTest(context=context):
                self.assertEqual(self.lookup(context=context)["service_receipts"],[])
        self.assertEqual(self.lookup(notes_only=True),[])
        self.assertFalse(self.lookup(actor="rpc")["service_receipts"])
        for query in ("@receipts:other","@receipts:0","@receipts:123:owner","@receipts:1,2"):
            self.assertIn("error",self.lookup(query))
        f.update("INSERT INTO org_reading(member_id) VALUES(?)",ACTOR)
        self.assertEqual(self.lookup(),{"matches":[]})

    def test_removed_owner_question_makes_received_detail_unavailable(self):
        f=self.f
        f.permit()
        question=f.ask()
        self.assertIn("queued",f.submit(f.offer(messages=[question]),question=question["id"]))
        self.assertTrue(f.tick())
        inputs=org_lineage.Inputs()
        self.assertIn("private-result",str(self.lookup(inputs=inputs)))
        f.update("UPDATE org_events SET body='' WHERE id=?",question["id"])
        self.assertFalse(self.current(inputs))
        self.assertEqual(self.lookup()["service_receipts"],[])

    def test_worker_recalls_a_consumed_result_without_another_service_dispatch(self):
        from pathlib import Path
        from studio import org_runtime, cloud_provider
        from tests.hosted_fixture import hosted
        from tests.test_cloud_context import content, MODEL
        from tests.test_cloud_provider import reply, response
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.assertTrue(f.tick())
        def setup():
            swarm=hosted(f.path,Path("sources").resolve())
            swarm.org_api_model=MODEL
            swarm.org_cloud_engineering=True
            swarm.org_api_request=cloud_provider.Provider(lambda:"fixture")
            f.update("UPDATE org_api_start SET model=?",MODEL)
            f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+85000)
            f.update("UPDATE org_minds SET next_at=0 WHERE id=?",fixture.ACTOR)
            return swarm
        result=dict(title="Checked",report="This is the answer.",focus="Inspect",outlook="",memory="",
            signal="progress",revisit_minutes=60,messages=[],read="",reference="",service_request=None,
            project=dict(action="",id=0,title="",body="",status="",lead_id=""),
            deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
        bodies=[]
        with patch.object(cloud_provider,"HTTPSConnection") as fake:
            http=fake.return_value
            def capture(method,path,*,body,headers): bodies.append(json.loads(body))
            http.request.side_effect=capture
            http.getresponse.side_effect=[reply(response(result)),reply(response(output=[
                dict(type="reasoning",id="rs_2",summary=[],encrypted_content="synthetic"),
                dict(type="function_call",id="fc_1",call_id="call_1",status="completed",
                    arguments=json.dumps(dict(query="@receipts:1")),name="search_studio")])),reply(response(result))]
            self.assertTrue(org_runtime.process_one(setup(),clock=lambda:f.now))
            self.assertEqual(f.rows("SELECT unread FROM org_events WHERE kind='service'"),[(0,)])
            f.now+=12
            f.ask()
            self.assertTrue(org_runtime.process_one(setup(),clock=lambda:f.now))
        first,restored,follow=bodies
        self.assertIn("private-result",str(content(first)["service_receipts"]))
        self.assertIn("@receipts",str(restored))
        self.assertNotIn("private-result",str(restored))
        self.assertNotIn("private-input",str(bodies))
        item,=json.loads(follow["input"][-1]["output"])["service_receipts"]
        self.assertEqual(item["response"],{"state":"private-result"})
        self.assertEqual(f.calls,1)
        self.assertEqual(f.rows("SELECT status,charged FROM org_turns"),[("completed",1)]*3)

    def test_fresh_owner_only_local_review_across_cold_routes(self):
        from tests import test_cloud_learning
        if getattr(test_cloud_learning.OwnerRoute,"__unittest_skip__",False):
            self.skipTest("Requires the hosted HTTP dependencies.")
        self.f.permit(action="service_write")
        self.lost()
        decision=self.review()
        route=test_cloud_learning.OwnerRoute()
        self.addCleanup(route.doCleanups)
        route.setUp()
        route.swarm.db_path=self.f.path
        route.now=self.f.now
        route.http(decision,session="anonymous",status=401)
        route.http(session="viewer",status=403)
        route.http(decision,session="viewer",status=403)
        route.http(decision,session="old",status=428)
        self.assertNotIn("private-input",str(route.http()["service_reviews"]))
        route.http(dict(decision,binding="old"),status=409)
        result=route.http(decision)
        route.restart()
        route.http(decision,session="old",status=428)
        current=route.http(decision)
        self.assertEqual(current["result"],result["result"])
        self.assertEqual(current["service_reviews"][0]["state"],"unknown")
        self.assertEqual(current["grants"][0]["held_micros"],80)
        self.assertEqual(self.f.calls,1)

    def test_team_member_owns_result_and_later_scope_or_contract_cannot_read_it(self):
        import os
        f=self.f
        f.permit(actor="engineering",team=True)
        self.assertIn("queued",f.submit())
        self.assertTrue(f.tick())
        inputs=org_lineage.Inputs()
        self.assertIn("private-result",str(self.lookup(inputs=inputs)))
        for other in ("engineering","coordinator","rpc"):
            self.assertFalse(self.lookup(actor=other)["service_receipts"])
        with patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"rotated-synthetic-fixture"}):
            self.assertNotIn("response",self.lookup()["service_receipts"][0])
            self.assertFalse(self.current(inputs))
        with store.database(f.path,write=True) as db:
            replacement=store.retire(db,f.now,store.member(db,ACTOR),"Change seats",True,owner=True)
        self.assertFalse(self.lookup()["service_receipts"])
        self.assertFalse(self.lookup(actor=replacement)["service_receipts"])
        self.assertFalse(self.current(inputs))

    def test_managed_projection_stays_with_the_task(self):
        from studio import org_requests
        f=self.f
        f.permit(managed=True)
        with store.database(f.path,write=True) as db:
            org_requests._install(db)
            selected,=org_requests.discover(db,ACTOR,f.now)
            plan,encoded=org_requests.prepare(selected,"check",{"id":"private-input"})
            key=org_requests.enqueue(db,f.now,store.member(db,ACTOR),selected,plan,encoded,
                                      "managed:"+org_requests._key("fixture",ACTOR,"sample"))
            self.assertEqual(key,1)
        with patch("studio.cloud_session_services.authorized",return_value=True):
            self.assertTrue(f.tick())
        self.assertEqual(f.status()[0]["response"],{"state":"private-result"})
        self.assertNotIn("response",self.lookup()["service_receipts"][0])

    def test_review_after_revoke_is_audit_only_and_a_late_receipt_blocks_stale_review(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        attempts=[]
        def expire():
            f.now+=121
            self.assertTrue(f.tick())
            attempts.append(self.review())
        f.callback=expire
        self.assertTrue(f.tick())
        with self.assertRaises(store.Conflict):self.record(attempts[0])
        self.assertEqual(self.accounting(),(25,0,1))
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.lost(args='{"id":"second"}')
        f.revoke()
        f.update("UPDATE org_control SET enabled=0")
        signal=self.record(self.review(request_id="audit-only"))
        self.assertEqual(signal["result"]["status"],"reviewed")
        self.assertEqual(self.accounting(),(25,80,2))
        f.now+=store.DAY+1
        self.assertEqual(self.accounting(),(25,80,1))
        self.assertFalse(f.tick())
        self.assertEqual(f.calls,2)
