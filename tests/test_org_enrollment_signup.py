"""Synthetic owner, worker, vault and first registration. No external services."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from studio import cloud_resources as vault, cloud_signup as worker, model, org_capacity
from studio import org_enrollment_signup as ledger, org_inboxes, org_store as store
from tests import test_org_signup as provider

NOW=1_800_000_000
ACTOR="rpc"
SLOT="agentmail:"+ACTOR


class LocalInventory:
    """Exercise the normal sealed bytes and access contract with disposable SQLite."""
    def __init__(self,path):
        self.path=path
        self.cipher=AESGCM(bytes(range(32)))
        with self.connection() as (db,_):
            db.execute("""CREATE TABLE studio_resources(slot TEXT PRIMARY KEY,revision INTEGER,
               updated_at INTEGER,nonce BLOB,sealed BLOB)""")

    @contextmanager
    def connection(self,service=None):
        with closing(sqlite3.connect(self.path,timeout=15,factory=LocalConnection)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            yield db,self.cipher

    def save(self,slot=SLOT,revision=1,value=b"synthetic"):
        with self.connection() as (db,cipher):
            db.execute("INSERT OR REPLACE INTO studio_resources VALUES(?,?,?,?,?)",
                (slot,revision,NOW,*vault._seal(cipher,slot,revision,NOW,value)))

    def read(self,service):
        with self.connection() as (db,cipher):
            providers={r[0]:vault._metadata(vault._open(cipher,r).decode("ascii") or None,r[1],r[2])
                       for r in db.execute("SELECT * FROM studio_resources")}
            with store.database(service.swarm.db_path) as org:
                return {"registration":ledger.view(org,int(worker.time.time()),providers),"providers":providers}


class LocalConnection(sqlite3.Connection):
    def execute(self,sql,values=()):
        if "statement_timestamp()" in sql and "FROM studio_resources" in sql:
            # No reporter or host state in the disposable resource catalog.
            sql="SELECT slot,revision,updated_at,nonce,sealed,NULL,'',0,NULL FROM studio_resources"
        return super().execute(sql.replace("%s","?").replace(" FOR UPDATE",""),values)


class Enrollment(TestCase):
    def setUp(self):
        self.now=NOW
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.path=self.root/"workspace"
        self.inventory=LocalInventory(self.root/"inventory")
        self.adapter=provider.Fixture()
        self.addCleanup(self.adapter.doCleanups)
        self.addCleanup(self.adapter.tearDown)
        self.adapter.setUp()
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("No subprocess")))
        self.enterContext(patch.object(vault,"_database",self.inventory.connection))
        self.enterContext(patch.object(vault,"read",self.inventory.read))
        self.enterContext(patch.object(worker.time,"time",lambda:self.now))
        self.swarm=SimpleNamespace(org_shutdown=Event(),db_path=self.path,org_deployment="hosted",
              org_api_model="fixture-model",org_parallelism=1,model_provider="api",org_api_request=Mock())
        self.service=SimpleNamespace(swarm=self.swarm)
        self.before=lambda:None
        real_begin=worker._begin
        def gate(*args):
            self.before()
            if real_begin(*args):
                self.adapter.approve()
                return True
            return False
        self.enterContext(patch.object(worker,"_begin",gate))
        store.init(self.path,NOW)
        with self.db() as db:
            db.execute("UPDATE org_control SET enabled=1,budget=96")
            org_capacity.start(db,1,NOW,deployment="hosted",ceiling=1)
            db.execute("CREATE TABLE org_api_start(id INTEGER PRIMARY KEY,epoch,model,budget)")
            db.execute("INSERT INTO org_api_start VALUES(1,0,'fixture-model',96)")

    def db(self):
        return store.database(self.path,write=True)

    def rows(self,sql,*params):
        with store.database(self.path) as db:
            return list(map(tuple,db.execute(sql,params)))

    def card(self,actor=ACTOR):
        return self.inventory.read(self.service)["registration"].get(actor)

    def form(self,action,actor=ACTOR,**values):
        c=self.card(actor)
        return dict(action=action+"_registration",actor=actor,revision=c["revision"],
                    scope=c["scope"],confirm=True,**values)

    def decide(self,action,**values):
        form=self.form(action,**values)
        updated=worker.manage(self.service,form)["registration"][form["actor"]]
        self.assertGreater(updated["revision"],form["revision"])
        self.assertNotEqual(updated["scope"],form["scope"])
        return updated

    def allow(self):
        self.assertEqual(self.decide("approve",username=provider.NAME)["status"],"allowed")

    def offer(self,actor=ACTOR,**extra):
        context=dict(extra)
        schema={"properties":{}}
        with self.db() as db:
            instruction=ledger.offer(db,store.member(db,actor),context,schema,self.now)
        if instruction:
            self.assertTrue(model._matches(ACTOR,schema["properties"]["signup"]))
            self.assertTrue(model._matches("",schema["properties"]["signup"]))
        return context

    def apply(self,actor,context,**choices):
        with self.db() as db:
            return ledger.apply(db,store.member(db,actor),context,
                                dict(dict(signup=ACTOR),**choices),self.now)

    def stage(self,actor=ACTOR):
        self.assertIn("queued",self.apply(actor,self.offer(actor)))
        self.assertEqual(self.card()["status"],"queued")

    def tick(self):
        return worker.tick(self.service,clock=lambda:self.now)

    def signup(self,actor="engineering"):
        self.allow()
        self.stage(actor)
        self.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"receive_only")

    def attach(self):
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"human_email":provider.HUMAN}])
        self.assertEqual(self.decide("attach",human_email=provider.HUMAN)["status"],"pending")

    def verify(self):
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"verified":True}])
        self.assertEqual(self.decide("verify",otp_code=provider.CODE)["status"],"verified")

    def test_different_model_cannot_expire_an_authorized_signup(self):
        self.allow()
        self.stage()
        with patch.object(self.swarm,"org_api_model","other"):
            self.assertFalse(self.tick())
            self.assertEqual(self.card()["status"],"queued")
            self.assertFalse(self.adapter.events)
        self.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"receive_only")

    def test_full_registration_restart_owner_verification_and_no_prior_reads(self):
        self.assertFalse(self.tick())
        self.signup()
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events,["reserve","POST","GET","GET"])
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.rows("SELECT * FROM org_mail_pool"))
        with self.db() as db:
            self.assertTrue(ledger.reserved(db,SLOT))
        store.init(self.path,self.now)
        self.attach()
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.tick())
        store.init(self.path,self.now)
        self.now+=900
        self.verify()
        self.assertEqual(self.adapter.events,["reserve","POST","GET","GET"]+["GET","GET","reserve","POST"]*2)
        self.assertEqual(self.rows("SELECT member_id,account_id,handle,key_ref,cursor,next_at FROM org_accounts"),
                         [(ACTOR,provider.ADDRESS,provider.ADDRESS,SLOT,self.now+1,self.now+1)])
        self.assertEqual(self.rows("SELECT * FROM org_mail_pool"),[(SLOT,1,1,0)])
        with self.db() as db:
            self.assertFalse(ledger.reserved(db,SLOT))
            self.assertFalse(org_inboxes.provisioning(db))
            self.assertFalse(org_inboxes.options(db,"visual"))
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment_policy").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_grants'").fetchone())
            state=db.serialize()
        for secret in (provider.KEY,provider.CODE,provider.HUMAN):
            self.assertNotIn(secret.encode(),state)
            self.assertNotIn(secret.encode(),self.inventory.path.read_bytes())
            self.assertNotIn(secret,str(self.card()))
        self.assertFalse(self.tick())
        with self.assertRaises(ValueError):
            self.decide("approve",username=provider.NAME)

    def test_off_until_allowed_only_current_actor_and_ancestors(self):
        with self.db() as db:
            self.assertFalse(ledger.installed(db))
        self.assertFalse(self.offer())
        self.assertIsInstance(self.apply(ACTOR,{}),store.Held)
        self.assertFalse(self.tick())
        available=self.form("approve",username=provider.NAME)
        self.allow()
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,available)
        for actor in (ACTOR,"engineering-team","engineering","coordinator"):
            context=self.offer(actor)
            self.assertEqual(context["signup_offer"]["member"],ACTOR)
            self.assertNotIn(provider.NAME,str(context))
            self.assertNotIn("scope",str(context))
        for actor in ("visual","operations","marketing","design"):
            self.assertFalse(self.offer(actor))
            self.assertIsInstance(self.apply(actor,self.offer(ACTOR)),store.Held)
        for shared in (dict(huddle={}),dict(group_request={}),dict(voice_request={"source":"Meet"}),
                       dict(simulation=True),dict(decision_request={})):
            self.assertNotIn("signup_offer",self.offer(**shared))
        c=self.offer()
        for change in (dict(signup="all"),dict(signup="visual"),dict(signup=[ACTOR]),
                       dict(inbox_for="self"),dict(email_plan="agentmail")):
            self.assertIsInstance(self.apply(ACTOR,c,**change),store.Held)
        self.assertIsNone(self.apply(ACTOR,c,signup=""))
        self.stage("coordinator")
        self.assertIsInstance(self.apply(ACTOR,c),store.Held)
        self.assertFalse(self.offer())
        self.assertFalse(self.adapter.events)

    def test_existing_five_botsinboxes_are_preserved_in_full_journey(self):
        with self.db() as db:
            db.execute("INSERT INTO org_mail_pool VALUES('botsinbox',12,2,0)")
            for i,actor in enumerate(("visual","coordinator","marketing","developers","operations")):
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,
                    checked_at,cursor,next_at,issue) VALUES(?,'email','botsinbox',?,?,'botsinbox',?,?,?,'')""",
                    (actor,"id-"+str(i),f"member{i}@botsinbox.com",NOW,NOW+1,NOW+1))
        sql="SELECT * FROM org_accounts WHERE provider='botsinbox' ORDER BY member_id"
        prior=self.rows(sql)
        self.assertEqual(len(prior),5)
        self.assertIsNone(self.card("visual"))
        self.signup(ACTOR)
        self.attach()
        self.verify()
        self.assertEqual(self.rows(sql),prior)
        self.assertEqual(self.rows("SELECT * FROM org_mail_pool WHERE provider='botsinbox'"),[("botsinbox",12,2,0)])

    def test_distinct_member_cannot_use_same_workspace_approval_or_replace_prior_key(self):
        self.inventory.save("agentmail:visual",revision=2,value=b"")
        self.inventory.save("botsinbox:operations")
        for actor in ("visual","operations"):
            self.assertIsNone(self.card(actor))
        second=self.form("approve",actor="marketing",username="studio-marketing")
        self.allow()
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,second)
        self.stage()
        self.inventory.save()
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.events)
        self.assertFalse(self.card()["can_approve"])
        with self.inventory.connection() as (db,cipher):
            self.assertEqual(vault._open(cipher,vault._locked(db,SLOT)),b"synthetic")

    def test_historical_enrollment_pending_request_readers_or_key_never_eligible(self):
        for change in ("INSERT INTO org_enrollment(member_id,issued_at) VALUES('rpc',1)",
                       "INSERT INTO org_mail_requests VALUES('rpc','agentmail','c','n','',1)",
                       "INSERT INTO org_reading(member_id) VALUES('rpc')",
                       "INSERT INTO org_connections VALUES('rpc','email','1:pending')",
                       "INSERT INTO org_mail_pool VALUES('agentmail:rpc',7,0,0)",
                       "INSERT INTO org_mail_pool VALUES('agentmail',3,1,0)",
                       "UPDATE org_members SET active=0,retired_at=1 WHERE id='rpc'"):
            with self.subTest(change=change),self.db() as db:
                db.execute(change)
                self.assertNotIn(ACTOR,ledger.view(db,NOW,{}))
                db.rollback()

    def test_wrong_owner_fields_and_enduring_revocation(self):
        form=self.form("approve",username=provider.NAME)
        for change in (dict(confirm=1),dict(confirm=False),dict(scope="wrong"),dict(actor="coordinator"),
                       dict(otp_code=provider.CODE),dict(username="x"),dict(username="x-"),
                       dict(username="another@agentmail.to"),dict(actor=[ACTOR]),dict(revision=True),
                       dict(action="signup"),dict(slot=SLOT)):
            with self.assertRaises(ValueError):
                worker.manage(self.service,dict(form,**change))
        self.allow()
        old=self.offer()
        self.stage()
        self.assertEqual(self.decide("revoke")["status"],"revoked")
        self.assertFalse(self.tick())
        self.allow()
        self.assertIsInstance(self.apply(ACTOR,old),store.Held)
        self.now+=3601
        self.assertEqual(self.card()["status"],"expired")
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.events)

    def test_parallel_manager_choices_and_eight_workers_get_one_post(self):
        self.allow()
        actors=[ACTOR,"coordinator","engineering","engineering-team"]
        offers=[self.offer(a) for a in actors]
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(self.apply,actors,offers))
        self.assertEqual(sum("queued" in item for item in results),1)
        self.assertEqual(sum(isinstance(item,store.Held) for item in results),3)
        self.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(lambda _:self.tick(),range(8))),1)
        self.assertEqual(self.adapter.events.count("POST"),1)
        self.assertEqual(self.card()["status"],"receive_only")

    def test_withdrawal_or_reporting_changes_after_offer(self):
        self.allow()
        context=self.offer("engineering")
        with self.db() as db:
            db.execute("UPDATE org_members SET parent_id='engineering' WHERE id='rpc'")
        self.assertIsInstance(self.apply("engineering",context),store.Held)
        self.assertEqual(self.card()["status"],"expired")
        self.assertFalse(self.tick())
        self.assertFalse(self.adapter.events)

    def test_last_preflight_rechecks_deployment_stop_reporting_line_key_and_clock(self):
        self.allow()
        self.stage("engineering-team")
        with self.db() as db:
            image=db.serialize()
        for change in ("UPDATE org_control SET enabled=0","UPDATE org_control SET epoch=epoch+1",
                "UPDATE org_api_capacity SET deployment='other'",
                "UPDATE org_members SET role='different' WHERE id='engineering-team'",
                "UPDATE org_members SET parent_id='engineering' WHERE id='rpc'",
                "UPDATE org_members SET active=0,retired_at=1 WHERE id='rpc'",
                "UPDATE org_members SET active=0,retired_at=1 WHERE id='engineering-team'",
                "INSERT INTO org_reading(member_id) VALUES('rpc')",
                "INSERT INTO org_enrollment(member_id,issued_at) VALUES('rpc',1)",
                "INSERT INTO org_mail_pool VALUES('agentmail:rpc',7,0,0)",
                "INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref) VALUES("
                "'visual','email','agentmail','other','studio-digital-rpc@agentmail.to','agentmail')",
                "stop","expire","key"):
            with self.subTest(change=change):
                self.path.write_bytes(image)
                self.now=NOW
                self.swarm.org_shutdown.clear()
                def change_during_connect():
                    if change=="key":
                        self.inventory.save()
                    elif change=="stop":
                        self.swarm.org_shutdown.set()
                    elif change=="expire":
                        self.now+=91
                    else:
                        with self.db() as db:
                            db.execute(change)
                self.before=change_during_connect
                self.assertTrue(self.tick())
                self.assertFalse(self.adapter.events)
                self.assertEqual(self.rows("SELECT status,sent_at FROM org_agent_signup"),[("expired",None)])

    def test_unknown_signup_and_restart_never_resend_or_allow_a_second_registration(self):
        self.allow()
        self.stage()
        self.adapter.responses.append(TimeoutError("private response"))
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"unknown")
        self.now+=store.DAY*8
        store.init(self.path,self.now)
        self.assertFalse(self.card()["can_approve"])
        self.assertFalse(self.card("visual"))
        for action,fields in (("approve",dict(username=provider.NAME)),("attach",dict(human_email=provider.HUMAN)),
                              ("verify",dict(otp_code=provider.CODE)),("revoke",{})):
            with self.assertRaises(ValueError):
                self.decide(action,**fields)
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events,["reserve","POST"])
        self.assertNotIn("private response",str(self.card()))

    def test_crash_after_authorization_becomes_unknown_forever(self):
        self.allow()
        self.stage()
        def crash(*args):
            self.assertTrue(args[2]())
            raise SystemExit()
        with patch.object(worker.adapter,"_post",side_effect=crash),self.assertRaises(SystemExit):
            self.tick()
        self.assertEqual(self.card()["status"],"registering")
        self.assertFalse(self.tick())
        self.now+=90
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"unknown")
        self.assertFalse(self.tick())
        self.assertFalse(self.offer())
        self.assertEqual(self.adapter.events,["reserve"])

    def test_refused_registration_has_no_second_chance_to_cycle_usernames(self):
        self.allow()
        self.stage()
        self.adapter.responses.append((409,{}))
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"refused")
        self.assertFalse(self.card()["can_approve"])
        with self.assertRaises(ValueError):
            self.decide("approve",username="different")
        with self.assertRaises(store.Conflict):
            self.decide("approve",actor="visual",username=provider.NAME)
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events,["reserve","POST"])

    def test_unknown_readback_keeps_unrecoverable_secret_sealed_and_inactive(self):
        self.allow()
        self.stage()
        self.adapter.responses.extend([provider.CREATED,dict(provider.ORG,organization_id="other")])
        self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"unknown")
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.rows("SELECT * FROM org_mail_pool"))
        with self.inventory.connection() as (db,cipher):
            row=vault._locked(db,SLOT)
            self.assertNotIn(provider.KEY.encode(),row[4])
            self.assertEqual(vault._open(cipher,row),provider.KEY.encode())
        with self.db() as db:
            self.assertTrue(ledger.reserved(db,SLOT))
            self.assertNotIn(provider.KEY.encode(),db.serialize())
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events,["reserve","POST","GET"])

    def test_competing_save_during_post_never_overwrites_the_new_key(self):
        self.allow()
        self.stage()
        save=worker._store
        def replace(*args):
            self.inventory.save(value=b"new-synthetic-slot")
            return save(*args)
        self.adapter.responses.append(provider.CREATED)
        with patch.object(worker,"_store",side_effect=replace):
            self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"unknown")
        with self.inventory.connection() as (db,cipher):
            self.assertEqual(vault._open(cipher,vault._locked(db,SLOT)),b"new-synthetic-slot")
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))

    def test_stop_while_signup_in_flight_quarantines_only(self):
        self.allow()
        self.stage()
        save=worker._store
        def stop(*args):
            with self.db() as db:
                db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
            return save(*args)
        self.adapter.responses.append(provider.CREATED)
        with patch.object(worker,"_store",side_effect=stop):
            self.assertTrue(self.tick())
        self.assertEqual(self.card()["status"],"unknown")
        self.assertFalse(self.rows("SELECT * FROM org_mail_pool"))
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        with self.inventory.connection() as (db,cipher):
            self.assertEqual(vault._open(cipher,vault._locked(db,SLOT)),provider.KEY.encode())
        self.assertEqual(self.adapter.events,["reserve","POST"])

    def test_lost_human_receipt_is_held_without_otp_or_auto_retry(self):
        self.signup()
        form=self.form("attach",human_email=provider.HUMAN)
        self.adapter.responses.extend([provider.ORG,provider.INBOX,TimeoutError()])
        self.assertEqual(worker.manage(self.service,form)["registration"][ACTOR]["status"],"unknown")
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,form)
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events.count("POST"),2)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))

    def test_verification_errors_never_activate_or_echo_the_code(self):
        self.signup()
        for mailbox in (provider.ADDRESS,"x@calendar.agentmail.to","x@botsinbox.com","plain-text"):
            with self.assertRaises(ValueError):
                self.decide("attach",human_email=mailbox)
        self.attach()
        for code in (None,1234,"123","１２３４５６","000001 ","00000\n"):
            with self.assertRaises(ValueError):
                self.decide("verify",otp_code=code)
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"verified":False}])
        result=self.decide("verify",otp_code=provider.CODE)
        self.assertEqual(result["status"],"held")
        self.assertNotIn(provider.CODE,str(result))
        with self.assertRaises(store.Conflict):
            self.decide("verify",otp_code=provider.CODE)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.tick())
        self.assertEqual(self.adapter.events.count("POST"),3)

    def test_owner_must_reopen_after_stop_then_use_a_new_manual_form(self):
        self.signup()
        stale=self.form("attach",human_email=provider.HUMAN)
        with self.db() as db:
            db.execute("UPDATE org_control SET epoch=epoch+1,enabled=0")
        with self.assertRaises(store.Conflict):
            self.decide("attach",human_email=provider.HUMAN)
        with self.db() as db:
            db.execute("UPDATE org_control SET enabled=1")
            db.execute("UPDATE org_api_start SET epoch=epoch+1")
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,stale)
        self.assertFalse(self.tick())
        self.attach()
        self.verify()

    def test_rotated_slot_or_lost_manager_before_otp_prevents_activation(self):
        self.signup()
        self.attach()
        self.adapter.responses.extend([provider.ORG,provider.INBOX])
        self.before=lambda:self.inventory.save(revision=2)
        self.assertEqual(self.decide("verify",otp_code=provider.CODE)["status"],"held")
        self.assertEqual(self.adapter.events.count("POST"),2)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.rows("SELECT * FROM org_mail_pool"))

    def test_held_member_stays_visible_after_retirement_but_no_human_action_survives(self):
        self.signup()
        form=self.form("attach",human_email=provider.HUMAN)
        with self.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(self.now,ACTOR))
        self.assertEqual(self.card()["status"],"held")
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,form)
        self.assertFalse(self.adapter.responses)
        self.assertEqual(self.adapter.events.count("POST"),1)

    def test_seal_supports_the_maximum_adapter_credential_in_exact_slot_only(self):
        self.allow()
        self.stage()
        long_key="am_"+"x"*4093
        with patch.object(provider,"KEY",long_key):
            self.adapter.responses.extend([dict(provider.CREATED,api_key=long_key),provider.ORG,provider.INBOX])
            self.assertTrue(self.tick())
        self.assertEqual(self.rows("SELECT status FROM org_agent_signup"),[("receive_only",)])
        with self.inventory.connection() as (db,cipher):
            slot,revision,updated,nonce,sealed=vault._locked(db,SLOT)
            self.assertEqual((slot,revision,len(sealed)),(SLOT,1,4112))
            self.assertTrue(cipher.decrypt(nonce,sealed,vault._aad(slot,revision,updated))==long_key.encode())
            self.assertEqual(db.execute("SELECT count(*) FROM studio_resources").fetchone()[0],1)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))

    def test_registration_replay_during_owner_attachment_never_resubmits(self):
        self.signup()
        human=self.form("attach",human_email=provider.HUMAN)
        attempted=[]
        def overlap():
            attempted.append(self.card()["status"])
            with self.assertRaises(store.Conflict):
                worker.manage(self.service,human)
        self.before=overlap
        self.attach()
        self.assertEqual(attempted,["attaching"])
        self.assertEqual(self.adapter.events.count("POST"),2)
        self.assertFalse(self.tick())

    def test_empty_slot_is_sealed_once_and_pending_forms_require_same_key(self):
        self.inventory.save(revision=0,value=b"")
        self.signup()
        stale=self.form("attach",human_email=provider.HUMAN)
        self.inventory.save(slot="botsinbox:"+ACTOR)
        self.assertEqual(self.card()["status"],"held")
        with self.assertRaises(store.Conflict):
            worker.manage(self.service,stale)
        self.assertEqual(self.adapter.events.count("POST"),1)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))

    def test_stop_after_otp_dispatch_does_not_activate_or_automatically_resume(self):
        self.signup()
        self.attach()
        original=worker._finish
        def stop(*args):
            with self.db() as db:
                db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
            return original(*args)
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"verified":True}])
        with patch.object(worker,"_finish",side_effect=stop):
            result=self.decide("verify",otp_code=provider.CODE)
        self.assertEqual(result["status"],"held")
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.rows("SELECT * FROM org_mail_pool"))
        self.assertEqual(self.adapter.events.count("POST"),3)
        self.assertFalse(self.tick())
