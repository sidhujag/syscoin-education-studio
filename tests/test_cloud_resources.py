"""Offline owner, server and capacity flows against disposable Postgres."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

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
        self.slot=None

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
    sample = dict(hostname="private-node",cores=4,load100=52,
                  ram_available_mib=6400,disk_free_mib=49000,disk_total_mib=72000)

    def edit(self,action="pair",slot=None,revision=0,client=None,**more):
        slot=slot or self.slot or "new"
        if slot=="new" and action=="pair":
            more.setdefault("label","Shared build server")
        reply=(client or self.client).post(API+"resource",
                     json=dict(action=action,slot=slot,revision=revision,**more))
        if slot=="new" and action=="pair" and reply.status_code==200:
            self.slot=reply.json()["selected"]
        return reply

    def inventory(self):
        return self.client.get(API+"resources")

    def send(self,token,client=None,**changes):
        return (client or self.open()).post(API+"heartbeat", json={"slot":self.slot or "server-"+"0"*16,**self.sample,**changes},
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
        self.assertEqual(self.edit("save","runpod",value=self.code).status_code,200)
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
        self.assertEqual(self.edit("save","runpod",value=self.code).status_code,200)
        token=self.client.cookies[cloud.SESSION]
        edit=resources.edit
        def delayed(service,data,**kwargs):
            service.identity.logout(token)
            self.assertIsNone(service.identity.validate(token))
            return edit(service,data,**kwargs)
        with patch.object(resources,"edit",side_effect=delayed):
            reply=self.edit("reveal","runpod",1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn(self.code,reply.text)

        self.login()
        token=self.client.cookies[cloud.SESSION]
        report=resources._report
        def revoke_after_report(*args,**kwargs):
            result=report(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return result
        with patch.object(resources,"_report",side_effect=revoke_after_report):
            reply=self.edit("reveal","runpod",1)
        self.assertEqual(reply.status_code,428)
        self.assertNotIn(self.code,reply.text)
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
            reply=self.edit("save","runpod",1,value=self.code+"new")
        self.assertEqual(reply.status_code,428)
        # The revision and original secret survived the aborted mutation.
        self.login()
        self.assertEqual(self.inventory().json()["providers"]["runpod"]["revision"],1)
        self.assertEqual(self.edit("reveal","runpod",1).json()["value"],self.code)

    def test_local_resource_save_cannot_commit_after_final_fresh_read(self):
        from psycopg.pq import TransactionStatus

        self.login()
        self.assertEqual(self.edit("save","runpod",value=self.code).status_code,200)
        token=self.client.cookies[cloud.SESSION]
        replacement=self.code+"replacement"
        def saved():
            with self.pool.connection() as pg:
                return tuple(pg.execute("SELECT * FROM studio_resources WHERE slot='runpod'").fetchone())
        before=saved()
        report,authorize=resources._report,resources._authorize
        observed=[]
        revoked=[]
        def inspect(service,db,cipher):
            value=report(service,db,cipher)
            row=db.execute("SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources WHERE slot='runpod'").fetchone()
            self.assertEqual(row[1],2)
            self.assertEqual(resources._open(cipher,row),replacement.encode("ascii"))
            self.assertIs(self.pool.local.connection,db)
            self.assertFalse(db.autocommit)
            self.assertEqual(db.info.transaction_status,TransactionStatus.INTRANS)
            observed.append(tuple(db.execute("SELECT * FROM studio_resources WHERE slot='runpod'").fetchone()))
            return value
        def revoke_after_read(current):
            authorize(current)
            if observed and not revoked:
                with ThreadPoolExecutor(1) as worker:
                    worker.submit(self.service.identity.logout,token).result(timeout=5)
                self.assertIsNone(self.service.identity.validate(token))
                revoked.append(True)
        with patch.object(resources,"_report",side_effect=inspect), \
                patch.object(resources,"_authorize",side_effect=revoke_after_read):
            reply=self.edit("save","runpod",1,value=replacement)
        self.assertEqual(len(observed),1)
        self.assertEqual(revoked,[True])
        self.assertIsNone(self.service.identity.validate(token))
        if reply.status_code==200:
            self.assertEqual(saved(),observed[0])
            self.assertNotEqual(saved(),before)
            self.fail("Local resource mutation committed after the exact owner session was revoked.")
        self.assertEqual(reply.status_code,428,reply.text)
        self.assertEqual(saved(),before)
        self.assertNotIn(replacement,reply.text)
        self.login()
        self.assertEqual(self.edit("reveal","runpod",1).json()["value"],self.code)
        result=self.edit("save","runpod",1,value=replacement)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["providers"]["runpod"]["revision"],2)
        self.assertEqual(self.edit("reveal","runpod",2).json()["value"],replacement)

    def test_resource_check_revoked_after_key_lookup_never_calls_provider(self):
        self.login()
        self.assertEqual(self.edit("save","runpod",value=self.code).status_code,200)
        token=self.client.cookies[cloud.SESSION]
        locked=resources._locked
        def revoke_after_lookup(*args,**kwargs):
            row=locked(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return row
        with patch.object(resources,"_locked",side_effect=revoke_after_lookup), \
                patch.object(resources,"_probe") as probe:
            reply=self.edit("check","runpod",1)
        self.assertEqual(reply.status_code,428)
        probe.assert_not_called()
        self.assertNotIn(self.code,reply.text)

    def test_pair_report_expire_rotate_revoke_and_restart(self):
        self.assertEqual(self.send("sr_"+"a"*43).status_code,403)
        self.login()
        self.assertEqual(self.inventory().json()["servers"],{})
        first=self.edit()
        self.assertEqual(first.status_code,200)
        self.assertRegex(self.slot,r"^server-[0-9a-f]{16}$")
        self.assertEqual(first.json()["servers"][self.slot]["label"],"Shared build server")
        self.assertEqual(first.json()["servers"][self.slot]["mode"],"reporter")
        duplicate=self.edit(slot="new",label="shared BUILD server")
        self.assertEqual(duplicate.status_code,409)
        self.assertIn("no-store",first.headers["cache-control"])
        token=first.json()["token"]
        self.assertRegex(token,r"^sr_[\w-]{43}$")
        self.assertNotIn(token,self.inventory().text)
        with self.pool.connection() as db:
            sealed=db.execute("SELECT sealed FROM studio_resources WHERE slot=%s",(self.slot,)).fetchone()[0]
            self.assertNotIn(token.encode(),sealed)
            self.assertNotIn(sha256(token.encode()).digest(),sealed)
        self.assertEqual(self.edit().status_code,409)
        self.assertEqual(self.send(token,client=self.client).status_code,403)
        self.assertEqual(self.send(token,slot="server-"+"f"*16).status_code,403)
        self.assertEqual(self.send(token).content,b'{"ok":true}')
        self.client=self.cold(self.client)
        report=self.inventory().json()["servers"][self.slot]
        self.assertTrue(report["online"])
        self.assertEqual(report["metrics"]["ram_available_mib"],6400)
        self.assertEqual(report["hostname"],"private-node")
        self.assertNotIn("private-node",self.client.get(API+"snapshot").text)
        self.assertEqual(self.open().get(API+"resources",headers={"Authorization":"Bearer "+token}).status_code,401)
        with self.pool.connection() as db:
            db.execute("UPDATE studio_resources SET last_seen=clock_timestamp()-interval '91 seconds'")
        report=self.inventory().json()["servers"][self.slot]
        self.assertFalse(report["online"])
        self.assertEqual(report["metrics"],{})
        self.assertNotIn("load100",str(resources.capacity(self.service)))
        again=self.edit(revision=1).json()
        self.assertNotEqual(token,again["token"])
        self.assertIsNone(again["servers"][self.slot]["last_seen"])
        self.assertEqual(self.send(token).status_code,403)
        self.assertEqual(self.send(again["token"]).status_code,200)
        state=self.edit("revoke",revision=2).json()["servers"]
        self.assertEqual(state,{})
        self.assertEqual(self.send(again["token"]).status_code,403)
        self.assertEqual(resources.capacity(self.service)["items"],[])

    def test_new_pairing_never_reuses_a_revoked_server_identity(self):
        self.login()
        with patch.object(resources.hosts.secrets,"token_hex",return_value="1"*16):
            old=self.edit()
        self.assertEqual(old.status_code,200)
        retired=self.slot
        self.assertEqual(self.edit("revoke",revision=1).json()["servers"],{})
        with patch.object(resources.hosts.secrets,"token_hex",side_effect=["1"*16,"2"*16]) as random_id:
            newer=self.edit(slot="new")
        self.assertEqual(newer.status_code,200)
        self.assertEqual(self.slot,"server-"+"2"*16)
        self.assertEqual(random_id.call_count,2)
        self.assertEqual(self.send(old.json()["token"],slot=retired).status_code,403)
        self.assertEqual(self.send(newer.json()["token"]).status_code,200)
        self.assertTrue(self.inventory().json()["servers"][self.slot]["online"])
        self.assertEqual([item["slot"] for item in resources.capacity(self.service)["items"]],[self.slot])

    def test_actual_named_servers_fill_capacity_without_default_reservations(self):
        self.login()
        slots=[]
        for i in range(32):
            created=self.edit(slot="new",label=f"Shared host {i}")
            self.assertEqual(created.status_code,200,created.text)
            slots.append(self.slot)
        self.assertEqual(len(set(slots)),32)
        self.assertEqual(set(self.inventory().json()["servers"]),set(slots))
        self.assertEqual(self.edit(slot="new",label="One too many").status_code,409)
        self.assertEqual(self.edit(slot=slots[0],revision=1).status_code,200)
        self.assertEqual(self.edit("revoke",slot=slots[0],revision=2).status_code,200)
        created=self.edit(slot="new",label="Replacement host")
        self.assertEqual(created.status_code,200)
        self.assertNotIn(self.slot,slots)
        final=self.inventory().json()["servers"]
        self.assertEqual(set(final),set(slots[1:])|{self.slot})
        self.assertEqual(self.edit(slot="new",label="Still full").status_code,409)

    def test_paired_reporter_has_no_job_lane_or_rental_reads(self):
        from studio import org_store, org_cost_sources
        from tests.native_pg_metrics import trace_statements
        self.login()
        token=self.edit().json()["token"]
        self.assertEqual(self.send(token,offer=True).status_code,400)
        retired=self.open().post(API+"batch",json={"slot":self.slot},
                                  headers={"Authorization":"Bearer "+token})
        self.assertEqual(retired.status_code,404)
        self.assertEqual(self.send(token).status_code,200)
        with trace_statements() as resource_reads:
            snapshot=self.inventory().json()
        self.assertNotIn("compute",snapshot)
        server=snapshot["servers"][self.slot]
        self.assertTrue(server["online"])
        self.assertEqual(server["metrics"]["cores"],4)
        self.assertFalse(server["available"])
        self.assertFalse(any("FROM org_compute " in q or "org_compute_policy" in q or "org_rentals" in q for q in resource_reads))
        with org_store.database(self.service.swarm.db_path) as db:
            for retired in ("org_rentals","org_compute","org_compute_policy"):
                self.assertFalse(db.table_exists(retired))
            self.assertFalse(db.execute("SELECT 1 FROM org_compute_hosts").fetchone())
            with trace_statements() as cost_reads:
                list(org_cost_sources.measured(db,int(time.time()),{}))
        self.assertFalse(any("org_rentals" in q or "org_compute" in q for q in cost_reads))

    def test_reporting_accepts_only_bounded_numeric_totals(self):
        self.login()
        token=self.edit().json()["token"]
        for extra in (dict(command="test"),dict(slot="runpod"),dict(last_seen=1),dict(hostname="external.com"),
                      dict(cores=True),dict(ram_available_mib=-1),dict(load100=2**39),dict(disk_free_mib=80000),
                      dict(disk_total_mib=0),dict(metric="read"),dict(cores=0)):
            with self.subTest(extra=extra):
                self.assertEqual(self.send(token,**extra).status_code,400)
        self.assertFalse(self.inventory().json()["servers"][self.slot]["online"])

    def test_limited_capacity_reading_never_discloses_resource_secrets(self):
        self.login()
        token=self.edit().json()["token"]
        self.assertEqual(self.edit("save","clore",value=self.code).status_code,200)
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
        self.assertEqual(self.edit("save","clore",value=self.code).status_code,200)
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
            replies=list(pool.map(lambda c:self.edit(slot="new",client=c),[self.client,other]))
        self.assertEqual(sorted(r.status_code for r in replies),[200,409])
        winner=next(r.json()["token"] for r in replies if r.status_code==200)
        self.assertEqual(self.send(winner).status_code,200)

    def test_provider_encryption_and_read_only_probes(self):
        self.login()
        for slot in ("runpod","clore"):
            item=self.edit("save",slot,value=self.code)
            self.assertEqual(item.status_code,200)
            self.assertNotIn(self.code,item.text)
            self.assertTrue(item.json()["providers"][slot]["hint"].endswith("test"))
            with self.pool.connection() as db:
                cipher=db.execute("SELECT sealed FROM studio_resources WHERE slot=%s",(slot,)).fetchone()[0]
                self.assertNotIn(self.code.encode(),cipher)
            self.client=self.cold(self.client)
            self.assertEqual(self.edit("reveal",slot,1).json()["value"],self.code)
            self.assertEqual(self.edit("save",slot,value=self.code).status_code,409)
            self.assertEqual(self.edit("remove",slot).status_code,409)
            runpod=slot=="runpod"
            field="pods" if runpod else "orders"
            body={field:[{"private":self.code}], "pagination":{"hasNextPage":True}} if runpod else {
                "code":0,field:[{"sensitive":"hidden-field"}]}
            with patch.object(resources,"HTTPSConnection") as https:
                res=MagicMock(status=200)
                res.read.return_value=json.dumps(body).encode()
                https.return_value.getresponse.return_value=nullcontext(res)
                reply=self.edit("check",slot,1)
                self.assertEqual(reply.json()["check"],{"status":"ok","count":1,"more":runpod})
                self.assertNotIn(self.code,reply.text)
                self.assertNotIn("hidden-field",reply.text)
                https.assert_called_once_with("api.runpod.io" if runpod else "api.clore.ai",timeout=6)
                headers={"Accept":"application/json",**({"Authorization":"Bearer "+self.code}
                        if runpod else {"auth":self.code})}
                https.return_value.request.assert_called_once_with("GET","/v2/pods" if runpod else "/v1/my_orders",
                                                                 headers=headers)
                for status,expected in ((302,"unavailable"),(403,"denied"),(429,"unavailable"),(200,"unavailable")):
                    res.status=status
                    res.read.return_value=b'{"code":1,"orders":[]}'
                    self.assertEqual(self.edit("check",slot,1).json()["check"],{"status":expected})
                https.return_value.request.side_effect=TimeoutError(self.code)
                reply=self.edit("check",slot,1)
                self.assertNotIn(self.code,reply.text)
                self.assertEqual(reply.json()["check"],{"status":"unavailable"})
            self.assertFalse(self.edit("remove",slot,1).json()["providers"][slot]["configured"])
            self.assertIsNone(self.edit("reveal",slot,2).json()["value"])

    def test_check_revalidates_revision_after_provider_returns(self):
        self.login()
        self.edit("save","clore",value=self.code)
        def remove(*_):
            self.assertEqual(self.edit("remove","clore",1).status_code,200)
            return {"status":"ok","count":0}
        with patch.object(resources,"_probe",side_effect=remove):
            self.assertEqual(self.edit("check","clore",1).status_code,409)
