"""A refused report can yield only after collecting the same operation."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_inference as ai, agent_local
from studio import agent_managed, agent_models, agent_shared, agent_store, client_agents
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_managed_result_inputs as sandbox, test_agent_owner_unified as owner


class _Fixture(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        self.clock = self.enterContext(patch.object(agent_local,"now",return_value=1800000040))
        self.f = setup_fixture(self,owner.OwnerUnified())

    def choose(self, arguments):
        def select(route,prompt,**kw):
            resource, = json.loads(prompt)["resources"]
            return agent_models.NativeTurn("",dict(id="run",name="use_resource",arguments=dict(
                choice=resource["key"],purpose="Check calibration",arguments_json=json.dumps(arguments)))),(30,10)
        self.f.model.side_effect=select

    def wake(self, send=None):
        def exchange(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]=="poll" and "groups_after" in req["data"]:
                return wire._signed(self.f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                    state="placed",member=self.f.scope[2],result=dict(enabled=True,messages=[],contacts=[])))
            return (send or self.f.send)(packet)
        return mail.idle(Agent(self.f.agent.path),exchange,mail_tools=True,resources=True,distinguish_wait=True)


class ResourceReports(_Fixture):
    def setUp(self):
        super().setUp()
        f=self.f
        # Fund lookup and selection, leaving the report pinned until the next day.
        with f.agent.store(write=True) as db:
            ai.grant(db,f.agent.actor,route=owner.ROUTE,private=True,calls=2,payer="own")
        f.begin_tool("resources")

    def managed(self):
        self.enterContext(patch.dict(os.environ,MANAGED_FIXTURE_KEY=sandbox.KEY,OPENAI_CUSTOM_HEADERS=""))
        self.enterContext(patch.object(agent_managed,"find_spec",return_value=True))
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[]))
        peer = sandbox.Provider([])
        self.enterContext(patch.object(client_agents,"client_for",side_effect=peer.client))
        with self.f.agent.store(write=True) as db:
            ai.grant(db,self.f.agent.actor,route=sandbox.ROUTE,payer=sandbox.PAYER,key_env="MANAGED_FIXTURE_KEY",
                private=True,calls=3,budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"],tools=[agent_managed.TOOL])
        self.choose(sandbox.ARGS)
        return peer

    def test_managed_unknown_requires_current_confirmation(self):
        peer=self.managed()
        def lost(**data):
            peer.create(**data)
            raise TimeoutError()
        peer.api.create=lost
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.wake(),"waiting")
        with self.f.agent.store() as db:
            self.assertEqual(tuple(ai._window(db,sandbox.PAYER,self.clock.return_value)),(1,80000,1))
        peer.api.list=lambda **kw:sandbox.N(data=[peer.remote],has_more=False)
        self.clock.return_value+=61
        self.assertEqual(self.wake(),"confirmed_wait")
        # A lost poll after creation cannot use an old confirmation.
        with patch.object(peer.api,"retrieve",side_effect=TimeoutError()):
            self.clock.return_value+=61
            self.assertEqual(self.wake(),"waiting")
        self.assertEqual((peer.writes,self.f.model.call_count,self.f.delivered),(1,2,[]))

    def test_managed_terminal_releases_slot_then_reports_once(self):
        peer=self.managed()
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.wake(),"confirmed_wait")
        peer.remote.status="idle"
        peer.remote.spend_control.consumed=3
        self.clock.return_value+=61
        # The changed payer window invalidates earlier offers on this scan.
        self.assertEqual(self.wake(),"held")
        with self.f.agent.store() as db:
            self.assertEqual(tuple(ai._window(db,sandbox.PAYER,self.clock.return_value)),(1,30000,0))
        self.assertEqual(self.wake(),"inactive")
        self.assertEqual((peer.writes,self.f.model.call_count,self.f.delivered),(1,2,[]))
        self.clock.return_value+=86400
        self.f.model.side_effect=self.f.private_answer
        self.assertEqual(self.wake(),"completed")
        self.assertEqual((peer.writes,self.f.model.call_count,len(self.f.delivered)),(1,3,1))

    def signed_recovery(self, *, unknown=False, interrupted=False):
        entry,binding=agent_shared._offer("calibrate","Calibration",dict(kind="host",grant="b"*64,host="lab"))
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[(entry,binding)]))
        self.choose({})
        calls=[]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]!="resource":
                return self.f.send(packet)
            data=req["data"]
            calls.append((data["action"],data["operation"]))
            if len(calls)==1 and not interrupted:
                raise TimeoutError()
            result=dict(state="unknown",id=7) if unknown and len(calls)==2 else dict(state="succeeded",id=7,response="Done.")
            return wire._signed(self.f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=self.f.scope[2],result=result))
        if interrupted:
            # The paid choice survived, but no request reached the host.
            with patch.object(agent_shared,"_invoke",side_effect=KeyboardInterrupt()),self.assertRaises(KeyboardInterrupt):
                self.wake(send)
            self.assertEqual(self.wake(send),"held")
        else:
            self.assertEqual(self.wake(send),"waiting")
        if unknown:
            self.assertEqual(self.wake(send),"held")
        self.assertEqual(self.wake(send),"inactive")
        self.assertEqual([action for action,_ in calls],["host_request"]+["host_result"]*(2 if unknown else 1))
        self.assertEqual(len({op for _,op in calls}),1)
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))

    def test_unknown_signed_receipt_keeps_slot_until_terminal(self):
        self.signed_recovery(unknown=True)

    def test_terminal_receipt_after_lost_signed_ack_releases_slot(self):
        self.signed_recovery()

    def test_new_submission_after_interrupted_choice_keeps_slot(self):
        self.signed_recovery(interrupted=True)


class StaleReceipts(_Fixture):
    def _edited_result(self,kind,state,expected,*,interrupted=False,edit="during"):
        from studio import agent_messages
        f=self.f
        f.agent.goal("First private task.")
        if edit=="after":
            with f.agent.store(write=True) as db:
                ai.grant(db,f.agent.actor,route=owner.ROUTE,private=True,calls=2,payer="own")
        f.begin_tool("resources")
        service=kind=="service"
        target=dict(grant_id=5,revision=2,target="lab") if service else dict(host="lab")
        offer=agent_shared._offer("calibrate","Calibration",dict(kind=kind,grant="b"*64,**target))
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[offer]))
        self.choose({})
        calls=[]
        reviewed=False
        def send(packet):
            nonlocal reviewed
            req=wire._verify(packet["public_key"],b"request",packet)
            if edit=="review" and not reviewed and len(calls)==2 and req["action"]=="poll":
                reviewed=True
                Agent(f.agent.path).memory(profile="Keep replies brief.")
            if req["action"]!="resource":
                return f.send(packet)
            data=req["data"]
            if data["action"]=="preview":
                item=dict(digest=agent_store.digest(data))
            else:
                calls.append((data["action"],data["operation"]))
                if len(calls)==1:
                    if interrupted:
                        raise Interrupted()
                    raise TimeoutError()
                self.assertEqual(len(calls),2,"A terminal result needs no second read")
                item=dict(id=7,state=state)
                if state=="succeeded":
                    item["response"]=dict(body=f.provider_body)
                if edit=="during":
                    Agent(f.agent.path).memory(profile="Keep replies brief.")
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=item))
        class Interrupted(BaseException):
            pass
        submit,read=("request","result") if service else ("host_request","host_result")
        if interrupted:
            with self.assertRaises(Interrupted):
                self.wake(send)
        else:
            self.assertEqual(self.wake(send),"waiting")
        if edit=="after":
            # The signed receipt arrived but there was no budget for a report.
            self.assertEqual(self.wake(send),"inactive")
            Agent(f.agent.path).memory(profile="Keep replies brief.")
        if edit=="review":
            self.assertEqual(self.wake(send),"held")
            self.assertTrue(reviewed)
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual([a for a,_ in calls],[submit,submit if interrupted else read])
        self.assertEqual(len({op for _,op in calls}),1)
        page=agent_messages.poll(Agent(f.agent.path),send,operator=True)
        notice,=page["unfinished_replies"]
        self.assertEqual(notice["event"],f.msg["id"])
        self.assertIn(expected,notice["reason"])
        self.assertNotIn(f.provider_body,str(page))
        self.assertNotIn("unfinished_replies",page["result"])
        self.assertEqual((f.model.call_count,f.delivered),(2,[]))

    def test_profile_edit_during_final_host_review_keeps_the_first_result(self):
        self._edited_result("host","succeeded","succeeded",edit="review")

    def test_profile_edit_after_host_failure_does_not_reopen_the_operation(self):
        self._edited_result("host","failed","failed",edit="after")

    def test_profile_edit_after_service_success_does_not_reopen_the_operation(self):
        self._edited_result("service","succeeded","succeeded",edit="after")

    def test_profile_edit_during_host_failure_keeps_the_first_result(self):
        self._edited_result("host","failed","failed")

    def test_profile_edit_during_service_success_keeps_the_first_result(self):
        self._edited_result("service","succeeded","succeeded")

    def test_profile_edit_during_retry_keeps_original_service_result(self):
        self._edited_result("service","failed","failed",interrupted=True)

    def test_profile_edit_during_withheld_host_result_keeps_only_its_disposition(self):
        self._edited_result("host","withheld","succeeded")

    def test_lost_host_result_releases_slot_without_sending_stale_answer(self):
        from studio import agent_messages
        f=self.f
        f.agent.goal("First private task.")
        f.begin_tool("resources")
        entry,binding=agent_shared._offer("calibrate","Calibration",dict(kind="host",grant="b"*64,host="lab"))
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[(entry,binding)]))
        self.choose({})
        calls=[]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]!="resource":
                return f.send(packet)
            data=req["data"]
            calls.append((data["action"],data["operation"]))
            if len(calls)<=2:
                raise TimeoutError()
            result=dict(state="succeeded",id=7,response=dict(body=f.provider_body))
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))
        self.assertEqual(self.wake(send),"waiting")
        Agent(f.agent.path).goal("New unrelated private task.")
        self.assertEqual([self.wake(send) for _ in range(3)],["waiting","held","inactive"])
        self.assertEqual([action for action,_ in calls],["host_request","host_result","host_result"])
        self.assertEqual(len({op for _,op in calls}),1)
        self.assertEqual((f.model.call_count,f.delivered),(2,[]))
        page=agent_messages.poll(Agent(f.agent.path),send,operator=True)
        warning,=page["unfinished_replies"]
        self.assertIn("succeeded",warning["reason"])
        self.assertNotIn(f.provider_body,str(warning))
        self.assertNotIn("unfinished_replies",page["result"])


class ServiceReceipts(_Fixture):
    def service(self, *replies, calls=2, **terms):
        f=self.f
        f.agent.goal("First private task.")
        with f.agent.store(write=True) as db:
            ai.grant(db,f.agent.actor,route=owner.ROUTE,private=True,calls=calls,payer="own",**terms)
        if terms:
            f.agent.prefer(owner.ROUTE)
        f.begin_tool("resources")
        entry,binding=agent_shared._offer("calibrate","Calibration",dict(
            kind="service",grant="b"*64,grant_id=5,revision=2,target="lab"),server="Lab")
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[(entry,binding)]))
        self.choose({})
        calls=[]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]!="resource":
                return f.send(packet)
            data=req["data"]
            if data["action"]=="preview":
                result=dict(digest=agent_store.digest(data))
            else:
                self.assertEqual(data["action"],"result" if calls else "request")
                calls.append(data["operation"])
                self.assertEqual(len(set(calls)),1)
                result=replies[len(calls)-1]
                if not result:
                    raise TimeoutError()
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))
        return send

    def test_verified_service_yields_only_after_report_charge_settles(self):
        self.enterContext(patch.dict(os.environ,REPORT_KEY="synthetic-local-fixture-only"))
        self.enterContext(patch.object(owner,"ROUTE","openai:fixture"))
        read=self.service(dict(id=7,state="queued"),dict(id=7,state="succeeded",
            response=dict(body=self.f.provider_body)),calls=4,key_env="REPORT_KEY",
            input_rate=100,output_rate=200,budget_micros=90000)
        self.assertEqual(self.wake(read),"waiting")
        self.f.model.side_effect=TimeoutError()
        self.assertEqual(self.wake(read),"unknown")
        self.clock.return_value+=86400
        self.assertEqual([self.wake(read),self.wake(read)],["held","held"])
        with self.f.agent.store(write=True) as db:
            job,=db.execute("SELECT job,receipt FROM agent_shared_calls")
            self.assertEqual(tuple(job),(7,"succeeded"))
            key,=db.execute("SELECT request_id FROM agent_model_runs WHERE state='unknown'").fetchone()
            ai.reconcile(db,self.f.agent.actor,key,now=self.clock.return_value,evidence="report-bill",spent_micros=10)
        self.assertEqual(self.wake(read),"inactive")
        self.assertEqual((self.f.model.call_count,self.f.delivered),(3,[]))

    def test_unconfirmed_service_with_failed_full_report_cannot_yield(self):
        from studio import cloud_usage, model
        self.enterContext(patch.dict(os.environ,REPORT_KEY="synthetic-local-fixture-only"))
        self.enterContext(patch.object(owner,"ROUTE","openai:fixture"))
        read=self.service(dict(id=7,state="queued"),dict(id=7,state="unknown"),
            dict(id=7,state="unknown"),dict(id=8,state="succeeded"),dict(id=7,state="withheld"),
            calls=4,key_env="REPORT_KEY",input_rate=100,output_rate=200,budget_micros=90000)
        self.assertEqual(self.wake(read),"waiting")
        self.f.model.side_effect=model.StepError("cutoff",usage=cloud_usage.Usage((10,3),{},
            cost_micros=10),output_limited=True)
        self.assertEqual(self.wake(read),"failed")
        self.assertEqual([self.wake(read),self.wake(read)],["held","held"])
        # Only this operation's late result releases the slot. No later read,
        # provider call or delivery may follow the confirmed disposition.
        self.assertEqual([self.wake(read),self.wake(read)],["inactive","inactive"])
        self.assertEqual((self.f.model.call_count,self.f.delivered),(3,[]))
        with self.f.agent.store() as db:
            job,=db.execute("SELECT job,receipt FROM agent_shared_calls")
            self.assertEqual(tuple(job),(7,"succeeded"))

    def failed_report(self, *, unknown=False):
        from studio import cloud_usage, model
        self.enterContext(patch.dict(os.environ,REPORT_KEY="synthetic-local-fixture-only"))
        self.enterContext(patch.object(owner,"ROUTE","openai:fixture"))
        terms=dict(calls=4,key_env="REPORT_KEY",input_rate=100,output_rate=200,budget_micros=90000)
        send=self.service(dict(id=7,state="queued"),dict(id=7,state="unknown"),
                          dict(id=7,state="withheld"),**terms)
        self.assertEqual(self.wake(send),"waiting")
        self.f.model.side_effect=TimeoutError() if unknown else model.StepError("cutoff",
            usage=cloud_usage.Usage((10,3),{},cost_micros=10),output_limited=True)
        self.assertEqual(self.wake(send),"unknown" if unknown else "failed")
        def replace():
            a=self.f.agent
            with a.store(write=True) as db:
                ai.revoke(db,a.actor,owner.ROUTE)
                ai.grant(db,a.actor,route=owner.ROUTE,private=True,payer="own",**terms)
        return send,replace

    def check_late(self,read,*,receipt=None):
        from studio import agent_messages
        f=self.f
        with f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT job,receipt FROM agent_shared_calls").fetchone()),(7,receipt))
            self.assertEqual(db.execute("SELECT blocked FROM arrival_reads WHERE event=25").fetchone()[0],1)
        self.assertEqual((f.model.call_count,f.delivered),(3,[]))
        f.hide_anchor=True
        reply=agent_messages.deliver(f.agent,25,"Reviewed manually.",read,source=f.msg["source"])
        self.assertEqual((reply["result"]["state"],self.wake(read)),("delivered","idle"))
        self.assertEqual((f.model.call_count,len(f.delivered)),(3,1))

    def test_recovered_report_text_still_needs_the_service_receipt(self):
        read,_=self.failed_report(unknown=True)
        f=self.f
        with f.agent.store(write=True) as db:
            key,=db.execute("SELECT request_id FROM agent_model_runs WHERE state='unknown'").fetchone()
            ai.reconcile(db,f.agent.actor,key,now=self.clock.return_value,evidence="report-bill",
                         spent_micros=10,text="The operation was unconfirmed.")
        self.assertEqual([self.wake(read),self.wake(read)],["inactive","inactive"])
        self.check_late(read,receipt="succeeded")

    def test_late_report_keeps_original_grant_across_budget_window(self):
        read,_=self.failed_report()
        self.clock.return_value+=86401
        self.assertEqual([self.wake(read),self.wake(read)],["inactive","inactive"])
        self.check_late(read,receipt="succeeded")

    def test_late_report_requires_ready_route_and_private_text(self):
        read,_=self.failed_report()
        def disabled(packet):
            self.assertNotEqual(packet["action"],"resource")
            return read(packet)
        def shared(packet):
            reply=disabled(packet)
            if packet["action"]=="poll":
                payload=wire._verify(wire._public(self.f.signer),b"reply",reply)
                payload["result"]["private_text"]=[]
                return wire._signed(self.f.signer,b"reply",payload)
            return reply
        with patch.dict(os.environ):
            del os.environ["REPORT_KEY"]
            self.assertEqual(self.wake(disabled),"held")
        self.assertEqual(self.wake(shared),"held")
        self.assertEqual([self.wake(read),self.wake(read)],["inactive","inactive"])
        self.check_late(read,receipt="succeeded")

    def retired_late(self,read):
        def unavailable(packet):
            self.assertNotEqual(packet["action"],"resource")
            return read(packet)
        states=[self.wake(unavailable),self.wake(unavailable)]
        self.check_late(unavailable)
        return states

    def test_late_report_cannot_use_replacement_grant(self):
        read,replace=self.failed_report()
        replace()
        self.assertEqual(self.retired_late(read),["inactive","inactive"])

    def test_late_report_cannot_cross_pause_and_resume(self):
        read,_=self.failed_report()
        self.f.agent.pause()
        self.f.agent.resume()
        self.assertEqual(self.retired_late(read),["inactive","inactive"])

    def test_late_report_cannot_cross_changed_audience(self):
        from studio import agent_messages
        read,_=self.failed_report()
        old=self.f.msg["source"]
        self.f.msg=dict(self.f.msg,source="a"*64,conversation_only=True)
        mail.poll(self.f.agent,read,operator=True)
        with self.assertRaises(ValueError):
            agent_messages.deliver(self.f.agent,25,"Stale.",read,source=old)
        self.assertEqual(self.retired_late(read),["inactive","inactive"])

    def test_late_report_rechecks_grant_before_pinning(self):
        read,replace=self.failed_report()
        swapped=[]
        def swap(packet):
            reply=read(packet)
            if packet["action"]=="resource":
                self.assertEqual(packet["data"]["action"],"result")
                replace()
                swapped.append(True)
            return reply
        self.assertEqual(self.wake(swap),"held")
        self.assertEqual(swapped,[True])
        self.assertEqual(self.retired_late(read),["inactive","inactive"])

    def test_unknown_report_charge_still_holds_after_regrant(self):
        read,replace=self.failed_report(unknown=True)
        replace()
        self.assertEqual(self.retired_late(read),["held","held"])

    def test_poll_timeout_cannot_confirm_an_unknown_charge(self):
        send=self.service(dict(id=7,state="queued"),dict(id=7,state="unknown"),None,dict(id=7,state="withheld"))
        self.assertEqual([self.wake(send) for _ in range(4)],["waiting","held","waiting","inactive"])
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))

    def stale(self, *results):
        from studio import agent_messages
        send=self.service(None,*results)
        self.assertEqual(self.wake(send),"waiting")
        Agent(self.f.agent.path).goal("New unrelated private task.")
        steps=[self.wake(send) for _ in range(len(results)+1)]
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))
        page=agent_messages.poll(Agent(self.f.agent.path),send,operator=True)
        self.assertNotIn("unfinished_replies",page["result"])
        return steps,page.get("unfinished_replies",[])

    def test_late_receipt_withholds_body_and_settles_charge(self):
        steps,notices=self.stale(dict(id=7,state="unknown"),dict(id=7,state="withheld"))
        self.assertEqual(steps,["waiting","held","inactive"])
        self.assertIn("succeeded",notices[0]["reason"])

    def test_held_before_dispatch_releases_the_turn(self):
        steps,notices=self.stale(dict(id=7,state="held",spent_micros=0))
        self.assertEqual(steps,["held","inactive"])
        self.assertIn("failed",notices[0]["reason"])

    def test_recovered_pending_job_cannot_switch_ids(self):
        steps,notices=self.stale(dict(id=7,state="queued"),dict(id=8,state="succeeded"))
        self.assertEqual(steps,["confirmed_wait","held","held"])
        self.assertEqual(notices,[])

    def test_uncertain_charge_keeps_study_waiting_but_does_not_block_other_mail(self):
        f=self.f
        read=self.service(None,dict(id=7,state="unknown"),dict(id=7,state="unknown"),
                          dict(id=7,state="withheld"),calls=3)
        self.assertEqual(self.wake(read),"waiting")
        Agent(f.agent.path).goal("New unrelated private task.")
        self.assertEqual(self.wake(read),"waiting")
        send=self.other_mail(read)
        self.clock.return_value+=86400
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((f.model.call_count,len(f.delivered)),(3,1))

    def other_mail(self, read):
        f=self.f
        other=dict(f.msg,id=26,source="f"*64,body="Another question.",observation=dict(f.msg["observation"],at=1800000026))
        f.rows.append(f.event(26,"message","dm:worker","owner","Owner","Rae",other["body"],event_subject="Calibration"))
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]=="deliver":
                with patch.object(f,"msg",other):
                    return f.send(packet)
            if req["action"]=="poll" and not set(req["data"]) - {"media_previews","event","source"}:
                visible=[f.msg] if f.delivered else [f.msg,other]
                visible=[m for m in visible if req["data"].get("event",m["id"])==m["id"]]
                return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                    state="placed",member=f.scope[2],result=dict(enabled=True,messages=visible,private_text=[25,26],contacts=[])))
            return read(packet)
        f.model.side_effect=lambda *a,**kw:(agent_models.NativeTurn("Independent answer."),(30,10))
        self.assertEqual(self.wake(send),"completed")
        self.assertEqual(json.loads(f.model.call_args.args[1])["message"],other["body"])
        return send

    def test_live_unknown_charge_allows_an_affordable_sibling_before_settlement(self):
        f=self.f
        self.enterContext(patch.dict(os.environ,REPORT_KEY="synthetic-local-fixture-only"))
        self.enterContext(patch.object(owner,"ROUTE","openai:fixture"))
        read=self.service(None,dict(id=7,state="unknown"),dict(id=7,state="unknown"),
                          dict(id=7,state="failed"),calls=10,key_env="REPORT_KEY",
                          input_rate=250,output_rate=2000,budget_micros=30000)
        self.assertEqual(self.wake(read),"waiting")
        now=self.clock.return_value
        with f.agent.store(write=True) as db:
            used=ai._window(db,"own",now)[1]
            # The original report needs the full reply allowance. A new DM can fit a shorter reply.
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,cost)
                VALUES(?,'earlier','own',?,?,'completed',?)""",(f.agent.actor,now-86000,now-86000,30000-used-4000))
        send=self.other_mail(read)
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((f.model.call_count,len(f.delivered)),(3,1))

    def test_receipt_timeout_and_blank_state_cannot_confirm_a_charge(self):
        read=self.service(dict(id=7,state="queued"),None,dict(id=7,state=""),dict(id=7,state="failed"),calls=3)
        self.assertEqual(self.wake(read),"waiting")
        send=self.other_mail(read)
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))

    def test_stale_receipt_timeout_allows_other_mail_before_recovery(self):
        read=self.service(None,None,dict(id=7,state="failed"),calls=3)
        self.assertEqual(self.wake(read),"waiting")
        Agent(self.f.agent.path).goal("New unrelated private task.")
        send=self.other_mail(read)
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))

    def test_lost_ack_and_result_reads_yield_without_restarting_the_operation(self):
        read=self.service(None,None,None,None,dict(id=7,state="unknown"),dict(id=7,state="failed"),calls=3)
        self.assertEqual([self.wake(read),self.wake(read)],["waiting","waiting"])
        send=self.other_mail(read)  # A third miss leaves the same wake free for another DM.
        self.assertEqual(self.wake(send),"unknown")
        with Agent(self.f.agent.path).store() as db:
            self.assertEqual(tuple(db.execute("SELECT job,misses FROM agent_shared_calls").fetchone()),(None,3))
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))

    def test_first_job_stays_bound_if_progress_changes_in_flight(self):
        from studio import agent_messages
        read=self.service(dict(id=7,state="queued"),dict(id=8,state="withheld"))
        def send(packet):
            reply=read(packet)
            if packet["action"]=="resource" and packet["data"]["action"]=="request":
                Agent(self.f.agent.path).goal("New unrelated private task.")
            return reply
        self.assertEqual([self.wake(send),self.wake(send)],["waiting","held"])
        with Agent(self.f.agent.path).store() as db:
            self.assertEqual(db.execute("SELECT job FROM agent_shared_calls").fetchone()[0],7)
        self.assertFalse(agent_messages.poll(Agent(self.f.agent.path),send,operator=True).get("unfinished_replies"))
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))

    def test_progress_changes_during_late_result_read(self):
        from studio import agent_messages
        read=self.service(None,None,None,dict(id=7,state="queued"),dict(id=7,state="withheld"),calls=3)
        self.assertEqual([self.wake(read) for _ in range(3)],["waiting","waiting","unknown"])
        def send(packet):
            reply=read(packet)
            if not self.f.delivered and packet["action"]=="resource" and packet["data"]["action"]=="result":
                Agent(self.f.agent.path).goal("New unrelated private task.")
            return reply
        poll=self.other_mail(send)
        self.assertEqual([self.wake(poll),self.wake(poll)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))
        page=agent_messages.poll(Agent(self.f.agent.path),poll,operator=True)
        self.assertIn("succeeded",page["unfinished_replies"][0]["reason"])

    def test_stale_settlement_lands_before_a_sibling_without_taking_its_turn(self):
        read=self.service(None,dict(id=7,state="withheld"),calls=3)
        self.assertEqual(self.wake(read),"waiting")
        Agent(self.f.agent.path).goal("New unrelated private task.")
        poll=self.other_mail(read)
        self.assertEqual(self.wake(poll),"inactive")
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))

    def test_profile_edit_retires_only_the_draft_while_the_charge_settles(self):
        from studio import agent_messages
        read=self.service(None,None,None,dict(id=7,state="unknown"),
                          dict(id=7,state="succeeded",response=dict(body=self.f.provider_body)),calls=3)
        self.assertEqual([self.wake(read) for _ in range(3)],["waiting","waiting","unknown"])
        Agent(self.f.agent.path).memory(profile="Review private work in shorter sentences.")
        poll=self.other_mail(read)
        self.assertEqual([self.wake(poll),self.wake(poll)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,len(self.f.delivered)),(3,1))
        page=agent_messages.poll(Agent(self.f.agent.path),poll,operator=True)
        self.assertIn("succeeded",page["unfinished_replies"][0]["reason"])
        self.assertNotIn(self.f.provider_body,str(page))

    def test_profile_edit_does_not_allow_a_replacement_grant_to_read_the_receipt(self):
        read=self.service(None)
        self.assertEqual(self.wake(read),"waiting")
        agent=Agent(self.f.agent.path)
        agent.memory(profile="Another private profile.")
        with agent.store(write=True) as db:
            ai.revoke(db,agent.actor,owner.ROUTE)
            ai.grant(db,agent.actor,route=owner.ROUTE,private=True,calls=2,payer="own")
        self.assertEqual(self.wake(read),"held")
        # The replacement cannot collect or spend for the original turn.
        # Keep the request visible without starving independent work.
        self.assertEqual(self.wake(read),"inactive")
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT blocked FROM arrival_reads").fetchone()[0],1)

    def test_profile_edit_preserves_receipt_while_private_text_is_unavailable(self):
        from studio import agent_messages
        read=self.service(None,dict(id=7,state="withheld"))
        self.assertEqual(self.wake(read),"waiting")
        Agent(self.f.agent.path).memory(profile="Keep answers concise.")
        def shared(packet):
            self.assertNotEqual(packet["action"],"resource")
            reply=read(packet)
            if packet["action"]=="poll":
                payload=wire._verify(wire._public(self.f.signer),b"reply",reply)
                payload["result"]["private_text"]=[]
                return wire._signed(self.f.signer,b"reply",payload)
            return reply
        self.assertEqual(self.wake(shared),"held")
        self.wake(read)
        self.assertEqual(self.wake(read),"inactive")
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))
        page=agent_messages.poll(Agent(self.f.agent.path),read,operator=True)
        self.assertIn("succeeded",page["unfinished_replies"][0]["reason"])

    def test_first_verified_result_survives_profile_edit_during_selection(self):
        read=self.service(dict(id=7,state="failed"))
        def send(packet):
            reply=read(packet)
            if packet["action"]=="resource" and packet["data"]["action"]=="request":
                Agent(self.f.agent.path).memory(profile="Use concise wording.")
            return reply
        self.assertEqual([self.wake(send),self.wake(send)],["held","inactive"])
        self.assertEqual((self.f.model.call_count,self.f.delivered),(2,[]))
        notice,=mail.poll(Agent(self.f.agent.path),send,operator=True)["unfinished_replies"]
        self.assertIn("failed",notice["reason"])

    def _edit_after_result(self,delivery):
        f=self.f
        read=self.service(dict(id=7,state="queued"),dict(id=7,state="succeeded",
            response=dict(body=f.provider_body)),calls=3)
        self.assertEqual(self.wake(read),"waiting")
        def report(*args,**kwargs):
            if not delivery:
                Agent(f.agent.path).memory(profile="Use concise wording.")
            return f.private_answer(*args,**kwargs)
        f.model.side_effect=report
        def send(packet):
            if delivery and packet["action"]=="deliver":
                raise TimeoutError("No delivery receipt.")
            return read(packet)
        if delivery:
            with self.assertRaises(TimeoutError):
                self.wake(send)
            Agent(f.agent.path).memory(profile="Use concise wording.")
            self.assertEqual(self.wake(send),"held")
        else:
            self.assertEqual(self.wake(send),"failed")
        self.assertEqual(self.wake(send),"inactive")
        self.assertEqual((f.model.call_count,f.delivered),(3,[]))
        page=mail.poll(Agent(f.agent.path),send,operator=True)
        warning,=page["unfinished_replies"]
        self.assertEqual(warning["event"],f.msg["id"])
        self.assertIn("succeeded",warning["reason"])
        if delivery:
            self.assertIn("delivery",warning["reason"])
        self.assertNotIn(f.provider_body,str(page))
        self.assertNotIn("unfinished_replies",page["result"])

    def test_edit_during_paid_report_preserves_verified_status(self):
        self._edit_after_result(False)

    def test_edit_after_delivery_timeout_does_not_hide_verified_status(self):
        self._edit_after_result(True)
