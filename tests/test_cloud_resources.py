"""Offline owner, server and capacity flows against disposable Postgres."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

import time
from secrets import token_urlsafe
from fastapi.testclient import TestClient
from tests.independent_pg_fixture import IndependentService
from studio import cloud, cloud_identity, cloud_resources as resources

API="/api/studio?op="


class Resources(TestCase):
    def setUp(self):
        self.f=f=IndependentService(); self.addCleanup(f.doCleanups); f.setUp()
        self.pool,self.config,self.service=f.pool,f.config,f.owner
        self.key="sk-fixture-"+token_urlsafe(32)
        self.enterContext(patch.object(cloud_identity,"_verify",side_effect=self.identity))
        self.client=self.open()

    def open(self,service=None,cookies=None):
        return self.enterContext(TestClient(cloud.routes(service or self.service),base_url=self.config.origin,
            cookies=cookies,headers={"X-Studio-Request":"1","Origin":self.config.origin}))

    def cold(self,client):
        return self.open(self.f.cold(),client.cookies)

    def identity(self,credential,client):
        name,nonce=credential.split("/"); now=int(time.time())
        return dict(email=name+"@example.org",iss="accounts.google.com",aud=client,nonce=nonce,
                    sub="synthetic"+name,hd="example.org",email_verified=True,iat=now-1,exp=now+3600)

    def login(self,who="owner"):
        nonce=self.client.post(API+"nonce",json={}).json()["nonce"]
        response=self.client.post(API+"login",json={"credential":who+"/"+nonce})
        self.assertEqual(response.status_code,200)
    code = "rp_"+"X"*35+"test"
    sample = dict(slot="faucet",hostname="private-node",cores=4,load100=52,
                  ram_available_mib=6400,disk_free_mib=49000,disk_total_mib=72000)

    def edit(self,action="pair",slot="faucet",revision=0,client=None,**more):
        return (client or self.client).post(API+"resource",
                     json=dict(action=action,slot=slot,revision=revision,**more))

    def inventory(self):
        return self.client.get(API+"resources")

    def retained(self,slot,revision=1):
        with resources._database(self.service) as (db,cipher):
            db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                          VALUES(%s,%s,1,%s,%s)""",
                       (slot,revision,*resources._seal(cipher,slot,revision,1,self.code.encode())))

    def send(self,token,client=None,**changes):
        return (client or self.open()).post(API+"heartbeat", json={**self.sample,**changes},
                                            headers={"Authorization":"Bearer "+token})

    def test_only_owner_only_fresh_writes(self):
        self.assertEqual(self.inventory().status_code,401)
        self.assertEqual(self.edit().status_code,401)
        self.login("reader")
        self.assertEqual(self.inventory().status_code,403)
        self.assertEqual(self.edit().status_code,403)
        self.client=self.open()
        self.login()
        self.assertEqual(self.inventory().status_code,200)
        self.retained("runpod")
        with self.pool.connection() as db:
            db.execute("UPDATE studio_auth_sessions SET fresh_until=0")
        self.assertEqual(self.inventory().status_code,200)
        for action in ("pair","revoke"):
            self.assertEqual(self.edit(action).status_code,428)
        for action in ("reveal","remove","check"):
            self.assertEqual(self.edit(action,"runpod",1).status_code,428)
        self.assertEqual(self.edit("save","runpod",1,value=self.code).status_code,428)

    def test_resource_secret_and_mutation_require_original_fresh_session_at_lock(self):
        self.login()
        first=self.edit()
        self.assertEqual(first.status_code,200)
        old=first.json()["token"]
        token=self.client.cookies[cloud.SESSION]
        edit=resources.edit
        def delayed(service,data,**kwargs):
            service.identity.logout(token)
            self.assertIsNone(service.identity.validate(token))
            return edit(service,data,**kwargs)
        with patch.object(resources,"edit",side_effect=delayed):
            reply=self.edit(revision=1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn("token",reply.json())
        self.assertNotIn(old,reply.text)

        self.login()
        token=self.client.cookies[cloud.SESSION]
        report=resources._report
        def revoke_after_report(*args,**kwargs):
            result=report(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return result
        with patch.object(resources,"_report",side_effect=revoke_after_report):
            reply=self.edit(revision=1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn("token",reply.json())
        self.assertNotIn(old,reply.text)
        self.assertIsNone(self.service.identity.validate(token))

        self.login()
        original=self.service.identity.validate(self.client.cookies[cloud.SESSION],fresh=True)
        clock=[original.fresh_until-1]
        def expire_after_report(*args,**kwargs):
            result=report(*args,**kwargs)
            clock[0]=original.fresh_until
            return result
        with patch.object(self.service.identity,"_clock",side_effect=lambda:clock[0]), \
                patch.object(resources,"_report",side_effect=expire_after_report):
            reply=self.edit(revision=1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn("token",reply.json())
        # The revision and original pairing survived every aborted mutation.
        self.login()
        self.assertEqual(self.inventory().json()["servers"]["faucet"]["revision"],1)
        self.assertEqual(self.send(old).status_code,200)

    def test_retired_remove_revoked_after_key_lookup_preserves_record(self):
        self.login()
        self.retained("runpod")
        token=self.client.cookies[cloud.SESSION]
        locked=resources._locked
        with self.pool.connection() as db:
            original=tuple(db.execute("SELECT revision,nonce,sealed FROM studio_resources WHERE slot='runpod'").fetchone())
        def revoke_after_lookup(*args,**kwargs):
            row=locked(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return row
        with patch.object(resources,"_locked",side_effect=revoke_after_lookup):
            reply=self.edit("remove","runpod",1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn(self.code,reply.text)
        with self.pool.connection() as db:
            self.assertEqual(tuple(db.execute("SELECT revision,nonce,sealed FROM studio_resources WHERE slot='runpod'").fetchone()),original)

    def test_pair_report_expire_rotate_revoke_and_restart(self):
        self.assertEqual(self.send("sr_"+"a"*43).status_code,403)
        self.login()
        first=self.edit()
        self.assertEqual(first.status_code,200)
        self.assertIn("no-store",first.headers["cache-control"])
        token=first.json()["token"]
        self.assertRegex(token,r"^sr_[\w-]{43}$")
        self.assertNotIn(token,self.inventory().text)
        with self.pool.connection() as db:
            sealed=db.execute("SELECT sealed FROM studio_resources WHERE slot='faucet'").fetchone()[0]
            self.assertNotIn(token.encode(),sealed)
            self.assertNotIn(sha256(token.encode()).digest(),sealed)
        self.assertEqual(self.edit().status_code,409)
        self.assertEqual(self.send(token,client=self.client).status_code,403)
        self.assertEqual(self.send(token,slot="explorer").status_code,403)
        self.assertEqual(self.send(token).content,b'{"ok":true}')
        self.client=self.cold(self.client)
        report=self.inventory().json()["servers"]["faucet"]
        self.assertTrue(report["online"])
        self.assertEqual(report["metrics"]["ram_available_mib"],6400)
        self.assertEqual(report["hostname"],"private-node")
        self.assertNotIn("private-node",self.client.get(API+"snapshot").text)
        self.assertEqual(self.open().get(API+"resources",headers={"Authorization":"Bearer "+token}).status_code,401)
        with self.pool.connection() as db:
            db.execute("UPDATE studio_resources SET last_seen=clock_timestamp()-interval '91 seconds'")
        report=self.inventory().json()["servers"]["faucet"]
        self.assertFalse(report["online"])
        self.assertEqual(report["metrics"],{})
        self.assertNotIn("load100",str(resources.capacity(self.service)))
        again=self.edit(revision=1).json()
        self.assertNotEqual(token,again["token"])
        self.assertIsNone(again["servers"]["faucet"]["last_seen"])
        self.assertEqual(self.send(token).status_code,403)
        self.assertEqual(self.send(again["token"]).status_code,200)
        state=self.edit("revoke",revision=2).json()["servers"]["faucet"]
        self.assertFalse(state["configured"])
        self.assertFalse(state["online"])
        self.assertEqual(state["hostname"],"")
        self.assertEqual(state["metrics"],{})
        self.assertEqual(self.send(again["token"]).status_code,403)
        self.assertEqual(resources.capacity(self.service)["items"],[])

    def test_reporting_accepts_only_bounded_numeric_totals(self):
        self.login()
        token=self.edit().json()["token"]
        for extra in (dict(command="test"),dict(slot="runpod"),dict(last_seen=1),dict(hostname="external.com"),
                      dict(cores=True),dict(ram_available_mib=-1),dict(load100=2**39),dict(disk_free_mib=80000),
                      dict(disk_total_mib=0),dict(metric="read"),dict(cores=0)):
            with self.subTest(extra=extra):
                self.assertEqual(self.send(token,**extra).status_code,400)
        self.assertFalse(self.inventory().json()["servers"]["faucet"]["online"])

    def test_limited_capacity_reading_never_discloses_resource_secrets(self):
        self.login()
        token=self.edit().json()["token"]
        self.retained("clore")
        self.assertEqual(self.send(token).status_code,200)
        observation=resources.capacity(self.service)
        self.assertEqual(observation["items"][0]["cores"],4)
        for private in (token,self.code,"private-node","runpod","clore"):
            self.assertNotIn(private,str(observation))
        # A paired monitor token is not owner authority to read the inventory.
        self.assertEqual(self.open().get(API+"resources",headers={"Authorization":"Bearer "+token}).status_code,401)

    def test_bad_resource_and_credential_substitutions(self):
        self.login()
        for action,slot in [("save","faucet"),("pair","clore"),("exec","faucet"),("reveal","sequencer")]:
            self.assertEqual(self.edit(action,slot).status_code,400)
        for bad in [self.key,"","sr_"+"z"*43,"read\n"+"x"*34,"-----BEGIN OPENSSH PRIVATE KEY-----"]:
            self.assertEqual(self.edit("save","clore",value=bad).status_code,400)
        self.assertEqual(self.edit(value="extra").status_code,400)
        self.assertEqual(self.edit(revision=False).status_code,400)
        self.retained("clore")
        self.retained("runpod")
        with self.pool.connection() as db:
            db.execute("""UPDATE studio_resources SET (nonce,sealed)=(SELECT nonce,sealed
                          FROM studio_resources WHERE slot='clore') WHERE slot='runpod'""")
        reply=self.inventory()
        self.assertEqual(reply.status_code,503)
        self.assertNotIn(self.code,reply.text)

    def test_simultaneous_pairing_has_one_winner(self):
        self.login()
        other=self.open(cookies=self.client.cookies)
        with ThreadPoolExecutor(2) as pool:
            replies=list(pool.map(lambda c:self.edit(client=c),[self.client,other]))
        self.assertEqual(sorted(r.status_code for r in replies),[200,409])
        winner=next(r.json()["token"] for r in replies if r.status_code==200)
        self.assertEqual(self.send(winner).status_code,200)

    def test_provider_enrollment_probe_and_reveal_are_retired(self):
        self.login()
        self.assertEqual(self.inventory().json()["providers"],{})
        for slot in ("runpod","clore"):
            for action,more in (("save",dict(value=self.code)),("reveal",{}),("check",{})):
                self.assertEqual(self.edit(action,slot,**more).status_code,400)
            self.assertEqual(self.edit("remove",slot).status_code,409)
            with self.pool.connection() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM studio_resources WHERE slot=%s",(slot,)).fetchone())
            self.retained(slot)
            with self.pool.connection() as db:
                original=tuple(db.execute("SELECT revision,nonce,sealed FROM studio_resources WHERE slot=%s",(slot,)).fetchone())
            self.assertNotIn(self.code.encode(),original[2])
            self.client=self.cold(self.client)
            item=self.client.get(API+"resources")
            self.assertEqual(item.json()["providers"][slot],
                dict(configured=True,revision=1,updated_at=1,hint="",retired=True))
            self.assertNotIn(self.code,item.text)
            for action,more in (("save",dict(value=self.code)),("reveal",{}),("check",{})):
                reply=self.edit(action,slot,1,**more)
                self.assertEqual(reply.status_code,400)
                self.assertNotIn(self.code,reply.text)
            with self.pool.connection() as db:
                self.assertEqual(tuple(db.execute("SELECT revision,nonce,sealed FROM studio_resources WHERE slot=%s",(slot,)).fetchone()),original)
            self.assertEqual(self.edit("remove",slot,0).status_code,409)
            removed=self.edit("remove",slot,1)
            self.assertEqual(removed.status_code,200)
            self.assertNotIn(slot,removed.json()["providers"])
            self.assertNotIn(self.code,removed.text)
            with resources._database(self.service) as (db,cipher):
                row=resources._locked(db,slot)
                self.assertEqual(row[1],2)
                self.assertEqual(resources._open(cipher,row),b"")
            self.assertEqual(self.edit("remove",slot,2).status_code,409)
