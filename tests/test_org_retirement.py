"""Retirement is a local revocation. Already authorized work must still settle."""
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace as N
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_agents, cloud_sessions, cloud_voice
from studio import org_sessions as jobs, org_store as store
from tests import test_org_runtime as scripted
from tests.hosted_fixture import authorize


class Retirement(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service=N(config=N(model=f.swarm.org_api_model,deployment="offline"),
            vault=N(metadata=lambda:dict(configured=True,revision=1),for_sector=lambda _:"fixture"))
        self.attach()
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0",(f.now+7200,))
            jobs.configure(db,f.now,dict(revision=0,daily=100,key_revision=1,model=f.swarm.org_api_model,
                           confirm_spend=True),model=f.swarm.org_api_model,key_revision=1)
        self.plans=[]
        self.events=[]
        self.api=N(create=self.create,retrieve=lambda *a,**kw:self.remote,
                   events=N(create=lambda *a,**kw:self.events.extend(kw["events"])))

    def attach(self):
        f=self.f
        f.swarm.org_cloud_engineering=True
        f.swarm.org_parallelism=4
        f.swarm.org_shutdown=Event()
        authorize(f.swarm,f.now,f.request)
        self.service.swarm=f.swarm

    def request(self,actor="rpc"):
        f=self.f
        f.ask(actor,"Have one helper check the example.")
        self.assertTrue(f.tick(after=10,task=dict(title="Check release",brief="Check the example.",
                             helpers=1,cents=25,kind="review",verify="",targets=[])))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        self.assertEqual(self.job()["state"],"queued")

    def retire(self,replace=True):
        from tests.test_org_management import decide, proposal
        # A manager cannot remove a report without an answered, read check-in a day earlier.
        with store.database(self.f.path,write=True) as db:
            now=self.f.now
            lead="engineering-team"
            check=store.event(db,now-store.DAY-60,lead,"coach","Check-in","Any questions?",peer="rpc")
            store.event(db,now-store.DAY-30,"rpc","handoff","Re: Check-in","None.",peer=lead,reply_to=check)
            decide(db,lead,proposal("replace" if replace else "retire","rpc"),now)
            if replace:
                return db.execute("""SELECT id FROM org_members WHERE active AND parent_id=?
                           AND role=(SELECT role FROM org_members WHERE id='rpc')""",(lead,)).fetchone()[0]

    def job(self):
        return self.f.one("SELECT * FROM org_sessions ORDER BY id DESC LIMIT 1")

    def totals(self):
        with store.database(self.f.path) as db:
            return jobs.overview(db,self.f.now)

    def create(self,**kw):
        self.plans.append(kw)
        suffix=str(len(self.plans))
        self.remote=N(id="sess_"+suffix,status="in_progress",metadata=kw["metadata"],
            spend_control=N(limit=25,consumed=3),
            agent=N(tools=[N(type=n,store_id=n+suffix) for n in ("memory","history")]))
        return self.remote

    def tick(self,after=0):
        self.f.now+=after
        notes=N(list=lambda *a,**kw:N(data=[],has_more=False))
        client=N(sessions=self.api,memory_stores=N(notes=notes))
        with patch.object(cloud_agents,"connection",return_value=nullcontext(client)):
            return cloud_sessions.tick(self.service,lambda:self.f.now)

    def test_queued_and_claimed_before_authorization(self):
        self.request()
        claim=cloud_sessions._claim(self.f.swarm,lambda:self.f.now)
        self.assertTrue(claim["token"])
        self.assertFalse(self.retire(replace=False))
        self.assertFalse(cloud_sessions._begin(self.service,claim,lambda:self.f.now))
        self.assertFalse(self.tick(200))
        self.assertEqual(self.plans,[])
        self.assertEqual(self.job()["state"],"cancelled")
        self.assertEqual(self.totals()["reserved"],0)

    def test_helper_cancel_after_restart_settles_only_on_receipt(self):
        self.request()
        self.assertTrue(self.tick())
        self.assertTrue(self.plans[0]["agent"]["multi_agent"])
        self.f.update("UPDATE org_sessions SET due=?",self.f.now+180)
        self.retire()
        self.assertEqual((self.job()["cancel"],self.job()["due"]),(1,self.f.now))
        self.f.restart()
        self.attach()
        self.assertTrue(self.tick())
        self.assertEqual(self.events,[dict(type="agent.session.input.cancel")])
        self.assertEqual(self.totals()["active"],2)
        self.assertEqual(self.totals()["reserved"],25)
        self.assertEqual(self.totals()["teams"]["engineering"]["unknown"],1)
        self.remote.status="idle"
        self.remote.spend_control.consumed=9
        self.assertTrue(self.tick(6))
        self.assertEqual((self.job()["state"],self.job()["answer"],self.job()["note"]),("cancelled","",None))
        self.assertEqual(self.totals()["active"],0)
        self.assertEqual(self.totals()["teams"]["engineering"]["reported"],9)
        self.assertEqual((len(self.plans),len(self.events)),(1,1))

    def test_retired_during_lookup_no_duplicate_lease_or_late_result(self):
        self.request()
        self.tick()
        self.f.now+=6
        lease=cloud_sessions._claim(self.f.swarm,lambda:self.f.now)
        self.retire()
        self.assertEqual(self.job()["token"],lease["token"])
        self.assertFalse(self.tick())
        self.assertIsNone(cloud_sessions._lookup(self.f.swarm,lease,lambda:self.f.now,
                                                [("turn","call","private project")]))
        report=cloud_agents.Observation("completed",self.remote.id,"A late answer.",spent=9,
                                         memory="memory1",history="history1")
        cloud_sessions._record(self.f.swarm,lease,report,lambda:self.f.now)
        self.assertEqual((self.job()["state"],self.job()["answer"],self.job()["note"]),("cancelled","",None))
        self.assertEqual(self.job()["spent"],9)

    def test_retired_during_creation_cancels_known_session(self):
        self.request()
        def create(**kw):
            self.retire()
            return self.create(**kw)
        self.api.create=create
        self.assertTrue(self.tick())
        self.assertEqual(self.job()["session"],self.remote.id)
        self.assertTrue(self.tick())
        self.assertEqual((len(self.plans),len(self.events)),(1,1))

    def check_voice(self,meeting):
        ticket="A"*25
        with patch("time.time",side_effect=lambda:self.f.now):
            cloud_voice.reserve(self.service,"rpc",ticket,room="room" if meeting else "")
            cloud_voice.mark_live(self.service,ticket,"ls_test")
            self.f.now+=12
            self.retire()
            with self.assertRaises(ValueError):
                cloud_voice.reserve(self.service,"rpc","B"*25)
            response=cloud_voice.process(self.service,ticket,dict(seconds=12,lines=[{"text":"Later words"}],
                tools=[dict(name="remember_next",arguments={"thought":"orphaned thought"})]),
                meeting=meeting,terminal=True)
            self.assertEqual(response,dict(saved=0,events=[],leaving=True))
            row=self.f.one("SELECT * FROM org_calls WHERE ticket=?",ticket)
            self.assertEqual((row["expires"],row["live_seconds"]),(self.f.now,12))

    def test_studio_call_can_only_settle(self):
        self.check_voice(False)

    def test_meeting_can_only_settle(self):
        self.check_voice(True)

    def test_replacement_inherits_neither_history_nor_reputation(self):
        from studio import org_chat, org_growth
        f=self.f
        self.request()
        self.tick()
        def listing(rows):
            return N(list=lambda *a,**kw:N(data=rows,has_more=False))
        def history(api,key,text,helper=None):
            api.turns=listing([N(id=key,session_id=self.remote.id,subagent_id=helper,status="completed",created_at=1)])
            api.items=listing([N(id=key,type="message",turn_id=key,role="assistant",
                                 phase="final_answer",status="completed",output_text=text)])
        answer="The original member's private task result."
        history(self.api,"root",answer)
        self.api.subagents=listing([N(id="guest",session_id=self.remote.id)])
        history(self.api.subagents,"child","An independent observation.","guest")
        self.remote.status="idle"
        self.remote.spend_control.consumed=9
        self.assertTrue(self.tick(6))
        job=self.job()
        self.assertEqual((job["state"],job["helper_count"],job["turn_count"]),("completed",1,2))
        self.assertEqual(job["answer"],answer)
        self.assertTrue(job["note"])
        dm="This is a private owner message for the original member."
        private="An old member's private lesson."
        f.owner_action("message",member_id="rpc",body=dm)
        with store.database(f.path,write=True) as db:
            old=store.member(db,"rpc")
            store.remember(db,f.now,"rpc","personal",old,"lesson","Experiment",private,"Self review")
            org_growth._record(db,f.now,"rpc","accepted","fixture","Verified result","Observed.")
        successor=self.retire()
        f.restart()
        self.attach()
        with store.database(f.path) as db:
            new=store.member(db,successor)
            self.assertNotEqual(old["id"],new["id"])
            self.assertNotEqual(old["name"],new["name"])
            self.assertEqual((new["role"],new["turns"],new["focus"]),(old["role"],0,""))
            self.assertFalse(store.member(db,"rpc",active=False)["active"])
            self.assertIn(dm,[i["body"] for i in org_chat.history(db,f.now,"dm:rpc")["items"]])
            self.assertFalse(org_chat.history(db,f.now,"dm:"+successor)["items"])
            for table,column in (("org_notes","member_id"),("org_milestones","member_id"),("org_member_stores","actor")):
                counts=dict(db.execute(f"SELECT {column},count(*) FROM {table} GROUP BY {column}"))
                self.assertGreater(counts["rpc"],0)
                self.assertNotIn(successor,counts)
        with self.assertRaises(ValueError):
            f.owner_action("message",member_id="rpc",body="One more request.")
        self.assertFalse(self.tick(180))
        self.assertEqual((self.job()["state"],self.job()["answer"],self.job()["spent"]),("completed",answer,9))
        self.assertFalse(self.events)
        self.request(successor)
        self.assertTrue(self.tick())
        self.assertEqual(len(self.plans),2)
        for payload in (f.sent[-1],self.plans[-1]):
            for absent in (answer,dm,private,"memory1","history1"):
                self.assertNotIn(absent,str(payload))
        self.assertEqual(self.job()["actor"],successor)
        self.assertEqual(self.job()["session"],"sess_2")

    def test_unclaimed_compute_and_background_work(self):
        from studio import cloud_background, org_coding, org_compute, org_fleet
        now=self.f.now
        with store.database(self.f.path,write=True) as db:
            org_fleet.sample(db,"fixture",1,"Fixture CPU",now,{},offer=True)
            who=store.member(db,"rpc")
            ctx={}
            org_compute.attach(db,who,now,ctx,dict(properties={},required=[]))
            org_compute.stage(db,who,99,now,ctx,dict(action="cpu",job=0,purpose="Public sample",program="print(4)"))
            self.assertEqual(db.execute("SELECT state FROM org_compute").fetchone()[0],"queued")
            case=org_coding._new_case(db,now,{"request_id":"demo"},"Check a demo.","engineering-team")
            db.execute("INSERT INTO org_repositories VALUES ('demo','','','base','main',0,'pin','')")
            ident=db.execute("""INSERT INTO org_coding(case_id,revision,lead,engineer_id,epoch,repo,registration,
                base,target,branch,description,submit_pr,request_id,status,detail,updated_at)
                VALUES(?,1,'engineering-team','rpc',1,'demo','pin','base','main','test','Issue',0,'demo','working','',?)""",
                (case["id"],now)).lastrowid
            self.assertTrue(org_coding.applicable(db,org_coding._latest(db,case["id"])))
            epoch=store.settings(db)["epoch"]
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                 VALUES('rpc',?,?,?,'fixture','working')""",(epoch,now,now+300)).lastrowid
            db.execute("UPDATE org_coding SET turn_id=?,lease='lease',deadline=?,epoch=? WHERE id=?",
                       (turn,now+300,epoch,ident))
            cloud_background.enable(db,ident)
            db.execute("""INSERT INTO org_response_steps(turn,job,attempt,ordinal,digest,spec,route_revision,
                deadline,due,status,remote) VALUES(?,?,0,1,'digest','{}',1,?,?,'poll','resp_demo')""",
                (turn,ident,now+300,now+180))
            step=db.execute("SELECT * FROM org_response_steps").fetchone()
            self.assertTrue(cloud_background._live(db,step,now))
        self.retire()
        self.assertEqual(self.f.one("SELECT state FROM org_compute")[0],"cancelled")
        self.assertEqual(self.f.one("SELECT status FROM org_coding")[0],"stale")
        self.assertEqual(self.f.one("SELECT due FROM org_response_steps")[0],now)
        step,_,cancel=cloud_background._claim(self.service,lambda:now)
        self.assertTrue(cancel)
        self.assertEqual(step["remote"],"resp_demo")

    def test_unknown_session_reconciles_by_original_nonce_once(self):
        self.request()
        def lose_receipt(**kw):
            self.create(**kw)
            raise TimeoutError
        self.api.create=lose_receipt
        self.assertTrue(self.tick())
        self.assertEqual(self.job()["state"],"unknown")
        self.assertFalse(self.job()["session"])
        self.retire()
        found=[]
        def lookup(metadata,limit):
            self.assertEqual(metadata,self.remote.metadata)
            return N(data=found,has_more=False)
        self.api.list=lookup
        self.assertTrue(self.tick())
        self.assertEqual(self.job()["state"],"unknown")
        self.assertEqual(self.totals()["active"],2)
        self.assertEqual(self.totals()["reserved"],25)
        self.assertFalse(self.events)
        found.append(self.remote)
        self.assertTrue(self.tick(61))
        self.assertEqual(self.job()["state"],"stopping")
        self.assertEqual((len(self.plans),len(self.events)),(1,1))

    def test_manager_retires_before_claim(self):
        self.request()
        self.retire(replace=False)
        self.assertEqual(self.job()["state"],"cancelled")
        self.assertFalse(self.tick(6))
        self.assertFalse(self.plans)
        self.assertEqual(self.totals()["reserved"],0)

    def test_voluntary_departure_of_simulated_reader(self):
        from tests.test_org_management import decide, proposal
        with store.database(self.f.path,write=True) as db:
            actor="rpc"
            manager=store.member(db,actor)["parent_id"]
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(actor,))
            db.execute("""INSERT INTO org_reactions(member_id,created_at,outcome,previous,result)
                          VALUES(?,?,'passed','','{}')""",(actor,self.f.now))
            decide(db,manager,proposal("retire",actor),self.f.now)
            self.assertFalse(store.member(db,actor,active=False)["active"])
        with self.assertRaises(ValueError):
            self.f.owner_action("message",member_id=actor,body="Any further comments?")

    def test_authorized_ordinary_response_is_billed_and_ignored(self):
        f=self.f
        f.ask("rpc")
        f.tick(after=10,during=self.retire,memory="Late private memory.",report="Late response.",
               task=dict(kind="",title="",brief="",helpers=0,cents=0,verify="",targets=[]))
        row=f.one("SELECT * FROM org_turns WHERE member_id='rpc'")
        self.assertEqual((row["status"],row["charged"]),("interrupted",1))
        self.assertGreater(row["input_tokens"],0)
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body LIKE '%Late private memory.%'"))
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE body LIKE '%Late response.%'"))
