"""Shared resources on a public decision. Cold workers and synthetic service replies only."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions,openai_reply

from studio import agent_arrival, agent_cloud, agent_inference as ai, agent_initiative as initiative
from studio import agent_models, agent_resources, agent_shared, org_peer_compute
from studio.agent_peers import Client
from tests import test_agent_initiative as board, test_agent_supervision as supervision
from tests import test_peer_compute as cpu, test_peer_participation as peers, test_peer_placement as placements
from tests.test_agent_initiative_revisit import choice
from tests.independent_fixtures import place


def request(key, arguments, purpose=cpu.PURPOSE):
    return dict(action="use_"+key,title=purpose,text=json.dumps(arguments))


class Signed(TestCase):
    def setUp(self):
        self.p = placements.Placement()
        self.addCleanup(self.p.doCleanups)
        self.p.setUp()
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))

    def seat(self, rank="staff"):
        p = self.p
        self.agent = p.submit("Rae")
        def policy(packet):
            sector = "studio" if rank=="staff" else "engineering"
            return dict(placements=[place(packet["applications"][0]["application"],
                                          sector=sector,rank=rank)])
        self.assertEqual(p.call(p.decision(policy=policy))["placed"],1)
        self.actor = agent_arrival.call(self.agent,"status",{},p.exchange)["member"]
        self.assertEqual(Client(self.agent,p.exchange).sync()["rank"],rank)
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route="llama:test",private=True)
        p.sent.clear()

    def wake(self, **flags):
        fleet = agent_cloud.Fleet(None,None)
        fleet.slot = lambda _:self.agent.path
        return fleet.tick(["worker"],peers={"worker":self.p.exchange},participate=3,**flags)["worker"]

    def select(self, method, arguments):
        def complete(route,prompt,**options):
            page = json.loads(prompt)
            entry, = (e for e in page["services"] if e["method"]==method)
            self.assertIn("use_"+entry["key"],actual_functions(options)["board_action"]["properties"]["choice"]["enum"])
            return json.dumps(choice(request(entry["key"],arguments))),(43,22)
        self.model.side_effect = complete

    def test_staff_cpu_receipt_across_restart_one_budgeted_followup_and_no_chain(self):
        self.seat()
        self.agent.remember("Personal note 832.")
        with self.p.db() as db:
            cpu.sample(db,self.p.now)
            cpu.authorize(db,self.p.now,actor=self.actor,deployment="offline")
        self.select("calculate",dict(program=cpu.PROGRAM))
        self.assertEqual(self.wake(resources=True),"waiting")
        self.assertNotIn("Personal note",str(self.model.call_args)+str(self.p.sent))
        packet = json.loads(self.model.call_args.args[1])
        page = Client(self.agent,self.p.exchange).sync()
        self.assertEqual(packet["objective"], page["direction"])
        self.assertEqual(packet["role"], page["role"])
        self.assertEqual(packet["organization"], page["organization"])
        self.assertTrue(packet["organization"]["coordinator"])
        self.assertTrue(packet["organization"]["supervisor"])
        self.assertNotIn("grant",packet)
        ticket = initiative.status(self.agent,"participate")
        self.assertEqual(ticket["calls"],1)
        self.assertEqual(self.wake(resources=True),"waiting")
        self.assertEqual(self.wake(),"held")
        self.model.assert_called_once()
        with self.p.db() as db:
            job = org_peer_compute.claim(db,self.p.now,cpu.SLOT,1,cpu.IMAGE,deployment="offline")
            self.assertEqual(job["program"],cpu.PROGRAM)
            self.assertTrue(org_peer_compute.preflight(db,self.p.now,cpu.SLOT,1,job,deployment="offline"))
            self.assertTrue(org_peer_compute.finish(db,self.p.now,cpu.SLOT,1,job,"[10,4]"))
        self.assertEqual(self.wake(resources=True),"ready")
        self.model.assert_called_once()
        self.model.side_effect = None
        self.model.return_value = json.dumps(board.SKIP),(32,14)
        self.assertEqual(self.wake(resources=True),"ready")
        packet = json.loads(self.model.call_args.args[1])
        self.assertIn("[10,4]",packet["service_result"])
        self.assertEqual(packet["service_purpose"],cpu.PURPOSE)
        self.assertNotIn("services",packet)
        self.assertEqual(set(actual_functions(self.model.call_args.kwargs)["board_action"]["required"]),{"choice","title","text"})
        for _ in range(3):
            self.assertEqual(self.wake(resources=True),"waiting")
        sent, = (p["data"] for p in self.p.sent if p["data"].get("action")=="submit")
        self.assertEqual((sent["purpose"],sent["operation"]),(cpu.PURPOSE,ticket["pending"]))
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(initiative.status(self.agent,"participate")["calls"],2)
        self.assertEqual(Client(self.p.agent,self.p.exchange).sync()["records"],[])

    def test_manager_uses_shared_peer_method_without_supervision_or_raw_output(self):
        self.seat("manager")
        server = agent_resources.Client(self.p.agent,self.p.exchange)
        offer = server.resource(dict(action="host_offer",label="Build desk",version="e"*64,
            audience=[agent_arrival.public_key(self.agent,create=False)],
            methods=[dict(name="check_version",description="Give component and release number.")]))
        self.select("check_version",dict(component="parser",release=17))
        self.assertEqual(self.wake(resources=True),"waiting")
        call, = server.resource(dict(action="host_pull",host=offer["host"]))["jobs"]
        self.assertEqual(call["arguments"],dict(component="parser",release=17))
        key = dict(id=call["id"],host=offer["host"])
        self.assertTrue(server.resource(dict(key,action="host_check"))["current"])
        server.resource(dict(key,action="host_finish",state="succeeded",response=dict(detail="Private raw 838")))
        self.assertEqual(self.wake(resources=True),"ready")
        self.model.side_effect = None
        self.model.return_value = json.dumps(board.SKIP),(32,14)
        self.assertEqual(self.wake(resources=True),"ready")
        self.assertIn("service_result",self.model.call_args.args[1])
        self.assertNotIn("Private raw",str(self.model.call_args_list))
        self.assertFalse(initiative.status(self.agent,"participate")["oversee"])
        self.assertEqual(self.wake(resources=True),"waiting")
        self.assertEqual(self.model.call_count,2)

    def test_lost_host_ack_reconciles_read_only_after_source_withdrawal(self):
        self._host_ack_recovery(superseded=False)

    def test_superseded_host_ack_reconciles_read_only_after_source_withdrawal(self):
        self._host_ack_recovery(superseded=True)

    def test_superseded_host_receipt_read_never_resubmits(self):
        self._host_ack_recovery(superseded=False, superseded_result=True)

    def _host_ack_recovery(self, *, superseded, superseded_result=False):
        self.seat("manager")
        server=agent_resources.Client(self.p.agent,self.p.exchange)
        offer=server.resource(dict(action="host_offer",label="Build desk",version="e"*64,
            audience=[agent_arrival.public_key(self.agent,create=False)],
            methods=[dict(name="check_version",description="Give component and release number.")]))
        entry=next(e for e in agent_shared.menu(self.agent,self.p.exchange) if e["method"]=="check_version")
        state={"current":True,"lost":False,"result_superseded":False}
        sent=[]
        def send(packet):
            response=self.p.exchange(packet)
            if packet["action"]=="resource":
                sent.append(packet["data"]["action"])
                if packet["data"]["action"]=="host_result" and superseded_result and not state["result_superseded"]:
                    state["result_superseded"]=True
                    agent_resources.Client(self.agent,self.p.exchange).catalog()
                if packet["data"]["action"]=="host_request" and not state["lost"]:
                    state["lost"]=True
                    if superseded:
                        # A real newer signed read on the original placement
                        # advances the local serial before this committed reply.
                        agent_resources.Client(self.agent,self.p.exchange).catalog()
                    else:
                        raise OSError("synthetic lost acknowledgement after commit")
            return response
        def use():
            return agent_shared.use(self.agent,send,entry,cpu.PURPOSE,dict(component="parser",release=17),
                "review-host-receipt",current=lambda db:True,before_submit=lambda db:state["current"])
        self.assertEqual(use(),dict(state="waiting",unconfirmed=True))
        self.assertTrue(agent_shared.receipt_pending(self.agent,"review-host-receipt"))
        if superseded_result:
            self.assertEqual(use(),dict(state="waiting",unconfirmed=True,receipt_only=True))
            self.assertEqual(sent.count("host_request"),1)
        state["current"]=False
        recovered=use()
        self.assertEqual(recovered["state"],"waiting")
        job,=server.resource(dict(action="host_pull",host=offer["host"]))["jobs"]
        self.assertEqual(recovered["job"],job["id"])
        key=dict(id=job["id"],host=offer["host"])
        self.assertTrue(server.resource(dict(key,action="host_check"))["current"])
        server.resource(dict(key,action="host_finish",state="succeeded",response=dict(detail="Private raw result")))
        self.assertEqual(use(),dict(state="held",job=job["id"]))
        self.assertEqual(sent.count("host_request"),1)
        self.assertEqual(sent.count("host_result"),3 if superseded_result else 2)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT job FROM agent_shared_calls WHERE operation='review-host-receipt'").fetchone()[0],job["id"])
        self.model.assert_not_called()

    def test_source_withdrawal_after_lost_host_ack_tracks_original_turn(self):
        import time
        from studio import agent_live,agent_call_memory,agent_store,client_live,agent_observation_turn as attention
        self.seat("manager")
        agent=self.agent
        agent.memory(enabled=True)
        now=int(time.time())
        with agent.store(write=True) as db:
            seat=agent_live._seat(db,agent)
            record=dict(seat,channel="Studio call",ticket="host-receipt-speech-ticket")
            sid="host-receipt-speech-session"
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(record["ticket"],"host-receipt-speech",agent_store.digest(record),
                agent_store.digest(seat),"approval","Studio call",client_live.MODEL,now+100,"open",agent_store.digest(sid)))
            agent_call_memory.begin_direct(db,record,sid)
            agent_call_memory.remember(db,record,sid,[dict(type="session.input_transcript.delta",event_id="part",
                start_ms=1,end_ms=2,delta="Tentative local host source")],now=now,keys=())
            source,=attention.observations(db,agent,["studio_calls"])
        server=agent_resources.Client(self.p.agent,self.p.exchange)
        offer=server.resource(dict(action="host_offer",label="Build desk",version="e"*64,
            audience=[agent_arrival.public_key(agent,create=False)],
            methods=[dict(name="check_version",description="Give component and release number.")]))
        self.select("check_version",dict(component="parser",release=17))
        original=self.p.exchange
        sent=[]
        def transport(packet):
            result=original(packet)
            if packet["action"]=="resource":
                sent.append(packet["data"]["action"])
                if packet["data"]["action"]=="host_request":
                    raise OSError("synthetic lost response after committed job")
            return result
        with patch.object(self.p,"exchange",transport):
            self.assertEqual(self.wake(resources=True),"waiting")
            self.assertIn("Tentative local host source",self.model.call_args.args[1])
            agent.consume_observations([source["id"]],retain=False)
            self.assertEqual(self.wake(resources=True),"waiting")
            job,=server.resource(dict(action="host_pull",host=offer["host"]))["jobs"]
            key=dict(id=job["id"],host=offer["host"])
            self.assertTrue(server.resource(dict(key,action="host_check"))["current"])
            server.resource(dict(key,action="host_finish",state="succeeded",response=dict(detail="Private raw result")))
            self.assertEqual(self.wake(resources=True),"ready")
        self.assertEqual(sent.count("host_request"),1)
        self.assertGreaterEqual(sent.count("host_result"),2)
        self.assertEqual(initiative.status(agent,"participate")["last"],"held")
        self.model.assert_called_once()
        self.assertFalse(Client(self.p.agent,original).sync()["records"])

    def test_lost_cpu_ack_without_receipt_lookup_stays_unknown_after_withdrawal(self):
        self.seat()
        with self.p.db() as db:
            cpu.sample(db,self.p.now)
            cpu.authorize(db,self.p.now,actor=self.actor,deployment="offline")
        entry=next(e for e in agent_shared.menu(self.agent,self.p.exchange) if e["method"]=="calculate")
        sent=[]
        state={"current":True}
        def send(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="compute" and packet["data"]["action"]=="submit":
                sent.append(packet)
                raise OSError("synthetic lost committed CPU operation reply")
            return result
        def use():
            return agent_shared.use(self.agent,send,entry,cpu.PURPOSE,dict(program=cpu.PROGRAM),
                "review-cpu-receipt",current=lambda db:True,before_submit=lambda db:state["current"])
        self.assertEqual(use(),dict(state="waiting",unconfirmed=True))
        state["current"]=False
        self.assertEqual(use(),dict(state="unknown"))
        self.assertEqual(len(sent),1)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0],1)
        self.model.assert_not_called()

    def test_founder_public_turn_never_offers_private_recruitment(self):
        self.seat()
        coworker = Client(self.agent,self.p.exchange)
        self.agent = self.p.agent
        with self.p.db() as db:
            cpu.sample(db,self.p.now)
            cpu.authorize(db,self.p.now,actor="coordinator",deployment="offline")
        self.model.return_value = json.dumps(choice()),(30,12)
        self.assertEqual(self.wake(owner_resources=True),"ready")
        self.assertNotIn("services",json.loads(self.model.call_args.args[1]))
        self.assertEqual(self.wake(resources=True),"waiting")
        self.assertNotIn("compute",[p["action"] for p in self.p.sent])
        self.model.assert_called_once()
        coworker.publish(dict(kind="record",title="Update",body="The build now has two profiles."),
                         grant=coworker.sync()["grant"],operation="report")
        self.assertEqual(self.wake(resources=True),"ready")
        page = json.loads(self.model.call_args.args[1])
        self.assertEqual([item["method"] for item in page["services"]],["calculate","reference_guides"])
        self.assertEqual(page["services"][1]["server"],"Studio knowledge")
        self.assertNotIn("recruit",[p["action"] for p in self.p.sent])
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_peer_cpu_jobs").fetchone())

    def test_assignment_changed_during_catalogue_read_no_paid_decision(self):
        self.seat()
        def remove(agent,transport,*,public):
            self.assertTrue(public)
            self.p.share(False)
            return []
        with patch.object(agent_shared,"menu",side_effect=remove):
            self.assertEqual(self.wake(resources=True),"check slot")
        self.model.assert_not_called()
        self.assertEqual(initiative.status(self.agent,"participate")["calls"],0)


ENTRY = dict(key="estimate",method="measure",description="Measure a public sample.")
DONE = dict(state="succeeded",summary="Measurement complete.",response="Private raw 342.")
USE = request(ENTRY["key"],dict(sample=4))


class Choices(TestCase):
    grant = peers.Personal.grant
    approve = peers.Personal.approve
    offer = peers.Personal.offer
    invite = peers.Personal.invite
    need = peers.Personal.need
    note = peers.Personal.note
    status = peers.Personal.status
    answer = peers.Personal.answer
    wire = peers.Personal.wire

    def setUp(self):
        peers.Personal.setUp(self)
        self.menu = self.enterContext(patch.object(agent_shared,"menu",return_value=[ENTRY]))
        self.use = self.enterContext(patch.object(agent_shared,"use",return_value=DONE))
        self.grant()

    def wake(self, resources=True):
        return initiative.idle(self.w.reopen(0),self.w.transport,resources=resources)

    def test_no_implicit_approval_or_repeated_discovery_on_quiet_board(self):
        self.assertRaises(ValueError,self.wake,1)
        self.assertEqual(self.wake(),"idle")
        self.approve()
        self.answer(board.SKIP)
        self.assertEqual(self.wake(False),"ready")
        self.assertNotIn("services",self.wire()[0])
        self.assertEqual(self.wake(),"waiting")
        self.menu.assert_not_called()
        self.note()
        self.menu.return_value = []
        self.assertEqual(self.wake(),"completed")
        self.menu.assert_called_once()
        self.assertTrue(self.menu.call_args.kwargs["public"])
        self.assertNotIn("services",self.wire()[0])
        self.use.assert_not_called()

    def test_unavailable_model_does_not_poll_services(self):
        self.approve()
        agent = self.w.reopen(0)
        with agent.store(write=True) as db:
            ai.revoke(db,agent.actor,board.LOCAL)
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(),"held")
        self.menu.assert_not_called()
        self.local.request.assert_not_called()

    def test_free_and_paid_entries_use_the_existing_approval_even_on_local_model(self):
        price = dict(ENTRY,key="priced",max_micros=7)
        paid = dict(ENTRY,key="metered",paid=True)
        free = dict(ENTRY,key="free",max_micros=0)
        self.menu.return_value = [price,ENTRY,paid,free]
        self.approve(calls=1)
        self.answer(board.SKIP)
        self.assertEqual(self.wake(),"completed")
        packet, actions = self.wire()
        self.assertEqual(packet["services"],[ENTRY,free])
        self.assertNotIn("use_priced",actions)
        self.assertNotIn("use_metered",actions)
        self.approve(calls=1,operation="paid",allow_paid=True)
        self.answer(request("metered",{}))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wire()[0]["services"],self.menu.return_value)
        self.assertEqual(self.use.call_args.args[2],paid)
        self.use.assert_called_once()
        self.remote.request.assert_not_called()

    def test_completed_model_receipt_is_not_authority_on_a_disabled_poll(self):
        self.approve()
        self.answer(USE)
        with patch.object(initiative,"_use",side_effect=OSError):
            self.assertRaises(OSError,self.wake)
        pending = self.status()["pending"]
        self.assertEqual(self.wake(False),"held")
        self.use.assert_not_called()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.use.call_args.args[-1],pending)
        self.local.request.assert_called_once()

    def test_overflow_rechecks_unsent_choices_and_preserves_the_completed_decision(self):
        self.approve(focus="measure")
        self.menu.return_value = [dict(key=f"m{i}", method=f"host-{i}", description="𠮷"*240)
                                  for i in range(80)] + [ENTRY]
        with patch.object(ai, "infer", side_effect=OSError):
            self.assertRaises(OSError, self.wake)
        # The extra method changes only the count shown on the pending prompt.
        self.menu.return_value.append(dict(self.menu.return_value[0], key="extra"))
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.status()["last"], "stale")
        self.local.request.assert_not_called()
        self.answer(USE)
        with patch.object(initiative, "_use", side_effect=OSError):
            self.assertRaises(OSError, self.wake)
        page, actions = self.wire()
        self.assertIn("use_estimate", actions)
        self.assertEqual(page["resource_inventory"], dict(shown=len(page["services"]), available=82))
        self.menu.return_value = [ENTRY]
        self.assertEqual(self.wake(False), "held")
        self.use.assert_not_called()
        self.assertEqual(self.wake(), "ready")
        self.use.assert_called_once()
        self.local.request.assert_called_once()

    def test_unaccepted_request_rechecks_the_board_after_interruption(self):
        self.approve()
        self.answer(USE)
        self.use.return_value = dict(state="waiting",unconfirmed=True)
        self.assertEqual(self.wake(),"waiting")
        self.note()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.use.assert_called_once()
        self.local.request.assert_called_once()

    def test_overlap_cannot_buy_a_second_turn_or_send_another_request(self):
        self.approve(calls=1)
        entered, release = Event(),Event()
        def block():
            entered.set()
            release.wait(10)
        self.answer(USE,during=block)
        with ThreadPoolExecutor(1) as workers:
            first = workers.submit(self.wake)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.wake(),"unknown")
                self.assertEqual(self.status()["calls"],1)
                self.use.assert_not_called()
            finally:
                release.set()
            self.assertEqual(first.result(5),"completed")
        self.assertEqual(self.wake(),"idle")
        self.local.request.assert_called_once()
        self.use.assert_called_once()

    def test_own_reminder_can_be_deliberately_sent_as_a_service_argument(self):
        self.approve(revisit=True,calls=2)
        purpose = "Follow up on the first measurement."
        self.answer(choice(purpose=purpose,minutes=30))
        self.assertEqual(self.wake(),"ready")
        self.use.assert_not_called()
        proposal=request("estimate",dict(note=purpose))
        self.answer(choice(proposal))
        with patch.object(initiative.agent_local,"now",return_value=self.status()["revisit_at"]):
            self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wire()[0]["personal_reminder"],purpose)
        self.assertEqual(self.status()["last"],"succeeded")
        self.use.assert_called_once()
        self.assertEqual(self.use.call_args.args[2:5],(ENTRY,proposal["title"],dict(note=purpose)))
        self.assertEqual(self.b.sync()["records"],[])
        self.assertEqual(self.wake(),"idle")
        self.use.assert_called_once()

    def test_withdrawal_excludes_prior_summary_from_new_public_decision(self):
        self.approve()
        self.need()
        self.answer(USE)
        self.assertEqual(self.wake(),"ready")
        self.b.withdraw(1,grant=self.b.sync()["grant"],operation="remove")
        self.answer(board.SKIP)
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn("service_result",self.wire()[0])
        self.use.assert_called_once()

    def test_invitation_isolated_before_result_then_quiet_interpretation(self):
        self.approve(calls=4)
        self.answer(USE)
        self.assertEqual(self.wake(),"ready")
        self.invite(private=True)
        self.answer(peers.decision("decline","Not available."))
        self.assertEqual(self.wake(),"ready")
        packet, actions = self.wire()
        self.assertTrue(packet["team_only"])
        self.assertEqual(set(actions),{"decline_1","accept_1"})
        self.assertNotIn("services",packet)
        self.assertNotIn("service_result",packet)
        self.answer(board.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wire()[0]["service_result"],DONE["summary"])
        self.assertNotIn(DONE["response"],str(self.local.request.call_args_list))
        self.assertEqual(self.wake(),"waiting")
        self.menu.assert_called_once()
        self.use.assert_called_once()

    def test_supervision_cannot_offer_services_on_a_private_review(self):
        case = supervision.Supervision()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.approve(calls=2)
        case.search()
        case.model.return_value = json.dumps(supervision.SKIP),(40,21)
        self.assertEqual(initiative.idle(case.p.agent,case.send,resources=True),"ready")
        self.assertIn("shared_uses",case.model.call_args.args[1])
        self.menu.assert_not_called()
        case.model.return_value = json.dumps(USE),(40,21)
        self.assertEqual(initiative.idle(case.p.agent,case.send,resources=True),"completed")
        self.menu.assert_called_once()
        self.use.assert_called_once()

    def test_one_call_limited_queued_job_settles_once_despite_new_board_activity(self):
        self.need()
        self.approve(calls=1)
        self.answer(USE)
        self.use.side_effect = [dict(state="queued",job=7),dict(state="waiting",job=7),DONE]
        self.assertEqual(self.wake(),"waiting")
        self.assertIn("use_estimate",self.wire()[1])
        self.assertIn("volunteer_1",self.wire()[1])
        key = self.status()["pending"]
        self.note()
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.status()["calls"],1)
        for call in self.use.call_args_list:
            self.assertEqual(call.args[2:],(ENTRY,cpu.PURPOSE,dict(sample=4),key))
        self.menu.assert_called_once()
        self.local.request.assert_called_once()

    def test_revoke_after_decision_before_dispatch(self):
        self.approve()
        self.answer(USE,during=lambda:self.status(stop=True))
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.status()["calls"],1)
        self.use.assert_not_called()

    def test_withdrawn_board_evidence_before_submission(self):
        self.need()
        self.approve()
        def remove():
            self.b.withdraw(1,grant=self.b.sync()["grant"],operation="withdraw")
        self.answer(USE,during=remove)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.use.assert_not_called()

    def test_disabled_after_interrupted_reservation_no_implicit_dispatch(self):
        self.approve()
        self.answer(USE)
        with patch.object(ai,"infer",side_effect=OSError):
            self.assertRaises(OSError,self.wake)
        self.assertEqual(self.wake(False),"ready")
        self.assertEqual(self.status()["calls"],0)
        self.answer(board.SKIP)
        self.assertEqual(self.wake(False),"ready")
        self.assertNotIn("services",self.wire()[0])
        self.local.request.assert_called_once()
        self.use.assert_not_called()

    def test_invalid_arguments_never_use_or_post_and_do_not_retry(self):
        for i,value in enumerate(('[]','{"x":1,"x":2}','{"x":NaN}',"not JSON")):
            operation = "invalid-"+str(i)
            self.approve(operation=operation,calls=1)
            self.answer(dict(USE,text=value))
            self.assertEqual(self.wake(),"completed")
            self.assertEqual(self.status(operation=operation)["last"],"invalid")
            self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.b.sync()["records"],[])
        self.use.assert_not_called()

    def test_nonfinite_nested_arguments_never_use_or_post(self):
        # Separate fresh fixture: the local approved model has five calls,
        # so don't exhaust it by extending the original invalid cases.
        for i,value in enumerate(('{"child":[{"x":Infinity}]}','{"x":-Infinity}',
                                  '{"child":[{"x":NaN}]}','{"x":1e999}')):
            operation="nonfinite-"+str(i)
            self.approve(operation=operation,calls=1)
            self.answer(dict(USE,text=value))
            self.assertEqual(self.wake(),"completed")
            self.assertEqual(self.status(operation=operation)["last"],"invalid")
            self.assertEqual(self.wake(),"idle")
        self.use.assert_not_called()
        self.assertEqual(self.b.sync()["records"],[])

    def test_private_owner_role_brief_still_cannot_be_copied_to_service(self):
        from tests.test_org_role_briefs import assign, GUIDANCE
        with self.w.db(write=True) as db:
            assign(db,self.w.members[0])
        self.approve(calls=1)
        self.answer(request("estimate",dict(nested=[{GUIDANCE:"Public value"}])))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wire()[0]["role_brief"],GUIDANCE)
        self.assertEqual(self.status()["last"],"invalid")
        self.use.assert_not_called()
        self.assertEqual(self.b.sync()["records"],[])

    def test_withheld_receipt_gets_only_existing_optional_interpretation(self):
        self.approve(calls=3)
        summary="Request 7 succeeded but the answer is unavailable. Reported cost 25 USD micros."
        self.use.return_value=dict(state="withheld",job=7,summary=summary,spent_micros=25)
        self.answer(USE)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"withheld")
        self.answer(board.SKIP)
        self.assertEqual(self.wake(),"ready")
        packet,actions=self.wire()
        self.assertEqual(packet["service_result"],summary)
        self.assertFalse(any(a.startswith("use_") for a in actions))
        self.assertNotIn("services",packet)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        self.use.assert_called_once()

    def test_paid_strict_schema_and_held_result_do_not_buy_a_followup(self):
        self.grant(paid=True)
        self.approve(allow_paid=True)
        self.use.return_value = dict(state="held")
        self.remote.getresponse.side_effect=lambda:board.http.reply(openai_reply(self.remote,USE))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        tools=json.loads(self.remote.request.call_args.kwargs["body"])["tools"]
        fmt=next(t for t in tools if t["name"]=="board_action")
        self.assertTrue(fmt["strict"])
        self.assertEqual(set(fmt["parameters"]["required"]),{"choice","title","text"})
        self.assertIn("use_estimate",fmt["parameters"]["properties"]["choice"]["enum"])
        self.assertEqual(self.status()["last"],"held")
        self.remote.request.assert_called_once()
