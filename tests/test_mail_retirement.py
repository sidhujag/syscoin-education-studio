"""Actor-local mail boundary and explicit historical cleanup; synthetic data only."""
from tempfile import TemporaryDirectory
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import app_mail, cloud_correspondence, cloud_learning, cloud_resources, org_correspondence
from studio import org_grants, org_inboxes, org_worker_mail, org_store as store


class LocalHistory(TestCase):
    def test_empty_retired_schema_and_invitation_address_do_not_offer_mail_history(self):
        from studio import app_native
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"studio.db"; now=1000
            store.init(path,now=now)
            with store.database(path,write=True) as db:
                ctx=SimpleNamespace(db=db,now=now,owner=True,actor="owner")
                org_correspondence.install(db)
                db.execute("CREATE TABLE org_worker_inboxes(id INTEGER PRIMARY KEY,actor TEXT,closed INTEGER)")
                self.assertIsNone(app_native.Offered.current(app_mail.APP,ctx))
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES('coordinator','email','invitation','identity','address@example.invalid','',?)""",(now,))
                self.assertIsNone(app_native.Offered.current(app_mail.APP,ctx))
                db.execute("INSERT INTO org_worker_inboxes VALUES(1,'coordinator',?)",(now,))
                self.assertEqual(set(app_native.Offered.current(app_mail.APP,ctx).tools),{"inboxes","stop_inbox","revoke_read"})
                db.execute("""INSERT INTO org_mail_contacts(id,actor,account,source,origin,binding,address,name,purpose,confirmed_at,expires_at)
                    VALUES(1,'coordinator','old',1,'past','old','historical@example.invalid','Prior contact','Prior consent',500,2000)""")
                self.assertTrue({"search","read","status","cancel","withdraw"}<=app_native.Offered.current(app_mail.APP,ctx).tools.keys())

    def test_old_outbox_settles_without_provider_and_cannot_offer_new_actions(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"studio.db"
            now=1000
            store.init(path, now=now)
            swarm=SimpleNamespace(db_path=path,org_shutdown=Event())
            with store.database(path,write=True) as db:
                org_grants.install(db)
                org_correspondence.install(db)
                db.execute("""INSERT INTO org_grants(id,actor,team,action,target,created_at,expires_at,day_limit,
                    limit_micros,max_micros,evidence,remedy) VALUES(1,'coordinator',0,'email_reply','old',0,5000,10,5000,100,'check','review')""")
                for key,status,deadline in ((1,"queued",now+50),(2,"checking",now-1),(3,"sending",now-1),(4,"sending",now+50)):
                    db.execute("""INSERT INTO org_grant_claims(id,grant_id,revision,actor,action,target,request_id,
                        evidence,started,max_micros) VALUES(?,1,1,'coordinator','email_reply','old',?,?,500,100)""",
                        (key,str(key),"evidence"+str(key)))
                    db.execute("""INSERT INTO org_mail_outbox(id,actor,action,origin,pair,thread,invitation,choice,subject,
                        body,proof,epoch,deployment,claim,max_micros,created,deadline,status)
                        VALUES(?,'coordinator','email_reply',?,'old','old','','choice','private subject','private body','proof',-1,'old',?,100,500,?,?)""",
                        (key,str(key),key,deadline,status))
                db.execute("INSERT INTO org_mail_pool VALUES('agentmail',1,1,0)")
                self.assertFalse(hasattr(org_inboxes,"options"))
                self.assertFalse(org_correspondence.targets(db,now))
                self.assertFalse(any(t[0]["action"].startswith("email") for t in cloud_learning._targets(db,now)))
                with self.assertRaises(ValueError):
                    org_correspondence.edit(db,now,dict(action="mail_contact"))
                ctx=SimpleNamespace(db=db,now=now,owner=True,actor="owner")
                names={x.name for x in app_mail.offer(ctx)}
                self.assertTrue({"search","read","status","cancel","withdraw"} <= names)
                self.assertFalse({"open_inbox","grant_read","grant_mail","confirm_contact"} & names)
                self.assertFalse(list(app_mail.offer(SimpleNamespace(owner=False))))
                tools={t.name:t for t in app_mail.offer(ctx)}
                self.assertEqual(set(tools["search"].handler(ctx,{"query":"private body"}).data["items"]),set())
                for other in ("coordinator","human"):
                    with self.assertRaises(PermissionError):
                        tools["search"].handler(SimpleNamespace(db=db,now=now,owner=False,actor=other),{})
                db.execute("""INSERT INTO org_mail_contacts(id,actor,account,source,origin,binding,address,name,purpose,confirmed_at,expires_at)
                    VALUES(1,'coordinator','old',1,'2','old','historical@example.invalid','Prior contact','Prior consent',500,2000)""")
                self.assertEqual(org_correspondence.view(db,now)["contacts"][0]["status"],"unavailable")
                self.assertEqual(org_correspondence.edit(db,now,dict(action="mail_withdraw",id=1))["status"],"withdrawn")
                self.assertEqual(db.execute("SELECT status FROM org_mail_outbox WHERE id=2").fetchone()[0],"cancelled")
                db.execute("""CREATE TABLE org_worker_inboxes(id INTEGER PRIMARY KEY, actor TEXT, slot TEXT, revision INTEGER, deployment TEXT, binding TEXT, account TEXT, floor INTEGER, opened INTEGER, expires INTEGER, closed INTEGER)""")
                db.execute("""INSERT INTO org_worker_inboxes(id,actor,slot,revision,deployment,binding,account,floor,opened,expires)
                    VALUES(1,'coordinator','agentmail',1,'old','binding','account',0,500,0)""")
                db.execute("""CREATE TABLE org_worker_mail_reads(id INTEGER PRIMARY KEY,inbox INTEGER,closed INTEGER)""")
                db.execute("INSERT INTO org_worker_mail_reads VALUES(2,1,NULL)")
                page=app_mail._list(ctx,{})
                self.assertEqual({a.tool for a in page.actions},{"stop_inbox","revoke_read"})
                self.assertEqual(org_worker_mail.stop_read(ctx,2)["status"],"stopped")
                self.assertEqual(org_worker_mail.stop(ctx,1)["status"],"stopped")
                self.assertFalse(app_mail._list(ctx,{}).data["items"])
            with patch("socket.socket.connect",side_effect=AssertionError("No provider")):
                for name in ("connect","refresh","_read","_save","request"):
                    self.assertFalse(hasattr(org_inboxes,name))
                for _ in range(2):
                    self.assertTrue(cloud_correspondence.tick(SimpleNamespace(swarm=swarm),clock=lambda:now))
                self.assertFalse(cloud_correspondence.tick(SimpleNamespace(swarm=swarm),clock=lambda:now))
            with store.database(path,write=True) as db:
                rows=list(map(tuple,db.execute("SELECT status,subject,body FROM org_mail_outbox ORDER BY id")))
                self.assertEqual(rows,[("cancelled","",""),("cancelled","",""),("unknown","",""),("sending","private subject","private body")])
                claims=list(map(tuple,db.execute("SELECT outcome,spent_micros FROM org_grant_claims ORDER BY id")))
                self.assertEqual(claims,[("failed",0),("failed",None),("unknown",None),("pending",None)])
                # A late genuine previously dispatched receipt is retained on
                # the same row only. It does not erase the unknown cost.
                uncertain=db.execute("SELECT * FROM org_mail_outbox WHERE id=3").fetchone()
                org_correspondence.settle(db,now+1,uncertain,"accepted","Historical acceptance",receipt="receipt-3")
                self.assertEqual(tuple(db.execute("SELECT outcome,spent_micros FROM org_grant_claims WHERE id=3").fetchone()),("succeeded",None))
                later=db.execute("SELECT * FROM org_mail_outbox WHERE id=3").fetchone()
                org_correspondence.settle(db,now+2,later,"accepted","Duplicate",receipt="different")
                self.assertEqual(db.execute("SELECT receipt FROM org_mail_outbox WHERE id=3").fetchone()[0],"receipt-3")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires isolated PostgreSQL.")
class RetiredProvider(TestCase):
    def test_real_owner_cannot_save_reveal_check_or_reconnect_can_remove_original(self):
        from tests import test_cloud_resources as fixture
        f=fixture.Resources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.login()
        self.assertEqual(set(f.inventory().json()["providers"]),{"runpod","clore"})
        with patch("socket.socket.connect",side_effect=AssertionError("No provider")):
            for provider in ("agentmail","botsinbox","agentmail:coordinator","botsinbox:coordinator"):
                for action,more in (("save",dict(value=f.code)),("reveal",{}),("check",{}),
                                    ("save",dict(value=f.code,reconnect="[]"))):
                    self.assertEqual(f.edit(action,provider,**more).status_code,400)
        # Seed a genuinely encrypted historical row, not a usable provider credential.
        key=b"fixture-retired-key-123456"
        with cloud_resources._database(f.service) as (db,cipher):
            db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                          VALUES('agentmail',7,1,%s,%s)""",cloud_resources._seal(cipher,"agentmail",7,1,key))
        with store.database(f.service.swarm.db_path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail',7,1,0)")
        retired=f.inventory().json()["providers"]["agentmail"]
        self.assertTrue(retired["retired"])
        self.assertEqual(retired["hint"],"")
        self.assertNotIn(key.decode(),f.inventory().text)
        self.assertEqual(f.edit("reveal","agentmail",7).status_code,400)
        self.assertEqual(f.edit("remove","agentmail",6).status_code,409)
        response=f.edit("remove","agentmail",7)
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn("agentmail",response.json()["providers"])
        with store.database(f.service.swarm.db_path) as db:
            self.assertEqual(tuple(db.execute("SELECT enabled,revision FROM org_mail_pool WHERE provider='agentmail'").fetchone()),(0,8))
        self.assertEqual(f.edit("save","runpod",value=f.code).status_code,200)
