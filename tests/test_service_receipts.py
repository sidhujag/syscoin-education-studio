"""Synthetic service worker, private lookups and owner evidence. No remote calls."""
from hashlib import sha256
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_learning, org_service_receipts, org_grants, org_lineage, org_requests
from studio import org_store as store
from tests import test_org_requests as fixture
from tests import seeded_roster

PG_URL=os.getenv("STUDIO_TEST_PG_URL")
ACTOR=fixture.ACTOR
FINGERPRINT=sha256(b"synthetic-service-record-19").hexdigest()


class Receipts(TestCase):
    def setUp(self):
        self.f=fixture.Requests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def lookup(self,query="@receipts:1",actor=ACTOR,inputs=None,context=True):
        if context is True:
            context={"you":{"id":actor}}
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            who=store.member(db,actor,active=False)
            return org_service_receipts.lookup(db,who,query,inputs or org_lineage.Inputs(),self.f.now,context)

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

    def prior_receipt(self,state="succeeded",*,spent=25,receipt=True):
        """Seed a previously committed service receipt, never dispatch old epoch work."""
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIsNotNone(row)
            if row["state"]=="queued":
                db.execute("UPDATE org_service_requests SET state='dispatch',deadline=? WHERE id=?",
                           (self.f.now+120,row["id"]))
                row=db.execute("SELECT * FROM org_service_requests WHERE id=?",(row["id"],)).fetchone()
            digest=sha256(f"historical-receipt:{row['id']}:{state}".encode()).hexdigest() if receipt else ""
            org_requests.report(db,row,self.f.now,state,spent=spent,receipt=digest,
                response=store.compact({"state":"private-result"}) if state=="succeeded" else None)
        self.assertEqual(self.f.calls,0)

    def lost(self,*,args='{"id":"private-input"}'):
        self.assertIn("queued",self.f.submit(arguments=args))
        self.f.now+=121
        self.prior_receipt("unknown",spent=None,receipt=False)
        seeded_roster.init(self.f.path,self.f.now)
        self.assertFalse(self.f.tick())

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
        seeded_roster.init(f.path,f.now+5)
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
        self.assertEqual(f.calls,0)
        self.assertEqual(f.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("unknown",None)])
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        self.assertFalse(f.rows("SELECT message FROM org_chat_answers"))

    def test_partial_cost_late_signed_worker_receipt_remains_authoritative(self):
        f=self.f
        f.permit(action="service_compute")
        self.assertIn("queued",f.submit())
        self.prior_receipt("unknown",spent=None,receipt=False)
        self.assertEqual(self.read()[0]["state"],"unknown")
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(0,80,1))
        # An earlier authenticated late receipt settles cost even after the
        # owner reviewed an unknown outcome; it cannot become new delivery.
        self.prior_receipt("withheld",spent=25)
        self.assertEqual(self.accounting(),(25,0,1))
        self.assertEqual(f.calls,0)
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
        self.assertEqual(f.calls,0)

    def test_partial_known_charge_and_unknown_delivery_stay_held(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.prior_receipt("unknown",spent=23)
        self.assertEqual(self.accounting(),(23,57,1))
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(23,57,1))
        self.assertFalse(f.tick())

    def _retained_exact_receipt(self, postgres):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.prior_receipt()
        if postgres:
            from studio import pg_workspace
            with patch.dict(os.environ,{"STUDIO_TEST_PG_URL":PG_URL}):
                from tests.pg_fixture import pg_pool
                pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=f.path.read_bytes()):
                f.path=f.swarm.db_path=pg_workspace.Workspace(pool,None)
        from tests.test_event_replay_scale import instruction_count
        def measure(db):
            inputs=org_lineage.Inputs()
            def read():
                return org_service_receipts.lookup(db,store.member(db,ACTOR,active=False),
                    "@receipts:1",inputs,f.now,{"you":{"id":ACTOR}})
            if postgres:
                return read(),None,inputs
            result,ticks=instruction_count(db,read)
            return result,ticks,inputs

        with store.database(f.path) as db:
            original,=org_requests.status(db,ACTOR,1)
            prior,ticks,inputs=measure(db)
            self.assertEqual(prior["service_receipts"][0]["response"],{"state":"private-result"})
        # Historical settled requests by the same member in the same role,
        # under a distinct retired service grant. No connector execution.
        count=200 if postgres else 24000
        with store.database(f.path,write=True) as db:
            archive=db.execute("""INSERT INTO org_grants(revision,actor,team,action,target,created_at,
                expires_at,day_limit,limit_micros,max_micros,evidence,remedy,status)
                SELECT revision,actor,team,action,'archived-target',created_at,expires_at,day_limit,
                    limit_micros,max_micros,evidence,remedy,'revoked' FROM org_grants WHERE id=?""",
                (f.grant["id"],)).lastrowid
            db.execute("""INSERT INTO org_grant_members(grant_id,member,path)
                SELECT ?,member,path FROM org_grant_members WHERE grant_id=?""",(archive,f.grant["id"]))
            db.execute("""WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<?)
                INSERT INTO org_grant_claims(grant_id,revision,actor,action,target,request_id,evidence,
                    started,max_micros,outcome,spent_micros,receipt,reported)
                SELECT ?,revision,actor,action,'archived-target','archive-'||i,evidence,started,max_micros,
                    'succeeded',spent_micros,receipt,reported
                FROM org_grant_claims CROSS JOIN seq WHERE id=1""",(count,archive))
            db.execute("""INSERT INTO org_service_requests(request,actor,role,epoch,question,connection,
                    target,action,operation,claim,digest,plan,state,created,updated,deadline,receipt,
                    response,work,report,notice)
                SELECT 'archive-'||c.id,r.actor,r.role,r.epoch,r.question,r.connection,c.target,r.action,
                    r.operation,c.id,r.digest,r.plan,'succeeded',r.created,r.updated,r.deadline,r.receipt,
                    r.response,r.work,r.report,r.notice
                FROM org_service_requests r CROSS JOIN org_grant_claims c
                WHERE r.id=1 AND c.grant_id=?""",(archive,))
        with store.database(f.path) as db:
            after,more,_=measure(db)
            self.assertEqual(after,prior)
            if not postgres:
                self.assertLessEqual(more,ticks+20,(ticks,more))
            self.assertTrue(inputs.current(db,f.now))
            self.assertEqual(org_requests.status(db,ACTOR,1),[original])
            self.assertEqual(org_requests.status(db,ACTOR,1,notices=[original["notice"]]),[original])
            self.assertEqual(org_requests.status(db,ACTOR,1,notices=[]),[])
            self.assertEqual(org_requests.status(db,ACTOR,1,notices=[-1]),[])
            self.assertEqual(org_requests.status(db,ACTOR,count+2),[])
            self.assertEqual(org_requests.status(db,"rpc",1),[])
            self.assertEqual([r["id"] for r in org_requests.status(db,ACTOR)],
                             [count+1,count,count-1])
            self.assertEqual([r["id"] for r in org_requests.status(db,ACTOR,notices=[original["notice"]])],
                             list(range(count+1,count-5,-1)))
            self.assertEqual(org_requests.status(db,ACTOR,notices=[]),[])
        self.assertEqual(f.calls,0)

    def test_exact_retained_receipt_seeks_its_id(self):
        self._retained_exact_receipt(False)

    @skipUnless(PG_URL,"Disposable PostgreSQL not configured")
    def test_exact_retained_receipt_postgres(self):
        self._retained_exact_receipt(True)

    def test_recent_vs_one_projection_and_scope_changes(self):
        f=self.f
        f.permit(day_limit=8,limit_micros=800)
        for n in range(4):
            self.assertIn("queued",f.submit(arguments=json.dumps({"id":str(n)})))
            self.prior_receipt()
            f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        f.update("UPDATE org_events SET unread=0 WHERE kind='service'")
        seeded_roster.init(f.path,f.now)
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
        self.prior_receipt()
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
        self.prior_receipt()
        for context in (None,{},{"you":{"id":"rpc"}},*({"you":{"id":ACTOR},k:{"source":"Studio call"}}
                         for k in ("group_request","simulation","huddle","voice_request","voice_followup","team_result"))):
            with self.subTest(context=context):
                self.assertEqual(self.lookup(context=context)["service_receipts"],[])
        self.assertFalse(self.lookup(actor="rpc")["service_receipts"])
        for query in ("@receipts:other","@receipts:0","@receipts:123:owner","@receipts:1,2"):
            self.assertIn("error",self.lookup(query))
        f.update("INSERT INTO org_reading(member_id) VALUES(?)",ACTOR)
        self.assertEqual(self.lookup(),{"service_receipts":[]})

    def test_removed_owner_question_makes_received_detail_unavailable(self):
        f=self.f
        f.permit()
        question=f.ask()
        self.assertIn("queued",f.submit(f.offer(messages=[question]),question=question["id"]))
        self.prior_receipt()
        inputs=org_lineage.Inputs()
        self.assertIn("private-result",str(self.lookup(inputs=inputs)))
        f.update("UPDATE org_events SET body='' WHERE id=?",question["id"])
        self.assertFalse(self.current(inputs))
        self.assertEqual(self.lookup()["service_receipts"],[])

    def test_authorized_historical_lookup_of_consumed_result_without_new_dispatch(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.prior_receipt()
        f.update("UPDATE org_events SET unread=0 WHERE kind='service'")
        f.now+=12
        seeded_roster.init(f.path,f.now)
        item,=self.lookup()["service_receipts"]
        self.assertEqual(item["response"],{"state":"private-result"})
        self.assertNotIn("private-input",str(item))
        self.assertNotIn("private-result",str(self.lookup("@receipts")))
        self.assertFalse(f.tick())
        self.assertEqual(f.calls,0)
        self.assertFalse(f.rows("SELECT id FROM org_turns"))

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
        self.assertEqual(self.f.calls,0)

    def test_team_member_owns_result_and_later_scope_or_contract_cannot_read_it(self):
        import os
        f=self.f
        f.permit(actor="engineering",team=True)
        self.assertIn("queued",f.submit())
        self.prior_receipt()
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
        self.prior_receipt()
        self.assertEqual(f.status()[0]["response"],{"state":"private-result"})
        self.assertNotIn("response",self.lookup()["service_receipts"][0])

    def test_review_after_revoke_is_audit_only_and_a_late_receipt_blocks_stale_review(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.submit())
        self.prior_receipt("unknown",spent=None,receipt=False)
        old=self.review()
        self.prior_receipt("withheld",spent=25)
        with self.assertRaises(store.Conflict):self.record(old)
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
        self.assertEqual(f.calls,0)
