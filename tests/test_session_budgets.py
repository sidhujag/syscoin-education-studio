"""Synthetic owner, scheduler, session and browser receipts. No service or credentials."""
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_agents, cloud_browser, cloud_session_api, cloud_sessions as worker, cloud_voice
from studio import org_capacity, org_lineage, org_sessions as tasks, org_steering, org_store as store
from tests import test_org_runtime as scripted


TASK=dict(kind="review",title="Check the example",brief="Compare the public examples.",
          helpers=0,cents=20,verify="",targets=[])


class TeamLimits(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.swarm.org_cloud_engineering=True
        f.swarm.org_parallelism=2
        f.swarm.org_shutdown=Event()
        self.model=f.swarm.org_api_model
        self.revision=1
        self.service=NS(swarm=f.swarm,config=NS(model=self.model),presence=lambda:(f.now,True),
            vault=NS(metadata=lambda:dict(revision=self.revision,configured=True),for_sector=lambda sector:"fixture"))
        self.requests=[]
        self.events=[]
        self.api=NS(create=self.create,retrieve=lambda session:self.remote,
                    events=NS(create=lambda session,**kw:self.events.append(kw["events"][0]["type"])))
        self.connect=self.enterContext(patch.object(cloud_agents,"connection",side_effect=self.connection))
        for module in (worker,cloud_browser):
            self.enterContext(patch.object(module,"time",NS(time=lambda:f.now)))
        with self.db() as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)

    def db(self):
        return store.database(self.f.path,write=True)

    def connection(self,*args,**kwargs):
        return nullcontext(NS(sessions=self.api))

    def create(self,**body):
        self.requests.append(body)
        self.remote=NS(id="session_1",status="in_progress",metadata=body["metadata"],required_actions=[],
            agent=NS(tools=[NS(type=t,store_id=t+"_1") for t in ("memory","history")]),
            spend_control=NS(limit=body["spend_control"]["limit"],consumed=0))
        return self.remote

    def configure(self,daily=100,**extra):
        with self.db() as db:
            rev=tasks.overview(db,self.f.now)["revision"]
        data=dict(revision=rev,daily=daily,**extra)
        if daily:
            data.update(model=self.model,key_revision=self.revision,confirm_spend=True)
        return worker.configure(self.service,data)

    def offer(self,actor):
        with self.db() as db:
            ctx={}
            tasks.attach(db,store.member(db,actor),self.f.now,ctx,{"properties":{},"required":[]})
            return ctx

    def stage(self,actor="rpc",cents=20,*,ctx=None,kind="review"):
        now=self.f.now
        if ctx is None:
            ctx=self.offer(actor)
        with self.db() as db:
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(actor,now,now+60)).lastrowid
            tasks.stage(db,store.member(db,actor),key,now,ctx,dict(TASK,cents=cents,kind=kind))
            return db.execute("SELECT id FROM org_sessions WHERE turn=?",(key,)).fetchone()[0]

    def overview(self):
        with self.db() as db:
            return tasks.overview(db,self.f.now)

    def tick(self,after=6):
        self.f.now+=after
        return worker.tick(self.service,clock=lambda:self.f.now)

    def overrun(self,amount):
        self.f.update("""UPDATE org_sessions SET state='completed',spent=?,peak_cents=?,started=? WHERE id=1""",
                      amount,amount,self.f.now)

    def test_only_explicit_current_grants_and_integer_caps(self):
        for invalid in (None,[],{"sales":0},{"engineering":-1},{"studio":1.2},{"marketing":"2"},
                        {"developers":True},{"community":101}):
            with self.subTest(caps=invalid),self.assertRaises(ValueError):
                self.configure(team_caps=invalid)
        with self.assertRaises(ValueError):
            self.configure(0,team_caps={"marketing":0})
        self.assertEqual(self.overview()["revision"],0)
        self.assertEqual(self.configure()["team_caps"],{})
        self.assertEqual(self.offer("rpc")["session_offer"]["remaining_cents"],100)
        self.assertEqual(self.configure(team_caps={"engineering":0})["revision"],2)
        self.assertFalse(self.offer("rpc"))
        self.assertEqual(self.offer("marketing")["session_offer"]["remaining_cents"],100)
        with self.db() as db:
            self.assertIn('"browser_and_sandbox_enabled":false',
                          cloud_voice._resources(db,store.member(db,"rpc"),self.f.now))
        with self.assertRaises(store.Conflict):
            worker.configure(self.service,dict(revision=1,daily=0))
        self.assertEqual(self.configure(0)["daily"],0)
        self.assertFalse(self.offer("marketing"))

    def test_legacy_plan_upgrade_is_idempotent_and_old_rows_remain_charged(self):
        self.configure()
        self.stage()
        with self.db() as db:
            db.execute("ALTER TABLE org_session_policy DROP COLUMN team_caps")
            self.assertEqual(tasks.overview(db,self.f.now)["team_caps"],{})
            tasks.install(db)
            tasks.install(db)
            self.assertEqual(tasks.policy(db)["revision"],1)
            self.assertEqual(tasks.reserved(db,self.f.now),20)
            db.execute("UPDATE org_session_policy SET team_caps='broken'")
        self.assertFalse(self.offer("marketing"))
        self.assertFalse(self.tick())
        self.assertFalse(self.requests)

    def test_offer_stage_and_global_limit_across_members(self):
        self.configure(team_caps={"engineering":35,"marketing":90,"studio":0})
        ctx=self.offer("operations")
        self.assertEqual(ctx["session_offer"]["remaining_cents"],35)
        self.stage()
        with self.assertRaises(store.Conflict):
            self.stage("operations",16,ctx=ctx)
        self.stage("operations",15)
        self.assertFalse(self.offer("protocol"))
        self.assertFalse(self.offer("coordinator"))
        self.assertEqual(self.offer("marketing")["session_offer"]["remaining_cents"],65)
        self.stage("marketing",65)
        self.assertFalse(self.offer("developers"))
        self.assertEqual(self.overview()["reserved"],100)

    def test_owner_stop_or_reapproval_cannot_reuse_an_old_offer(self):
        self.configure(team_caps={"engineering":20})
        first=self.offer("rpc")
        self.configure(team_caps={"engineering":10})
        with self.assertRaises(store.Conflict):
            self.stage(ctx=first)
        second=self.offer("rpc")
        self.f.stop()
        self.assertFalse(self.offer("marketing"))
        with self.assertRaises(store.Conflict):
            self.stage(cents=5,ctx=second)

    def test_changed_model_needs_new_managed_approval_at_offer_and_stage(self):
        self.configure()
        ctx=self.offer("rpc")
        old=self.model
        self.model=self.service.config.model=self.f.swarm.org_api_model="next-hosted"
        self.f.update("UPDATE org_api_start SET model=?",self.model)
        self.assertEqual(self.overview()["model"],old)
        self.assertFalse(self.offer("rpc"))
        with self.assertRaises(store.Conflict):
            self.stage(ctx=ctx)
        with self.db() as db:
            self.assertIn('"browser_and_sandbox_enabled":false',
                          cloud_voice._resources(db,store.member(db,"rpc"),self.f.now))
        self.assertFalse(self.tick())
        self.assertEqual((self.overview()["reserved"],self.requests),(0,[]))
        self.configure(0)
        self.assertEqual(self.configure()["model"],self.model)
        self.stage()
        self.assertEqual(self.f.one("SELECT model FROM org_sessions")[0],self.model)

    def test_pending_task_cost_and_helpers_match_for_chat_search_and_work(self):
        self.configure()
        self.stage()
        self.tick()
        self.f.ask("rpc","What did task #1 cost? Did anyone help?")
        self.assertTrue(self.f.tick(after=3,steer=dict(task_id=0,body="")))
        chat,=self.f.sent[-1]["my_tasks"]
        self.assertEqual((chat["reported_cents"],chat["helpers_used"]),(None,None))
        with self.db() as db:
            for state,spent,helpers in (("queued",None,0),("starting",0,0),("running",11,1),
                    ("unknown",8,0),("stopping",7,1),("unresolved",9,0),
                    ("completed",0,0),("completed",13,2),("failed",None,0)):
                with self.subTest(state=state,spent=spent):
                    db.execute("UPDATE org_sessions SET state=?,spent=?,helper_count=?",(state,spent,helpers))
                    expected=(spent,helpers) if state in ("completed","failed") else (None,None)
                    context=dict(messages=[dict(kind="message",sender="owner",body="Report on task #1.")])
                    tasks.recall(db,store.member(db,"coordinator"),self.f.now,context,org_lineage.Inputs())
                    local=cloud_session_api.tasks(db,store.member(db,"rpc"),"@tasks:1",org_lineage.Inputs(),self.f.now)
                    for card in (context["requested_tasks"][0],local["tasks"][0]):
                        self.assertEqual((card["reported_cents"],card["helpers_used"]),expected)
                    work,=tasks.cards(db,self.f.now)
                    self.assertEqual((work["spent"],work["helper_count"]),expected)

    def test_late_peak_survives_stop_restart_without_moving_the_answer_or_extending_on_echo(self):
        self.configure(40,team_caps={"engineering":20})
        self.stage()
        self.tick()
        f=self.f
        f.update("ALTER TABLE org_sessions DROP COLUMN peak_at") # Already running before upgrade.
        def suspended(session):
            self.api.retrieve=lambda sid:self.remote
            f.owner_action("stop")
            self.remote.status="failed"
            self.remote.spend_control.consumed=None
            self.assertTrue(self.tick(121))
            f.now+=15
            self.remote.spend_control.consumed=28
            return self.remote
        self.api.retrieve=suspended
        self.assertTrue(self.tick())
        receipt=f.now
        row=dict(f.one("SELECT * FROM org_sessions"))
        self.assertEqual((row["peak_cents"],row["spent"],row["peak_at"],row["updated"]),(28,None,receipt,receipt-15))
        self.assertEqual(self.overview()["reserved"],28)
        f.restart()
        self.assertFalse(self.offer("operations"))
        f.owner_action("start",budget=96,reserve=0,goal="Check an example.",staffing=False,concurrency=1)
        self.assertFalse(self.offer("operations"))
        f.now+=store.DAY-1
        for change,session,spent in (({},row["session"],28),({},row["session"],27),
                                    ({},"other",35),({"nonce":"wrong"},row["session"],40)):
            report=cloud_agents.Observation("completed",session=session,spent=spent,text="Superseded answer.")
            worker._record(f.swarm,dict(row,token="expired",**change),report,lambda:f.now)
        self.assertEqual(dict(f.one("SELECT * FROM org_sessions")),row)
        self.assertFalse(self.offer("operations"))
        self.assertEqual(self.offer("marketing")["session_offer"]["remaining_cents"],12)
        f.now+=1
        self.assertEqual(self.offer("operations")["session_offer"]["remaining_cents"],20)
        self.assertEqual((self.overview()["reserved"],len(self.requests)),(0,1))

    def test_member_move_and_retirement_at_three_boundaries(self):
        self.configure(team_caps={"marketing":0})
        ctx=self.offer("rpc")
        self.f.update("UPDATE org_members SET sector='marketing',parent_id='marketing' WHERE id='rpc'")
        with self.assertRaises(store.Conflict):
            self.stage(ctx=ctx)
        self.stage("operations")
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='operations'",self.f.now)
        self.assertFalse(self.tick())
        self.stage("auxpow")
        job=worker._claim(self.f.swarm,lambda:self.f.now)
        self.f.update("UPDATE org_members SET sector='marketing',parent_id='marketing' WHERE id='auxpow'")
        self.assertFalse(worker._begin(self.service,job,lambda:self.f.now))
        self.assertEqual(self.overview()["reserved"],0)
        self.assertFalse(self.requests)

    def test_team_overrun_stops_claim_and_other_team_can_dispatch(self):
        self.configure(team_caps={"engineering":40})
        self.stage()
        self.stage("operations")
        self.stage("marketing")
        self.overrun(25)
        self.assertFalse(self.tick())
        self.connect.assert_not_called()
        self.assertEqual(self.f.one("SELECT state FROM org_sessions WHERE id=2")[0],"limit")
        self.assertTrue(self.tick())
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.overview()["reserved"],45)

    def test_actual_send_rechecks_when_an_earlier_receipt_arrives(self):
        self.configure(team_caps={"engineering":40})
        self.stage()
        self.stage("operations")
        self.overrun(20)
        def opening(*args,**kwargs):
            self.overrun(21)
            return self.connection()
        self.connect.side_effect=opening
        self.assertTrue(self.tick())
        self.assertFalse(self.requests)
        self.assertEqual(self.f.one("SELECT state FROM org_sessions WHERE id=2")[0],"limit")
        self.assertEqual(self.overview()["reserved"],21)

    def test_key_rotation_between_preparation_and_dispatch(self):
        self.configure(team_caps={"engineering":20})
        self.stage()
        def rotate(*args,**kwargs):
            self.revision+=1
            return self.connection()
        self.connect.side_effect=rotate
        self.assertTrue(self.tick())
        self.assertFalse(self.requests)
        self.assertEqual(self.overview()["reserved"],0)

    def test_real_scheduler_preserves_original_team_model_usage_zero_and_expiry(self):
        self.configure(team_caps={"engineering":20})
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0",(self.f.now+3600))
        self.f.update("UPDATE org_minds SET next_at=0 WHERE id='rpc'")
        self.assertTrue(self.f.tick(task=TASK))
        self.assertEqual(self.f.sent[-1]["session_offer"]["remaining_cents"],20)
        self.assertTrue(self.tick())
        self.assertEqual(self.requests[0]["spend_control"],{"limit":20})
        provisional=self.overview()["teams"]["engineering"]
        self.assertEqual((provisional["reported"],provisional["unknown"]),(None,1))
        self.remote.status="failed"
        self.remote.usage=NS(input_tokens=100,output_tokens=0,input_tokens_details=NS(cached_tokens=9))
        self.tick()
        self.f.update("UPDATE org_members SET sector='marketing',parent_id='marketing' WHERE id='rpc'")
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='rpc'",self.f.now)
        self.configure(0)
        self.revision+=1
        self.service.config.model=self.model="next-model"
        report=self.configure(team_caps={"engineering":15})["teams"]
        self.assertEqual(report["marketing"]["reserved"],0)
        self.assertEqual(report["engineering"]["remaining"],0)
        model=report["engineering"]["models"]["test-hosted"]
        self.assertEqual((model["reported"],model["inputs"],model["outputs"],model["cached"]),(0,100,0,9))
        self.assertEqual(model["unknown"],0)
        self.f.now+=store.DAY-1
        self.assertEqual(self.overview()["reserved"],20)
        self.f.now+=1
        self.assertEqual(self.overview()["reserved"],0)

    def test_lost_creation_never_reposts_unresolved_stays_reserved(self):
        self.configure(team_caps={"engineering":20})
        self.stage()
        def lost(**body):
            self.requests.append(body)
            raise TimeoutError()
        self.api.create=lost
        self.tick()
        self.tick(store.DAY+3600)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.f.one("SELECT state FROM org_sessions")[0],"unresolved")
        self.f.now+=7*store.DAY
        row=self.overview()["teams"]["engineering"]
        self.assertEqual((row["reserved"],row["reported"],row["unknown"]),(20,None,1))
        self.assertFalse(self.offer("operations"))

    def test_overrun_followed_by_unknown_never_becomes_a_zero_cost(self):
        self.configure(team_caps={"engineering":40})
        self.stage()
        self.tick()
        self.remote.spend_control.consumed=46
        self.tick()
        self.remote.status="failed"
        self.remote.spend_control.consumed=None
        self.tick()
        row=self.overview()["teams"]["engineering"]
        self.assertEqual((row["reserved"],row["reported"],row["unknown"]),(46,None,1))
        self.assertFalse(self.offer("operations"))
        self.assertEqual(self.offer("marketing")["session_offer"]["remaining_cents"],54)

    def request_lookup(self):
        self.remote.status="requires_action"
        self.remote.required_actions=[NS(type="function_call",name="search_studio",turn_id="t1",call_id="c1",
                                         arguments={"query":"Engineering manager"})]

    def test_tool_can_run_within_exact_reservation_then_stops_at_remote_limit(self):
        self.configure(20,team_caps={"engineering":20})
        self.stage()
        self.tick()
        self.request_lookup()
        self.remote.spend_control.consumed=19
        self.tick()
        self.assertEqual(self.events,["agent.session.input.tool_result"])
        self.remote.spend_control.consumed=20
        self.tick()
        self.assertEqual(self.events[-1],"agent.session.input.cancel")
        self.assertEqual(len(self.events),2)
        self.assertEqual(self.overview()["reserved"],20)

    def test_lookup_finishing_at_deadline_never_reopens_the_turn(self):
        self.configure()
        self.stage()
        self.tick()
        self.request_lookup()
        def slow_search(*args):
            self.f.now+=1
            return {}
        with patch("studio.cloud_tools.search",side_effect=slow_search) as search:
            self.tick(tasks.QUICK_WINDOW-1)
            search.assert_called_once()
        self.assertEqual(self.events,["agent.session.input.cancel"])
        self.assertEqual(self.f.one("SELECT state FROM org_sessions")[0],"stopping")
        self.remote.status="idle"
        self.tick()
        self.assertEqual(self.f.one("SELECT state FROM org_sessions")[0],"cancelled")

    def test_direction_claimed_just_before_expiry_is_checked_again_before_send(self):
        self.configure()
        job=self.stage()
        self.tick()
        with self.db() as db:
            org_steering.queue(db,self.f.now,"owner",job,"Check the latest example.")
        claim=org_steering.claim
        def slow_claim(*args):
            direction=claim(*args)
            self.f.now+=1
            return direction
        with patch.object(org_steering,"claim",side_effect=slow_claim):
            self.tick(tasks.QUICK_WINDOW-1)
        self.assertFalse(self.events)
        self.assertEqual(self.f.one("SELECT state FROM org_steers")[0],"cancelled")
        self.tick(0)
        self.assertEqual(self.events,["agent.session.input.cancel"])

    def test_revoked_grant_while_get_in_progress_never_posts_tool_output(self):
        self.configure(team_caps={"engineering":20})
        self.stage()
        self.tick()
        self.request_lookup()
        def revoke(session):
            self.configure(0)
            return self.remote
        self.api.retrieve=revoke
        self.tick()
        self.assertEqual(self.events,["agent.session.input.cancel"])
        self.assertEqual(self.overview()["reserved"],20)

    def test_new_team_overrun_during_get_blocks_steer_and_later_offers(self):
        self.configure(team_caps={"engineering":40})
        self.stage()
        self.overrun(20)
        job=self.stage("operations")
        self.tick()
        with self.db() as db:
            org_steering.queue(db,self.f.now,"owner",job,"Compare both examples here.")
        def reconcile(session):
            self.overrun(21)
            return self.remote
        self.api.retrieve=reconcile
        self.tick()
        self.assertFalse(self.events)
        with self.db() as db:
            self.assertFalse(org_steering.active(db,self.f.now,"operations"))
        self.tick()
        self.assertEqual(self.events,["agent.session.input.cancel"])

    def site_request(self):
        self.configure(team_caps={"engineering":40})
        self.stage()
        self.overrun(20)
        job=self.stage("operations",kind="browser")
        self.tick()
        self.remote.status="requires_action"
        self.remote.required_actions=[NS(type="computer_use_approval_request",request_id="r1",turn_id="t1",
            request=NS(type="browser_origin_access",origin="https://example.invalid",reason="Check the example."))]
        self.tick()
        with self.db() as db:
            card=next(c for c in tasks.cards(db,self.f.now) if c["id"]==job)
            return dict(job=job,ticket=card["browser"]["ticket"],decision="approve")

    def test_browser_valid_within_reservation_approves_once(self):
        data=self.site_request()
        self.remote.spend_control.consumed=19
        self.assertTrue(cloud_browser.respond(self.service,data)["accepted"])
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.assertEqual(self.events,["agent.session.input.computer_use_approval_request_result"])

    def test_browser_observed_overrun_counts_before_the_worker_polls_again(self):
        data=self.site_request()
        self.remote.spend_control.consumed=24
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.assertEqual(self.overview()["reserved"],44)
        self.assertEqual(self.offer("marketing")["session_offer"]["remaining_cents"],56)
        self.assertFalse(self.events)
        self.tick(0)
        self.assertEqual(self.events,["agent.session.input.cancel"])

    def test_late_site_receipt_extends_only_the_cost_hold(self):
        data=self.site_request()
        def delayed(session):
            self.api.retrieve=lambda sid:self.remote
            self.remote.status="failed"
            self.remote.spend_control.consumed=5
            self.assertTrue(self.tick())
            self.f.now+=12
            self.remote.spend_control.consumed=25
            return self.remote
        self.api.retrieve=delayed
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        row=self.f.one("SELECT spent,peak_cents,updated,peak_at FROM org_sessions WHERE id=?",data["job"])
        self.assertEqual(tuple(row),(5,25,self.f.now-12,self.f.now))
        self.assertFalse(self.events)
        self.f.now+=store.DAY-1
        self.assertEqual(self.overview()["reserved"],25)
        self.f.now+=1
        self.assertEqual(self.overview()["reserved"],0)

    def test_browser_rechecks_team_after_site_validation(self):
        data=self.site_request()
        job=data["job"]
        self.remote.spend_control.consumed=15
        def reconcile(session):
            self.overrun(21)
            return self.remote
        self.api.retrieve=reconcile
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.assertFalse(self.events)
        with self.db() as db:
            self.assertNotIn("browser",next(c for c in tasks.cards(db,self.f.now) if c["id"]==job))

    def test_new_approval_while_creating_session_preserves_charge_and_stops(self):
        self.configure(team_caps={"engineering":20})
        self.stage()
        def approve(**body):
            self.configure(team_caps={"engineering":0})
            return self.create(**body)
        self.api.create=approve
        self.tick()
        self.tick()
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.events,["agent.session.input.cancel"])
        row=self.overview()["teams"]["engineering"]
        self.assertEqual((row["remaining"],row["reserved"],row["unknown"]),(0,20,1))

    def test_two_offers_contend_for_one_remaining_team_reservation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.configure(team_caps={"engineering":20})
        first=self.offer("rpc")
        second=self.offer("operations")
        with self.assertRaises(store.Conflict):
            self.stage("operations",ctx=first)
        ready=Barrier(2)
        def compete(actor,offer):
            ready.wait(5)
            try:
                self.stage(actor,ctx=offer)
                return True
            except store.Conflict:
                return False
        with ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(compete,"rpc",first),pool.submit(compete,"operations",second)]
            self.assertEqual(sum(f.result(10) for f in futures),1)
        self.assertEqual(self.overview()["reserved"],20)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_sessions")[0],1)

    def test_rotated_key_after_remote_lookup_prevents_tool_output(self):
        self.configure(team_caps={"engineering":20})
        self.stage()
        self.tick()
        self.request_lookup()
        def rotate(session):
            self.revision+=1
            return self.remote
        self.api.retrieve=rotate
        self.tick()
        self.assertEqual(self.events,["agent.session.input.cancel"])

    def test_global_overrun_before_dispatch_does_not_consume_another_team(self):
        self.configure(40,team_caps={"engineering":40,"marketing":20})
        self.stage()
        self.stage("marketing")
        self.overrun(21)
        self.assertFalse(self.tick())
        self.connect.assert_not_called()
        report=self.overview()
        self.assertEqual((report["reserved"],report["teams"]["marketing"]["remaining"]),(21,19))
        self.assertEqual(report["teams"]["engineering"]["reported"],21)

    def test_cold_restart_keeps_team_reservation_and_unconfirmed_terminal_zero_separate(self):
        self.configure(40,team_caps={"engineering":20})
        self.stage()
        self.tick()
        self.remote.status="failed"
        self.remote.spend_control.consumed=None
        self.tick()
        self.f.restart()
        self.assertFalse(self.offer("operations"))
        report=self.overview()["teams"]["engineering"]
        self.assertEqual((report["reserved"],report["reported"],report["unknown"]),(20,None,1))
        self.assertEqual(self.offer("developers")["session_offer"]["remaining_cents"],20)
