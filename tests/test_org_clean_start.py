"""Cold workspace replacement with synthetic SQLite snapshots only."""
from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace
import unittest

from studio import agent_connector, cloud_calendar, cloud_usage, org_arrivals, org_attendance, org_candidates
from studio import org_clean_start as clean, org_compute, org_correspondence, org_dispatch
from studio import org_expenses, org_fleet, org_formation, org_grants, org_pods, org_runtime, org_sessions
from studio import org_learning, org_spoken, org_steering, org_store as store, pg_workspace


NOW = 1_800_000_000
OLD = "discarded-demonstration-material"


class CleanStart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = pg_workspace._bootstrap(None)

    def open(self, data):
        db = store.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(data)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def setUp(self):
        self.old = self.open(self.seed)
        self.old.execute("""UPDATE org_control SET goal='Build useful services',budget=55,
            reserve=4,version=9,epoch=8,testnet=1,issue=?,failures=3,next_at=42""", (OLD,))

    def fresh(self):
        before = self.old.serialize()
        self.old.execute("PRAGMA query_only=ON")
        data = clean.build(self.old, NOW)
        self.assertEqual(before, self.old.serialize())
        self.assertNotIn(OLD.encode(), data)
        db = self.open(data)
        self.assertEqual("ok", db.execute("PRAGMA integrity_check").fetchone()[0])
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        return db

    def turn(self, key, age=10, actor="coordinator"):
        when = NOW-age
        self.old.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
            sent_at,finished_at,input_tokens,output_tokens,result,charged)
            VALUES(?,?,8,?,?,'model','completed',?,?,16,4,?,1)""",
            (key,actor,when,when+100,when,when+1,OLD))

    def task(self, key, state="completed", *, age=100, cents=1100):
        org_sessions.install(self.old)
        self.old.execute("""UPDATE org_session_policy SET daily=2000,model='model',key_revision=13,
            revision=2,team_caps='{"studio":1600}'""")
        self.turn(key, age)
        self.old.execute("""INSERT INTO org_sessions(id,turn,actor,sector,model,nonce,epoch,revision,
            title,kind,brief,helpers,cents,created,updated,state,event_id,session,started,answer,verify,
            inputs,outputs,cached,spent,peak_cents)
            VALUES(?,?,'coordinator','studio','model',?,8,2,?,'review',?,1,?,?,?,?,71,?,?,?,?,10,7,2,7,7)""",
            (key,key,"once"+str(key),OLD,OLD,cents,NOW-age,NOW-age,state,"session"+str(key),NOW-age,OLD,OLD))

    def held(self):
        before = self.old.serialize()
        for fn in (clean.check, clean.build):
            with self.assertRaises(store.Conflict) as error:
                fn(self.old, NOW)
            self.assertNotIn(OLD, str(error.exception))
        self.assertEqual(before, self.old.serialize())

    def test_settings_and_no_previous_team_output(self):
        db = self.old
        db.execute("INSERT INTO org_decision_policy VALUES(1,0,4)")
        db.execute("UPDATE org_minds SET focus=?,outlook=?,turns=22", (OLD,OLD))
        db.execute("INSERT INTO org_receipts VALUES('old-request','old-digest',?,1)", (OLD,))
        db.execute(org_candidates._TABLE)
        db.execute("""INSERT INTO org_candidates(binding,intended_role,qualifications,submitted)
            VALUES('test-applicant','research',?,1)""",(OLD,))
        key = store.event(db,NOW-2,"owner","message","Private message",OLD,peer="coordinator",notify=True)
        note = store.remember(db,NOW-2,"owner","personal",store.member(db,"coordinator"),
                              "note","Remember this",OLD,"Owner message")
        db.execute("""INSERT INTO org_work(member_id,version,created_at,kind,title,body,sources)
                      VALUES('engineering',1,1,'brief','Title',?,'[]')""",(OLD,))
        db.execute("INSERT INTO org_chat_groups(title,creator,created_at) VALUES(?,'owner',1)",(OLD,))
        new = self.fresh()
        for k in ("goal","budget","reserve","testnet","staffing","version","epoch"):
            self.assertEqual(store.settings(db)[k],store.settings(new)[k])
        self.assertFalse(store.settings(new)["enabled"])
        self.assertEqual((0,4), tuple(new.execute("SELECT enabled,revision FROM org_decision_policy").fetchone()))
        self.assertEqual(42,new.execute("SELECT count(*) FROM org_minds WHERE turns=0 AND focus=''").fetchone()[0])
        for table in ("org_notes","org_work","org_chat_groups","org_chat_log","org_events"):
            self.assertFalse(new.execute(f"SELECT 1 FROM {table}").fetchone())
        self.assertFalse(new.execute("SELECT 1 FROM org_candidates").fetchone())
        self.assertGreater(org_candidates.submit(new,NOW,binding="a"*32,intended_role="Research",
                                               qualifications="Systems engineer"),1)
        self.assertIsNone(org_candidates.status(new,1))
        self.assertEqual(("", "{}"),tuple(new.execute("SELECT digest,response FROM org_receipts").fetchone()))
        self.assertGreater(store.event(new,NOW,"owner","message","Fresh",peer="coordinator"),key)
        self.assertGreater(store.remember(new,NOW,"owner","personal",store.member(new,"coordinator"),
                                        "note","Fresh","New work","Owner message"),note)
        self.assertGreater(new.execute("""INSERT INTO org_chat_groups(title,creator,created_at)
                                         VALUES('Fresh','owner',2)""").lastrowid,1)

    def test_real_roster_and_application_stamp_survive_placement(self):
        db = self.old
        successor = store.retire(db,NOW-80,store.member(db,"auxpow"),OLD,True)
        reader = store.hire(db,NOW-70,store.member(db,"marketing"),"staff",role="Test reader")
        db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(reader,))
        org_arrivals.install(db)
        db.execute("CREATE TABLE org_assembly(batch TEXT PRIMARY KEY,version INTEGER,turn INTEGER)")
        db.execute("INSERT INTO org_assembly VALUES('launch',10,1)")
        self.turn(1)
        people = list(db.execute("""SELECT id,name,personality,interests,created_at FROM org_members
                    WHERE active AND id NOT IN (SELECT member_id FROM org_reading) ORDER BY id"""))
        self.assertEqual(42,len(people))
        for idx, (actor,name,*_) in enumerate(people,1):
            db.execute("""INSERT INTO org_arrivals(batch,sponsor,identity,public_key,name,role,region,
                 qualifications,introduction,state,reference,invite_hash,expires)
                 VALUES('launch',?,?,?,?,'Designer','Global','Editorial','Hello','submitted',?,'fake',?)""",
                 (actor,f"{idx:032x}",f"{idx:064x}",name,str(idx),NOW+1))
        db.execute("INSERT INTO org_arrival_receipts VALUES(1,'apply','sample','sig','{}')")
        packet = org_formation.packet(db,"launch",NOW)
        choices = [r["application"] for r in packet["applications"]]
        self.assertEqual(41,len(choices))
        plan = dict(placements=[dict(application=k,rank="manager" if n<4 else "staff",sector="studio",
                                     manager="founder" if n<4 else choices[n%4],role="Fresh role")
                                for n,k in enumerate(choices)])
        new = self.fresh()
        self.assertEqual(packet,org_formation.packet(new,"launch",NOW))
        self.assertEqual(db.execute("SELECT signer FROM org_arrival_signer").fetchone()[0],
                         new.execute("SELECT signer FROM org_arrival_signer").fetchone()[0])
        self.assertTrue(new.execute("SELECT 1 FROM org_arrival_receipts").fetchone())
        self.assertTrue(new.execute("SELECT 1 FROM sqlite_master WHERE name='org_arrival_active'").fetchone())
        self.assertEqual(1,new.execute("SELECT turn FROM org_assembly").fetchone()[0])
        new.execute("BEGIN")
        outcome = org_formation.apply(new,"launch",NOW,plan)
        new.commit()
        self.assertEqual(42,outcome["placed"])
        self.assertFalse(store.member(new,reader,active=False)["active"])
        self.assertEqual(people,list(new.execute("""SELECT id,name,personality,interests,created_at
                                                    FROM org_members WHERE active ORDER BY id""")))
        self.assertEqual("Fresh role",store.member(new,successor)["role"])
        self.assertFalse(store.member(new,"auxpow",active=False)["active"])
        self.assertEqual(1,org_runtime.allowance(new,NOW)["calls"])

    def test_settings_are_bound_to_the_original_identity(self):
        db = self.old
        org_pods.configure(db,"engineering",revision=0,voice="ash",recall=3)
        org_pods.configure(db,"auxpow",revision=0,voice="cedar",recall=3)
        successor = store.retire(db,NOW-10,store.member(db,"auxpow"),OLD,True)
        db.execute("INSERT INTO org_mail_pool VALUES('agentmail',7,1,0)")
        for actor,channel in (("engineering","email"),("auxpow","email"),("engineering","x")):
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,
                          checked_at,cursor,lease,deadline) VALUES(?,?,?,?,?,?,1,89,'old-lease',60)""",
                       (actor,channel,"agentmail" if channel=="email" else channel,actor,
                        actor+"@example.org" if channel=="email" else "TestHandle",channel))
        db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                     VALUES('protocol','email','agentmail','pending','pending@example.org','agentmail')""")
        db.execute("""INSERT INTO org_notifications(member_id,channel,source,at,received_at,
            sender,title,body,url,redacted,calendar) VALUES('engineering','email','last',89,89,
            'sender@example.org','Private note',?,'',0,0)""", (OLD,))
        db.execute("CREATE TABLE org_calendar_poll(id INTEGER PRIMARY KEY,generation INTEGER)")
        db.execute("INSERT INTO org_calendar_poll VALUES(1,35)")
        new = self.fresh()
        self.assertEqual(org_pods.settings(db,"engineering"),org_pods.settings(new,"engineering"))
        self.assertEqual(0,org_pods.settings(new,successor).revision)
        self.assertEqual({"engineering":"engineering@example.org"},cloud_calendar.contacts(new))
        self.assertEqual((89,None),tuple(new.execute("SELECT cursor,lease FROM org_accounts WHERE channel='x'").fetchone()))
        self.assertEqual(90,new.execute("SELECT cursor FROM org_accounts WHERE channel='email'").fetchone()[0])
        self.assertFalse(new.execute("SELECT 1 FROM org_notifications").fetchone())
        self.assertEqual(2,new.execute("SELECT count(*) FROM org_accounts").fetchone()[0])
        self.assertEqual(36,new.execute("SELECT generation FROM org_calendar_poll").fetchone()[0])

    def test_operator_inventory_stays_sealed_under_the_original_identity(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from studio import org_private_records,org_personal
        actor="engineering"
        binding=("example","fixture")
        key=AESGCM.generate_key(bit_length=256)
        def reopen():
            return org_private_records.Records(AESGCM(key),namespace="fixture-workspace",
                adapters={(actor,*binding):lambda value:value==b"synthetic-value"})
        prior=reopen()
        prior.put_note(self.old,actor,"note",0,"Display preferences","Use a larger font.")
        prior.put_credential(self.old,actor,"adapter",0,"Test service",binding,b"synthetic-value")
        prior.put_note(self.old,actor,"other",0,"Former preference","No longer relevant.")
        prior.forget(self.old,actor,"other",1)
        self.old.execute(org_personal.SCHEMA)
        self.old.execute("""INSERT INTO org_personal_accounts(member_id,revision,channel,label,identifier)
            VALUES(?,1,'reddit','Forum','Example_45')""",(actor,))
        new=self.fresh()
        for table in ("org_private_index","org_private_records","org_personal_accounts"):
            self.assertEqual(self.old.execute(f"SELECT * FROM {table}").fetchall(),
                             new.execute(f"SELECT * FROM {table}").fetchall())
        current=reopen()
        self.assertTrue(current.use_credential(new,actor,"adapter",1,binding))
        self.assertEqual(current.read_note(new,actor,"note",1),"Use a larger font.")
        self.assertFalse(current.list(new,"marketing"))
        new.execute("BEGIN")
        with self.assertRaises(store.Conflict):
            current.put_note(new,actor,"other",0,"Former preference","Stale request.")
        new.rollback()

    def test_managed_limits_withdrawn_sources_and_delayed_peak(self):
        self.task(1)
        self.task(2,"unresolved",age=100000,cents=100)
        self.task(3,age=100000,cents=300)
        db = self.old
        db.execute("INSERT INTO org_member_stores VALUES('coordinator',?,'history',1)", (OLD,))
        org_expenses.bind(db,NOW-1,"turn:1","ordinary","coordinator")
        org_expenses.settle(db,NOW-1,"turn:1",100)
        new = self.fresh()
        self.assertEqual(org_runtime.allowance(db,NOW),org_runtime.allowance(new,NOW))
        self.assertEqual(org_sessions.overview(db,NOW),org_sessions.overview(new,NOW))
        self.assertEqual(1200,org_sessions.reserved(new,NOW))
        self.assertEqual(400,org_sessions.remaining(new,NOW,org_sessions.policy(new),"studio"))
        self.assertFalse(org_expenses.settle(new,NOW,"turn:1",100))
        self.assertFalse(org_sessions.cards(new,NOW))
        self.assertFalse(org_sessions.for_call(new,store.member(new,"coordinator"),NOW,"Task #1"))
        self.assertEqual({},org_steering.receipts(new,[1]))
        self.assertFalse(new.execute("SELECT 1 FROM org_member_stores").fetchone())
        org_sessions.record_peak(new,NOW,dict(id=3,nonce="once3"),"session3",450)
        self.assertEqual(1650,org_sessions.reserved(new,NOW))
        self.assertEqual(100,org_sessions.reserved(new,NOW+86400))

    def test_voice_accounting_preserves_missing_usage_but_never_transcripts(self):
        db = self.old
        org_attendance._install(db)
        db.execute("""INSERT INTO org_calls(id,ticket,actor,channel,sector,start,expires,status,revision,
                 remote,deployment,room,live_seconds,usage_final) VALUES
                 (1,'ticket','engineering','Meet','engineering',1,100,'live',1,'remote','local','room',80,0)""")
        db.execute("INSERT INTO org_voice_usage VALUES(1,'response',3,4,1)")
        db.execute("INSERT INTO org_voice_tools(call,request,digest,result) VALUES(1,'request','digest',?)",(OLD,))
        db.execute("""INSERT INTO org_attendance(actor,room,binding,expires,cleanup_until,checked,state,
                     after_event,ticket,stay_out) VALUES('engineering','room','link',?,?,?,'held',0,'ticket',1)""",
                   (NOW+60,NOW+120,NOW-1))
        new = self.fresh()
        self.assertEqual(("interrupted",80,0),tuple(new.execute(
            "SELECT status,live_seconds,usage_final FROM org_calls").fetchone()))
        self.assertEqual(1,new.execute("SELECT stay_out FROM org_attendance").fetchone()[0])
        self.assertFalse(new.execute("SELECT 1 FROM org_voice_tools").fetchone())
        self.assertEqual((3,4,1),tuple(new.execute("SELECT inputs,outputs,cached FROM org_voice_usage").fetchone()))
        self.assertTrue(new.execute("SELECT 1 FROM org_cost_usage WHERE usage_ref='voice:1'").fetchone())

    def test_stale_paid_attempt_keeps_resume_and_limit(self):
        self.turn(5,200)
        self.old.execute("UPDATE org_turns SET status='expired',finished_at=NULL,input_tokens=NULL")
        org_dispatch.install(self.old)
        org_dispatch.bind(self.old,"coordinator",5)
        new = self.fresh()
        self.assertEqual({"coordinator"},org_dispatch.blocked(new))
        self.assertEqual(1,org_runtime.allowance(new,NOW)["awaiting"])
        self.assertEqual(5,org_dispatch.held(new,NOW)[0]["turn_id"])
        usage = cloud_usage.Usage((16,4),dict(cached_tokens=2),cost_micros=51)
        for _ in range(2):
            cloud_usage.record(new,5,usage,now=NOW+2,late=True)
        self.assertEqual(0,org_runtime.allowance(new,NOW+3)["awaiting"])
        self.assertEqual(1,org_runtime.allowance(new,NOW+3)["calls"])
        self.assertEqual([(51,)],list(map(tuple,new.execute("SELECT cost_micros FROM org_cost_receipts"))))
        self.assertEqual({"coordinator"},org_dispatch.blocked(new))

    def test_compute_limits_and_old_observations(self):
        db = self.old
        org_fleet.sample(db,"test-server",2,"Test server",NOW-5,dict(),offer=True)
        probe = org_fleet.begin_probe(db,"test-server",2)
        db.execute("UPDATE org_compute_policy SET runpod_key=7,runpod_limit='19.00'")
        db.execute("""INSERT INTO org_compute(id,actor,created,device,purpose,program,fingerprint,
                  state,worker,started,finished,output) VALUES(49,'engineering',1,'gpu',?,?,
                  'digest','completed','old',1,2,?)""",(OLD,OLD,OLD))
        db.execute("""INSERT INTO org_rentals(job,provider,amount,currency,started,until,state) VALUES
                    (49,'runpod','4.59','usd',?,?,'released')""",(NOW-210,NOW-110))
        new = self.fresh()
        self.assertFalse(org_fleet.current_probe(new,"test-server",2,probe))
        self.assertFalse(org_fleet.inventory(new,NOW)[0]["available"])
        summary = org_compute.overview(new,NOW)
        self.assertEqual(("19.00","4.59",0,[]),
            (summary["runpod_limit"],summary["leases"][0]["amount"],summary["hosts"],summary["jobs"]))
        self.assertFalse(org_compute.evidence(new,49))
        org_fleet.sample(new,"test-server",2,"Test server",NOW+2,dict(),offer=True)
        self.assertTrue(org_fleet.inventory(new,NOW+3)[0]["available"])

    def test_boundary_rechecks_and_pending_correspondence(self):
        db = self.old
        org_correspondence.install(db)
        org_grants.install(db)
        clean.check(db,NOW)
        db.execute("""INSERT INTO org_mail_outbox(actor,action,origin,pair,thread,invitation,choice,
                subject,body,proof,epoch,deployment,claim,max_micros,created,deadline,status)
                VALUES('coordinator','email_reply','source','pair','thread','','',?,?, 'proof',8,
                        'local',1,1,1,98,'queued')""",(OLD,OLD))
        for status in ("queued","checking","sending","unknown"):
            with self.subTest(status=status):
                db.execute("UPDATE org_mail_outbox SET status=?",(status,))
                self.held()
        db.execute("UPDATE org_mail_outbox SET status='accepted'")
        new = self.fresh()
        self.assertFalse(org_correspondence._limit(new,"source","pair","thread",NOW))
        self.assertTrue(org_correspondence._limit(new,"new","pair","thread",NOW))

    def test_inbox_choice_is_queued_even_before_dispatch(self):
        db = self.old
        db.execute("INSERT INTO org_mail_pool VALUES('agentmail',1,1,?)",(NOW+100,))
        db.execute("INSERT INTO org_enrollment VALUES('protocol',1,'AgentMail',2)")
        self.held()
        db.execute("INSERT INTO org_mail_requests VALUES('protocol','agentmail','token','name','',3)")
        db.execute("UPDATE org_mail_pool SET enabled=0")
        self.held()
        db.execute("DELETE FROM org_mail_requests")
        db.execute("UPDATE org_mail_pool SET enabled=1")
        db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,
                   checked_at) VALUES('protocol','email','agentmail','1','bot@example.org','agentmail',1)""")
        new = self.fresh()
        self.assertEqual({"protocol":"bot@example.org"},cloud_calendar.contacts(new))
        self.assertFalse(new.execute("SELECT 1 FROM org_enrollment").fetchone())

    def test_old_study_costs_are_not_silently_forgotten(self):
        db = self.old
        org_learning.install(db)
        db.execute("""INSERT INTO org_studies(author,lead,scope,metric,source,design,start,end,created,updated)
                    VALUES('coordinator','coordinator','scope','metric','owner',?,1,9,1,2)""",(OLD,))
        db.execute("INSERT INTO org_study_costs VALUES(1,'invoice','line',10,1)")
        self.held()
        db.execute("DELETE FROM org_study_costs")
        db.execute("INSERT INTO org_study_samples VALUES(1,'invoice','line',1,4,0,10,1)")
        self.held()
        db.execute("UPDATE org_studies SET source='simulation'")
        self.assertFalse(self.fresh().execute("SELECT 1 FROM org_studies").fetchone())

    def test_host_and_grant_pins_survive_without_reviving_old_access(self):
        db = self.old
        org_grants.install(db)
        db.execute("""INSERT INTO org_grants(id,actor,team,action,target,created_at,expires_at,day_limit,
              limit_micros,max_micros,evidence,remedy) VALUES
              (1,'engineering',1,'service_read','service',1,?,3,500,150,'receipt','hold')""",(NOW+400,))
        for actor in ("engineering","auxpow"):
            db.execute("INSERT INTO org_grant_members VALUES(1,?,?)",(actor,org_grants._path(db,actor)))
        claim = org_grants.claim(db,NOW,"auxpow","service_read","service","do-once",
                                 evidence="request",max_micros=150)
        org_grants.finish(db,NOW,claim,"unknown",spent_micros=19)
        new = self.fresh()
        self.assertEqual((19,131,1),tuple(org_grants._usage(new,NOW,1)))
        self.assertTrue(org_grants.find(new,NOW,"auxpow","service_read","service"))
        self.assertFalse(org_grants.find(new,NOW,"protocol","service_read","service"))
        new.execute("UPDATE org_members SET parent_id='engineering' WHERE id='auxpow'")
        self.assertFalse(org_grants.find(new,NOW,"auxpow","service_read","service"))

    def test_arrival_ddl_does_not_import_unrelated_tables_or_triggers(self):
        db = self.old
        org_arrivals.install(db)
        db.execute("CREATE TABLE org_arrival_history(id INTEGER PRIMARY KEY,ref TEXT)")
        db.execute("CREATE UNIQUE INDEX arrival_ref ON org_arrival_history(ref)")
        db.execute("INSERT INTO org_arrival_history VALUES(3,'sample')")
        db.execute("""CREATE TRIGGER old_trigger AFTER INSERT ON org_arrival_history
                      BEGIN UPDATE org_control SET enabled=1; END""")
        db.execute('CREATE TABLE "org_arrival_history.bad"(contents TEXT)')
        db.execute('INSERT INTO "org_arrival_history.bad" VALUES(?)',(OLD,))
        new = self.fresh()
        with self.assertRaises(sqlite3.IntegrityError):
            new.execute("INSERT INTO org_arrival_history VALUES(4,'sample')")
        new.execute("INSERT INTO org_arrival_history VALUES(4,'later')")
        self.assertEqual(0,store.settings(new)["enabled"])

    def test_revoked_portable_access_keeps_publication_idempotent(self):
        db = self.old
        host = agent_connector.Studio(None, "coordinator", clock=lambda: NOW)
        host._db = lambda write=False: nullcontext(db)
        agent = SimpleNamespace(identity="first")
        grant = dict(kinds=["publication","memory"], expires=NOW+100)
        before = host.authorize(agent,**grant)
        payload = {"text":OLD}
        item = dict(workspace=before.workspace,revision=before.revision,ref=2,version=1,
                    operation=agent_connector.operation_key(before,"publication",2,1),
                    kind="publication",digest=agent_connector.digest(payload))
        db.execute("""INSERT INTO org_portable_operations VALUES
              (?,'coordinator','first','publication',?,1,'objective','unknown','','{}',1),
              ('other','coordinator','first','memory','hash',1,'objective','shared',?,'{}',2)""",
              (item["operation"],item["digest"],OLD))
        self.held()
        db.execute("""UPDATE org_portable_operations SET state='accepted',receipt='{"reference":"published"}'
                      WHERE kind='publication'""")
        db = self.fresh()
        with self.assertRaises(agent_connector.Unavailable):
            host.session(agent.identity)
        after = host.authorize(agent,**grant)
        self.assertGreater(after.revision,before.revision)
        self.assertTrue(host.withdrawn(after,"other"))
        item["revision"] = after.revision
        self.assertEqual("published",host.send(after,item,payload)["reference"])

    def test_stopped_is_necessary_but_does_not_cancel_open_work(self):
        self.old.execute("UPDATE org_control SET enabled=1")
        self.held()
        self.old.execute("UPDATE org_control SET enabled=0")
        clean.check(self.old,NOW)
        self.task(1)
        for state in ("queued","starting","unknown","running","stopping"):
            with self.subTest(state=state):
                self.old.execute("UPDATE org_sessions SET state=?",(state,))
                self.held()

    def test_active_call_and_lease_cannot_be_dropped(self):
        org_spoken.install(self.old)
        self.old.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                         deployment) VALUES('test','coordinator','Meet','studio',?,?,'opening',1,'local')""",
                         (NOW-1,NOW+10))
        self.held()
        self.old.execute("UPDATE org_calls SET status='interrupted'")
        org_compute.install(self.old)
        self.old.execute("INSERT INTO org_rentals(until,state) VALUES(?,'uncertain')",(NOW+100,))
        self.held()

    def test_claims_and_contact_numbers_are_never_reused(self):
        db = self.old
        org_grants.install(db)
        org_correspondence.install(db)
        db.execute("""INSERT INTO org_grants(id,actor,team,action,target,created_at,expires_at,day_limit,
            limit_micros,max_micros,evidence,remedy) VALUES(1,'engineering',0,'service_read','service',1,?,
            2,500,100,'receipt','Stop')""",(NOW+500,))
        db.execute("INSERT INTO org_grant_members VALUES(1,'engineering',?)",(org_grants._path(db,"engineering"),))
        db.execute("""INSERT INTO org_mail_contacts(id,actor,account,source,origin,binding,address,name,purpose,
                confirmed_at,expires_at) VALUES(20,'engineering','example',1,'seed','link','tester@example.org',
                'Test',?,1,?)""",(OLD,NOW+200))
        db.execute("CREATE TABLE org_mail_optouts(digest TEXT PRIMARY KEY)")
        db.execute("INSERT INTO org_mail_optouts VALUES('digest')")
        args = (NOW,"engineering","service_read","service","operation")
        claim = org_grants.claim(db,*args,evidence="receipt",max_micros=100)
        self.held()
        org_grants.finish(db,NOW,claim,"failed")
        new = self.fresh()
        self.assertEqual(org_grants.view(db,NOW),org_grants.view(new,NOW))
        self.assertIsNone(org_grants.claim(new,*args,evidence="receipt",max_micros=100))
        self.assertEqual((0,100,1),tuple(org_grants._usage(new,NOW,1)))
        self.assertEqual(20,new.execute("SELECT seq FROM sqlite_sequence WHERE name='org_mail_contacts'").fetchone()[0])
        self.assertTrue(new.execute("SELECT 1 FROM org_mail_optouts").fetchone())
        self.assertFalse(new.execute("SELECT 1 FROM org_mail_contacts").fetchone())
