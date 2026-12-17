"""Local granted-connection tests. No sockets, credentials or provider calls."""
from concurrent.futures import ThreadPoolExecutor
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_requests, cloud_services, model, org_delivery, org_grants, org_knowledge, org_requests, org_store as store
from tests.hosted_fixture import authorize


NOW=1800000000
ACTOR="auxpow"
QUESTION="Check my private reference."


class PowerLoss(BaseException):
    pass


def profile(action):
    op={"operationId":"check","responses":{"200":{"description":"OK"}},
        "parameters":[{"name":"id","in":"path","required":True,"schema":{"type":"string"}}]}
    method="post" if action=="service_write" else "get"
    return dict(name="sample",root="https://api.example.invalid/v1",auth="bearer",
                allow={"check":dict(action=action,fields=["state"],max_micros=80,spent_field="cost")},
                spec=dict(openapi="3.1.1",info={"title":"Example","version":"1"},
                          paths={"/items/{id}":{method:op}}))


class Requests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"synthetic-offline-example"},clear=True))
        self.enterContext(patch.object(cloud_services,"_exchange",self.exchange))
        self.reset()

    def reset(self):
        self.now=NOW
        self.path=Path(self.enterContext(TemporaryDirectory()))/"service.db"
        store.init(self.path,NOW)
        self.swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event())
        self.service=SimpleNamespace(swarm=self.swarm)
        authorize(self.swarm,NOW,lambda *a,**k:self.fail("No model calls"))
        self.addCleanup(self.swarm.org_api_request.assert_not_called)
        self.calls=0
        self.callback=lambda:None
        self.spend=25
        self.update("UPDATE org_control SET enabled=1")

    def exchange(self,*_):
        self.calls+=1
        self.callback()
        return 200,json.dumps(dict(state="private-result",ignored="not approved",cost=self.spend)).encode()

    def update(self,sql,*args):
        with store.database(self.path,write=True) as db:
            db.execute(sql,args)

    def rows(self,sql):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql)]

    def permit(self,action="service_read",actor=ACTOR,**change):
        with store.database(self.path,write=True) as db:
            os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([profile(action)])
            targets=cloud_services.targets(db,self.now)
            self.target=next(t["target"] for t in targets if t["action"]==action)
            data=dict(action="grant",operation=action,target=self.target,actor=actor,team=False,day_limit=3,
                      expires_at=NOW+3600,max_micros=80,limit_micros=120,evidence="Current receipt",
                      remedy="Inspect before another attempt",confirm=True)
            data.update(change)
            self.grant=org_grants.manage(db,self.now,data,targets)

    def revoke(self):
        with store.database(self.path,write=True) as db:
            org_grants.manage(db,self.now,dict(self.grant,action="revoke"),[])

    def ask(self,actor=ACTOR):
        with store.database(self.path,write=True) as db:
            key=store.event(db,self.now,"owner","message","Question",QUESTION,peer=actor,notify=True)
            return dict(sender="owner",kind="message",body=QUESTION,id=key)

    def offer(self,actor=ACTOR,**context):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            context.setdefault("you",{"id":actor})
            schema=dict(type="object",properties={},required=[],additionalProperties=False)
            org_requests.offer(db,store.member(db,actor),context,schema,self.now)
            if "services" in context:
                self.assertTrue(model._matches({"service_request":None},schema))
            return context

    def submit(self,context=None,actor=ACTOR,**values):
        item=dict(target=self.target,action="send",operation="check",arguments='{"id":"private-input"}',
                  question=0,recipe="")
        item.update(values)
        if context is None:
            context=self.offer(actor)
        with store.database(self.path,write=True) as db:
            return org_requests.apply(db,store.member(db,actor),context,dict(service_request=item),self.now)

    def tick(self):
        return cloud_requests.tick(self.service,lambda:self.now)

    def status(self,actor=ACTOR):
        with store.database(self.path) as db:
            return org_requests.status(db,actor)

    def test_granted_team_preview_recipe_and_denied_shared_requests(self):
        self.assertNotIn("services",self.offer())
        self.assertFalse(self.tick())
        self.permit(actor="engineering",team=True)
        self.assertNotIn("services",self.offer("marketing"))
        for context in (dict(simulation=True),dict(group_request={"posts":[1]}),
                        dict(voice_request={"source":"Meet"})):
            self.assertNotIn("services",self.offer(**context))
        offer=self.offer()
        self.assertIn("check",str(offer["services"]))
        self.assertIn("No request sent",self.submit(offer,operation="GET /items/{id}",action="preview"))
        for args in ('{"id":"a","id":"b"}','{"other":"x"}','[]','{'):
            self.assertIn("held",self.submit(offer,action="preview",arguments=args))
        self.assertIn("Shared recipe",self.submit(action="share",arguments="{}",recipe="Use a short example."))
        self.assertIn("held",self.submit(action="share",recipe="Do not copy my arguments."))
        with store.database(self.path) as db:
            notes=org_knowledge.search(db,"short example",sector="engineering",member_id="rpc")
            self.assertIn("short example",str(notes))
            self.assertNotIn("private-input",str(notes))
        self.assertEqual(self.rows("SELECT count(*) FROM org_grant_claims"),[(0,)])
        self.assertEqual(self.calls,0)

    def test_standby_cannot_consume_a_current_grant(self):
        self.permit()
        self.assertIn("queued",self.submit())
        with patch.object(self.swarm,"org_deployment","other",create=True):
            self.assertFalse(self.tick())
            self.assertEqual(self.calls,0)
            self.assertEqual(self.status()[0]["state"],"queued")
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,1)
        self.assertEqual(self.status()[0]["state"],"succeeded")

    def test_one_signed_result_only_to_requester_and_explicit_owner_dm(self):
        self.permit()
        first,second,wrong=self.ask(),self.ask(),self.ask("rpc")
        context=self.offer(messages=[first,second])
        self.assertIn("held",self.submit(self.offer(messages=[wrong]),question=wrong["id"]))
        self.assertIn("queued",self.submit(context,question=first["id"]))
        self.assertIn("already recorded",self.submit(context,question=first["id"]))
        self.assertEqual(self.rows("SELECT count(*) FROM org_grant_claims"),[(1,)])
        # This write fails if the transport runs under the worker transaction.
        self.callback=lambda:self.update("UPDATE org_minds SET next_at=next_at")
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.calls,1)
        row,=self.status()
        self.assertEqual((row["state"],row["response"],row["spent_micros"]),
                         ("succeeded",{"state":"private-result"},25))
        self.assertFalse(self.status("rpc"))
        self.assertNotIn("private-result",str(self.rows("SELECT body FROM org_work")))
        self.assertNotIn("private-input",str(self.rows("SELECT body FROM org_events")))
        self.assertEqual(self.rows("SELECT message FROM org_chat_answers"),[(first["id"],)])
        self.assertIn("private-result",str(self.rows("SELECT body FROM org_events WHERE kind='owner'")))
        with store.database(self.path) as db:
            messages,_,_=org_delivery.packet(db,ACTOR,now=self.now)
        self.assertIn("private-result",str(self.offer(messages=messages)))
        self.assertNotIn("service_receipts",self.offer(messages=messages,group_request={"posts":[1]}))
        self.assertNotIn("private-result",str(self.offer()))
        self.assertNotIn("private-result",str(self.offer(group_request={"posts":[1]})))
        self.assertEqual(self.rows("SELECT plan FROM org_service_requests"),[("",)])

    def test_stop_role_change_revoked_grant_and_changed_contract_prevent_launch(self):
        for case in ("stop","role","revoke","binding","membership","reader","epoch","expiry","malformed","changed","swapped"):
            with self.subTest(case=case):
                self.reset()
                self.permit()
                self.assertIn("queued",self.submit())
                if case=="stop":self.update("UPDATE org_control SET enabled=0")
                if case=="epoch":self.update("UPDATE org_control SET epoch=epoch+1")
                if case=="expiry":self.now+=3600
                if case=="malformed":self.update("UPDATE org_service_requests SET plan='{'")
                if case=="changed":self.update("UPDATE org_service_requests SET plan=json_set(plan,'$.arguments.id','another')")
                if case=="swapped":
                    plan=cloud_services.prepare(self.target,"check",{"id":"new"})
                    self.update("UPDATE org_service_requests SET plan=?,digest=?",store.compact(plan),plan["digest"])
                if case=="role":self.update("UPDATE org_members SET role='Different' WHERE id=?",ACTOR)
                if case=="revoke":self.revoke()
                if case=="binding":os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]="different-offline-fixture"
                if case=="membership":
                    with store.database(self.path,write=True) as db:
                        new=store.retire(db,NOW,store.member(db,ACTOR),"Seat changed",True,owner=True)
                    self.assertNotIn("services",self.offer(new))
                if case=="reader":self.update("INSERT INTO org_reading(member_id) VALUES(?)",ACTOR)
                self.assertTrue(self.tick())
                self.assertEqual(self.calls,0)
                self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])

    def test_unknown_crash_is_charged_at_the_ceiling_and_never_replayed(self):
        self.permit(action="service_write",limit_micros=500)
        self.assertIn("queued",self.submit())
        def crash():
            raise PowerLoss
        self.callback=crash
        with self.assertRaises(PowerLoss):self.tick()
        self.now+=121
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.status()[0]["state"],"unknown")
        self.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertIn("held",self.submit())
        self.assertEqual(self.calls,1)
        with store.database(self.path) as db:
            self.assertEqual(org_grants.view(db,self.now)[0]["held_micros"],80)

    def test_bad_receipt_and_network_never_create_a_result(self):
        self.permit(limit_micros=200)
        self.assertIn("queued",self.submit())
        with patch.object(cloud_services,"verify",return_value=False):
            self.assertTrue(self.tick())
        self.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertIn("queued",self.submit(arguments='{"id":"second"}'))
        def timeout():
            raise TimeoutError("Never store provider details")
        self.callback=timeout
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.rows("SELECT state,response FROM org_service_requests"),[("unknown",None)]*2)
        self.assertFalse(self.rows("SELECT * FROM org_work"))
        self.assertNotIn("provider details",str(self.rows("SELECT body FROM org_events")))

    def test_revoke_during_send_keeps_spend_and_withholds_results(self):
        self.permit(action="service_compute")
        question=self.ask()
        self.assertIn("queued",self.submit(self.offer(messages=[question]),question=question["id"]))
        self.callback=self.revoke
        self.assertTrue(self.tick())
        self.assertEqual(self.rows("SELECT state,response FROM org_service_requests"),[("withheld",None)])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("succeeded",25)])
        self.assertFalse(self.rows("SELECT * FROM org_chat_answers"))
        self.assertFalse(self.rows("SELECT * FROM org_work"))

    def test_parallel_ticks_missing_cost_and_no_unrequested_dm(self):
        self.permit(action="service_compute",limit_micros=80)
        self.assertIn("queued",self.submit())
        self.spend=None
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(sum(pool.map(lambda _:self.tick(),range(3))),1)
        self.assertEqual(self.calls,1)
        self.assertFalse(self.rows("SELECT id FROM org_events WHERE kind='owner'"))
        self.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertIn("held",self.submit(arguments='{"id":"different"}'))
        with store.database(self.path) as db:
            self.assertEqual(org_grants.view(db,self.now)[0]["held_micros"],80)

    def test_stale_grants_and_daily_limit(self):
        self.permit(day_limit=1)
        before=self.offer()
        self.revoke()
        self.permit(day_limit=1)
        self.assertIn("held",self.submit(before))
        self.assertIn("queued",self.submit())
        self.assertTrue(self.tick())
        self.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertEqual(self.offer()["services"][0]["remaining"],0)
        self.assertIn("held",self.submit(arguments='{"id":"another"}'))
        self.assertEqual(self.calls,1)

    def test_overrun_retains_actual_charge_and_declined_attempt_is_not_success(self):
        for code in (200,403):
            with self.subTest(code=code):
                self.reset()
                self.permit()
                self.assertIn("queued",self.submit())
                with patch.object(cloud_services,"_exchange",return_value=(code,b'{"cost":95,"state":"high"}')):
                    self.assertTrue(self.tick())
                receipt,=self.status()
                self.assertEqual(receipt["state"],"withheld" if code==200 else "failed")
                self.assertIsNone(receipt["response"])
                self.assertEqual(receipt["spent_micros"],95)
                self.assertFalse(self.rows("SELECT id FROM org_work"))

    def test_private_result_from_the_delivered_batch_survives_newer_requests(self):
        self.permit(day_limit=10,limit_micros=800)
        for n in range(8):
            self.assertIn("queued",self.submit(arguments=json.dumps({"id":str(n)})))
            self.assertTrue(self.tick())
            self.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        with store.database(self.path) as db:
            messages,_,_=org_delivery.packet(db,ACTOR,now=self.now)
            self.assertEqual(org_requests.status(db,ACTOR,1)[0]["id"],1)
            self.assertFalse(org_requests.status(db,"rpc",1))
        received=self.offer(messages=messages)["service_receipts"]
        self.assertEqual([r["id"] for r in received],[6,5,4,3,2,1])
        self.assertEqual([r["id"] for r in self.status()],[8,7,6])

    def test_private_notice_is_scoped_again_at_delivery(self):
        self.permit()
        question=self.ask()
        self.assertIn("queued",self.submit(self.offer(messages=[question]),question=question["id"]))
        self.assertTrue(self.tick())
        with store.database(self.path) as db:
            messages,_,_=org_delivery.packet(db,ACTOR,now=self.now)
        def recent(**context):
            return self.offer(messages=messages,**context).get("service_receipts",[])
        original,=recent()
        self.assertEqual(original["response"],{"state":"private-result"})
        for name in ("voice_request","voice_followup","simulation","group_request","huddle"):
            self.assertFalse(recent(**{name:{"source":"Studio call"}}))
        self.assertFalse(recent(you={"id":"rpc"}))
        safe=dict(original)
        del safe["response"]
        with patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"rotated-synthetic-fixture"}):
            self.assertEqual(recent(),[safe])
        self.now+=3600
        self.assertEqual(recent(),[safe])
        self.permit(expires_at=self.now+3600)
        self.assertEqual(recent(),[safe]) # new grant does not reopen the prior result
        self.update("UPDATE org_events SET body='' WHERE id=?",question["id"])
        self.assertFalse(recent())

    def test_private_notice_and_its_reporting_path_after_restart(self):
        self.permit(actor="engineering",team=True)
        self.assertIn("queued",self.submit())
        self.assertTrue(self.tick())
        store.init(self.path,self.now+2)
        with store.database(self.path) as db:
            messages,_,_=org_delivery.packet(db,ACTOR,now=self.now)
        prior=self.offer(messages=messages)
        self.assertIn("private-result",str(prior))
        self.update("""UPDATE org_members SET parent_id='engineering-team'
            WHERE id=(SELECT parent_id FROM org_members WHERE id=?)""",ACTOR)
        self.assertNotIn("service_receipts",self.offer(messages=messages))
        with store.database(self.path) as db:
            self.assertFalse(org_requests.current(db,self.now,prior))

    def test_worker_revocation_before_authorization_or_before_commit(self):
        from studio import cloud_provider, org_runtime
        from tests.hosted_fixture import hosted
        from tests.test_cloud_context import content, MODEL
        from tests.test_cloud_provider import reply, response
        for sent in (0,1):
            with self.subTest(sent=sent):
                self.reset()
                self.permit()
                self.assertIn("queued",self.submit())
                self.assertTrue(self.tick())
                swarm=hosted(self.path,Path("sources").resolve())
                swarm.org_api_model=MODEL
                swarm.org_cloud_engineering=True
                self.update("UPDATE org_api_start SET model=?",MODEL)
                def lookup():
                    if not sent:
                        self.revoke()
                    return "fixture"
                swarm.org_api_request=cloud_provider.Provider(lookup)
                def turn():
                    self.update("UPDATE org_minds SET next_at=?,review_at=0",self.now+85000)
                    self.update("UPDATE org_minds SET next_at=0 WHERE id=?",ACTOR)
                    self.assertTrue(org_runtime.process_one(swarm,clock=lambda:self.now))
                result=dict(title="Checked",report="Private observation.",focus="Inspect",outlook="",
                    memory="Private observation.",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
                    project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
                def answer():
                    self.revoke()
                    return reply(response(dict(result,service_request=None)))
                with patch.object(cloud_provider,"HTTPSConnection") as fake:
                    http=fake.return_value
                    http.getresponse.side_effect=answer
                    turn()
                    self.assertEqual(http.request.call_count,sent)
                    self.assertEqual(self.rows("SELECT status,charged FROM org_turns"),[("interrupted",sent)])
                    self.assertFalse(self.rows("SELECT 1 FROM org_notes WHERE body='Private observation.'"))
                    self.assertFalse(self.rows("SELECT 1 FROM org_events WHERE body='Private observation.'"))
                    self.assertEqual(self.rows("SELECT unread FROM org_events WHERE kind='service'"),[(1,)])
                    self.now+=301
                    swarm.org_api_request=cloud_provider.Provider(lambda:"fixture")
                    http.getresponse.side_effect=None
                    http.getresponse.return_value=reply(response(dict(result,report="Receipt checked.",memory="")))
                    turn()
                    body=json.loads(http.request.call_args.kwargs["body"])
                    item,=content(body)["service_receipts"]
                    self.assertNotIn("private-result",str(body))
                    self.assertEqual((item["state"],item["spent_micros"]),("succeeded",25))
                    self.assertEqual(self.rows("SELECT unread FROM org_events WHERE kind='service'"),[(0,)])
                    self.assertFalse(self.tick())
                    self.assertEqual(self.calls,1)

    def test_late_delivery_only_reconciles_billing(self):
        self.permit()
        self.assertIn("queued",self.submit())
        self.callback=self.expire_dispatch
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.calls,1)
        row,=self.status()
        self.assertEqual((row["state"],row["spent_micros"],row["response"]),("withheld",25,None))
        self.assertFalse(self.rows("SELECT id FROM org_work"))

    def expire_dispatch(self):
        self.now+=121
        self.assertTrue(self.tick())
        item,=self.status()
        self.assertEqual((item["state"],item["spent_micros"]),("unknown",None))
        self.assertIsNotNone(item["notice"])
        return item["notice"]

    def test_late_pending_cost_holds_remainder_and_fences_queued_overrun(self):
        for price in (25,95):
            with self.subTest(price=price):
                self.reset()
                self.permit("service_compute",actor="engineering",team=True,limit_micros=160)
                self.assertIn("queued",self.submit())
                self.assertIn("queued",self.submit(actor="rpc",arguments='{"id":"other"}'))
                notices=[]
                def exchange(*_):
                    if notices:
                        return 200,b'{"state":"done","cost":80}'
                    notices.append(self.expire_dispatch())
                    return 202,json.dumps(dict(cost=price,state="pending")).encode()
                with patch.object(cloud_services,"_exchange",side_effect=exchange) as send:
                    self.assertTrue(self.tick())
                    self.assertEqual(self.rows("SELECT id FROM org_events WHERE kind='service'"),[(notices[0],)])
                    self.assertEqual(self.rows("""SELECT r.state,c.outcome,c.spent_micros,length(r.receipt),
                        length(c.receipt),r.notice,r.response FROM org_service_requests r
                        JOIN org_grant_claims c ON c.id=r.claim WHERE r.id=1"""),
                        [("unknown","unknown",price,64,64,notices[0],None)])
                    with store.database(self.path) as db:
                        grant,=org_grants.view(db,self.now)
                        self.assertEqual((grant["spent_micros"],grant["held_micros"]),(price,80+max(0,80-price)))
                    store.init(self.path,self.now+1)
                    self.now+=1
                    self.assertTrue(self.tick())
                    self.assertFalse(self.tick())
                    self.assertEqual(send.call_count,1 if price>80 else 2)
                    self.assertEqual(self.status("rpc")[0]["state"],"held" if price>80 else "succeeded")

    def test_pending_charge_needs_a_valid_receipt_and_keeps_the_daily_slot(self):
        for price,valid in ((17,True),(0,True),(None,True),(25,False)):
            with self.subTest(price=price,valid=valid):
                self.reset()
                self.permit("service_write",day_limit=1,limit_micros=160,expires_at=NOW+2*store.DAY)
                self.assertIn("queued",self.submit())
                def pending(*_):
                    self.expire_dispatch()
                    return 202,json.dumps(dict(cost=price)).encode()
                verify=cloud_services.verify if valid else lambda *_:False
                with patch.object(cloud_services,"_exchange",side_effect=pending) as send, \
                        patch.object(cloud_services,"verify",verify):
                    self.assertTrue(self.tick())
                    self.now+=store.DAY
                    store.init(self.path,self.now)
                    self.assertFalse(self.tick())
                    send.assert_called_once()
                expected=price if valid else None
                self.assertEqual(self.rows("SELECT outcome,spent_micros,length(receipt) FROM org_grant_claims"),
                                 [("unknown",expected,64 if valid else 0)])
                with store.database(self.path) as db:
                    spent=expected or 0
                    self.assertEqual(tuple(org_grants._usage(db,self.now,self.grant["id"])),(spent,80-spent,1))
                self.assertEqual(self.offer()["services"][0]["remaining"],0)

    def test_late_receipts_after_stop_do_not_wake_twice_or_deliver_data(self):
        for code,state in ((200,"withheld"),(202,"unknown"),(403,"failed")):
            with self.subTest(code=code):
                self.reset()
                self.permit("service_write")
                question=self.ask()
                self.assertIn("queued",self.submit(self.offer(messages=[question]),question=question["id"]))
                def stopped(*_):
                    self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
                    self.expire_dispatch()
                    self.update("UPDATE org_events SET unread=0 WHERE kind='service'")
                    return code,b'{"state":"private","cost":25}'
                with patch.object(cloud_services,"_exchange",side_effect=stopped) as send:
                    self.assertTrue(self.tick())
                    self.assertFalse(self.tick())
                    send.assert_called_once()
                item,=self.status()
                self.assertEqual((item["state"],item["spent_micros"],item["response"]),(state,25,None))
                self.assertEqual(self.rows("SELECT id,unread FROM org_events WHERE kind='service'"),[(item["notice"],0)])
                self.assertFalse(self.rows("SELECT 1 FROM org_chat_answers"))
                self.assertFalse(self.rows("SELECT 1 FROM org_work"))

    def test_expired_worker_cannot_replace_newer_receipt_or_settlement(self):
        for state in ("unknown","failed"):
            with self.subTest(state=state):
                self.reset()
                self.permit("service_write")
                self.assertIn("queued",self.submit())
                def reconciled(*_):
                    self.expire_dispatch()
                    with store.database(self.path,write=True) as db:
                        row=db.execute("SELECT * FROM org_service_requests").fetchone()
                        org_requests.report(db,row,self.now,state,spent=70,receipt="a"*64)
                    return 202,b'{"cost":25}'
                with patch.object(cloud_services,"_exchange",side_effect=reconciled):
                    self.assertTrue(self.tick())
                self.assertEqual(self.rows("SELECT state,receipt FROM org_service_requests"),[(state,"a"*64)])
                self.assertEqual(self.rows("SELECT outcome,spent_micros,receipt FROM org_grant_claims"),
                                 [(state,70,org_grants._digest("a"*64))])
                self.assertEqual(self.rows("SELECT count(*) FROM org_events WHERE kind='service'"),[(1,)])

    def test_private_service_menu_preserves_complete_operations(self):
        self.permit()
        info=self.offer()["services"][0]
        original=info["operations"][0]
        info["operations"]=[dict(original,operation=f"status{i}",path="/"+("a"*600)) for i in range(16)]
        seen=set()
        for turn in range(16):
            menu=org_requests._menu([info],turn)
            self.assertLessEqual(len(store.compact(menu).encode()),8192)
            for op in menu[0]["operations"]:
                self.assertIn(op,info["operations"])
                seen.add(op["operation"])
        self.assertEqual(len(seen),16)
