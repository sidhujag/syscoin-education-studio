"""End-to-end synthetic dispatch. No account access or real orders."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
import json
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply
from studio import cloud_rental as rental, cloud_resources, cloud_tensor, org_compute as pool, org_store


MARKET=dict(code=0,my_servers=[10],servers=[
    dict(id=i,rented=i==11,mrl=48,specs=dict(gpu="1x NVIDIA GeForce RTX 3090",gpuram=24,ram=64),
         price=dict(on_demand=dict(usd=price))) for i,price in [(10,1),(11,2),(13,24),(18,12)]])
GPU=dict(action="gpu",purpose="Stress test the public count model",job=0,
         program='[["normal",10000000,1],["gt","$0",1.5],["mean","$1"]]')
CPU=dict(action="cpu",purpose="Check a public counter",program="print(sum(range(1000)))",job=0)


class Compute(TestCase):
    def setUp(self):
        f=self.f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.transport
        f.setUp()
        self.owner=f.owner
        self.worker=f.worker
        self.path=f.owner.swarm.db_path
        self.orders=[]
        self.choice=GPU
        self.key="clore-"+sha256(b"simulated only").hexdigest()
        pairing=f.action("resource",slot="faucet",action="pair",revision=0)
        self.pair=pairing["token"]
        # Pairing uses the database clock. Freeze the reporter and worker
        # together, no earlier than the revision their first sample targets.
        self.now=f.now=max(f.now,pairing["servers"]["faucet"]["updated_at"])
        self.enterContext(patch.object(cloud_resources,"time")).time.return_value=self.now
        self.f.action("resource",slot="clore",action="save",value=self.key,revision=0)
        self.enterContext(patch.object(rental,"_http",side_effect=self.provider))
        self.balance=self.enterContext(patch.object(rental,"_clore_balance",return_value=Decimal("5.00")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))

    def provider(self,key,body=None):
        self.assertEqual(key,self.key)
        if body is None:
            return MARKET
        self.orders.append(body)
        return {"code":0}

    def transport(self,*a,**kw):
        conn=dispatch.SharedDispatch.transport(self.f,*a,**kw)
        send=conn.request.side_effect
        def send_work(method,path,*,body,headers):
            send(method,path,body=body,headers=headers)
            self.packet=json.loads(body)
            document=json.loads(conn.getresponse.return_value.getvalue())
            item=document["output"][-1]["content"][0]
            item["text"]=json.dumps(dict(json.loads(item["text"]),compute=self.choice))
            conn.getresponse.return_value=reply(document)
        conn.request.side_effect=send_work
        return conn

    def allow(self,budget="1",revision=0):
        return self.f.action("compute",revision=revision,action="allow",key_revision=1,
                             confirm_spend=True,currency="usd",budget=budget)

    def state(self):
        return self.f.action("resources")["compute"]

    def run_agent(self):
        self.f.start(50)
        self.assertTrue(self.f.tick(self.worker))
        self.assertNotIn(self.key,str(self.packet))
        self.assertNotIn(self.pair,str(self.packet))
        self.assertEqual([(job["actor"],job["state"]) for job in self.state()["jobs"]],
                         [("coordinator","queued")])

    def tick(self,seconds=1):
        rental.tick(self.worker,clock=lambda:self.now+seconds)

    def gpu(self,data=None,seconds=6):
        token=self.orders[0]["env"]["STUDIO_LEASE"]
        return rental.exchange(self.worker,token,data or {},clock=lambda:self.now+seconds)

    def test_real_dispatch_selection_reconnect_and_shared_receipt(self):
        self.allow()
        self.run_agent()
        self.tick()
        self.worker=self.f.cold()
        self.tick()
        self.assertEqual(len(self.orders),1)
        order=self.orders[0]
        self.assertEqual((order["renting_server"],order["required_price"],order["rental_hours"]),(18,12,1))
        self.assertEqual(order["ports"],{})
        self.assertFalse(order["auto_renew"])
        self.assertNotIn(self.key,str(order))
        self.assertNotIn(GPU["purpose"],str(order))
        self.assertNotIn("STUDIO_LEASE",str(self.state()))
        self.assertNotIn(order["env"]["STUDIO_LEASE"],str(self.state()))
        self.assertEqual(self.state()["leases"][0]["state"],"ordered")
        self.assertEqual(Decimal(self.state()["leases"][0]["amount"]),Decimal("0.625"))
        self.assertEqual(self.gpu(),dict(ok=True,job=1,program=GPU["program"]))
        self.assertEqual(self.gpu(),{"ok":True})
        with self.assertRaises(ValueError):
            self.gpu(dict(job=1,output='["private"]'))
        result=dict(job=1,output="[0.066]")
        self.assertTrue(self.gpu(result)["ok"])
        self.assertTrue(self.gpu(result)["ok"])
        with self.assertRaises(PermissionError):
            self.gpu(dict(job=1,output="[0.9]"))
        self.assertEqual(self.state()["jobs"][0]["state"],"completed")
        self.assertEqual(self.state()["jobs"][0]["environment"]["image"],order["image"])
        with org_store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_notes WHERE source='Compute receipt'").fetchone()[0],1)
            for actor in ("engineering","marketing","community","developers","design","community-spanish"):
                person=org_store.member(db,actor)
                context={}
                schema={"properties":{},"required":[]}
                pool.attach(db,person,self.now+10,context,schema)
                self.assertEqual(context["compute_pool"]["recent"][0]["output"],"[0.066]")
                self.assertNotIn(GPU["program"],str(context))
                self.assertIn("gpu",schema["properties"]["compute"]["properties"]["action"]["enum"])
        with self.assertRaises(PermissionError):
            self.gpu(seconds=3602)

    def test_simultaneous_workers_share_one_order(self):
        self.allow("")
        self.run_agent()
        rendezvous=Barrier(2)
        def purchase(key,body=None):
            if body is None:
                rendezvous.wait(timeout=8)
            return self.provider(key,body)
        with patch.object(rental,"_http",side_effect=purchase),ThreadPoolExecutor(2) as workers:
            list(workers.map(lambda s:rental.tick(s),[self.worker,self.owner]))
        self.assertEqual(len(self.orders),1)
        self.assertEqual(len(self.state()["leases"]),1)

    def test_unknown_lost_post_keeps_reservation_without_retry(self):
        self.allow()
        self.run_agent()
        def uncertain(*args):
            result=self.provider(*args)
            if len(args)>1:
                raise TimeoutError()
            return result
        with patch.object(rental,"_http",side_effect=uncertain):
            self.tick()
            self.worker=self.f.cold()
            self.tick(240)
        self.assertEqual(len(self.orders),1)
        self.assertEqual(self.state()["leases"][0]["state"],"uncertain")
        self.assertIn("reserved",self.state()["issue"])
        self.assertEqual(self.gpu(seconds=241)["job"],1)
        self.assertEqual(self.state()["leases"][0]["state"],"online")

    def test_budget_before_reservation_and_revoke_during_quote(self):
        self.allow("0.624")
        self.run_agent()
        self.tick()
        self.assertFalse(self.orders)
        self.assertIn("budget",self.state()["issue"])
        self.assertEqual(self.state()["leases"],[])

    def test_account_replaced_while_quoting(self):
        self.allow()
        self.run_agent()
        def replace(key):
            self.f.action("resource",slot="clore",action="save",revision=1,value="new"+self.key)
            return MARKET
        with patch.object(rental,"_http",side_effect=replace):
            self.tick()
        self.assertEqual(self.orders,[])
        self.assertFalse(self.state()["enabled"])
        self.assertEqual(self.state()["jobs"][0]["state"],"cancelled")

    def test_owner_stop_during_quote_and_restart(self):
        self.allow()
        self.run_agent()
        def stop(key):
            self.f.stop()
            return MARKET
        with patch.object(rental,"_http",side_effect=stop):
            self.tick()
        self.f.start(50)
        self.tick()
        self.assertFalse(self.orders)
        self.assertEqual(self.state()["jobs"][0]["state"],"cancelled")

    def test_disable_blocks_even_a_previously_ordered_machine(self):
        self.allow()
        self.run_agent()
        self.tick()
        self.f.action("compute",action="disable",revision=1)
        self.assertEqual(self.gpu(),{"stop":True})

    def test_owned_offer_runs_without_paid_account_and_revoke_rejects_result(self):
        cloud_resources.reporter(self.owner,"heartbeat",self.pair,{"slot":"faucet","offer":True})
        self.choice=CPU
        self.run_agent()
        self.tick()
        self.assertFalse(self.orders)
        def batch(**more):
            return cloud_resources.reporter(self.worker,"batch",self.pair,{"slot":"faucet",**more})
        image="sha256:"+"1"*64
        self.assertEqual(batch(image=image),dict(ok=True,job=1,program=CPU["program"]))
        self.assertEqual(batch(),{"ok":True})
        self.assertEqual(batch(job=1,output="499500"),{"ok":True})
        self.assertEqual(self.state()["jobs"][0]["output"],"[499500]")
        self.assertEqual(self.state()["jobs"][0]["environment"]["image"],image)
        self.f.action("resource",action="revoke",slot="faucet",revision=1)
        with self.assertRaises(PermissionError):
            batch(job=1,output="499500")

    def test_offer_withdrawal_stops_new_work_and_late_receipt_preserves_pair(self):
        def offer(value):
            cloud_resources.reporter(self.owner,"heartbeat",self.pair,{"slot":"faucet","offer":value})
        def batch(**more):
            return cloud_resources.reporter(self.worker,"batch",self.pair,{"slot":"faucet",**more})
        offer(True)
        self.choice=CPU
        self.run_agent()
        offer(False)
        self.assertEqual(self.state()["hosts"],0)
        self.assertEqual(batch(),{"stop":True})
        self.assertEqual(batch(image="sha256:"+"a"*64),{"stop":True})
        offer(True)
        self.assertEqual(batch()["job"],1)
        offer(False)
        with patch.object(cloud_resources.time,"time",return_value=self.now+151):
            self.assertEqual(batch(job=1,output="499500"),{"ok":True,"expired":True})
        self.assertEqual(self.state()["jobs"][0]["state"],"unknown")
        offer(True)
        self.assertEqual(batch(),{"ok":True})

    def test_graph_data_only(self):
        for steps in ([["range",100000001]], [["call","evil"]], [["sum","$0"]],
                      [["normal",20,1],["values",[1,2]],["mul","$0","$1"]],
                      [["values",[False]]], [["pack","token"]], [["range",100]]):
            with self.assertRaises(ValueError):
                cloud_tensor.validate(steps)
        self.assertEqual(cloud_tensor.validate(json.loads(GPU["program"])),1)

    def setup_pod(self,*,funds=5,mode="PREPAID",budget="2",revision=0):
        self.pod_requests=[]
        self.f.action("resource",slot="runpod",action="save",value="pod-"+self.key,revision=0)
        self.f.action("compute",action="allow",provider="runpod",revision=revision,
                      confirm_spend=True,key_revision=1,budget=budget,currency="usd")
        def handler(key,method,path,body=None):
            if key!="pod-"+self.key:
                raise ValueError()
            self.pod_requests.append((method,path,body))
            if method=="POST":
                return dict(id="fixture-id",name=body["name"],cost=.4,stopAt=body["stopAt"],
                            restarts=body["restarts"])
            if method=="DELETE":
                return {}
            if path=="billing/balance":
                return dict(balanceAmount=funds,billingMode=mode)
            if path.startswith("catalog/cpus?"):
                return dict(cpus=[dict(id="cpu5c",vcpu=dict(min=2,max=32),ramGbPerVcpu=ram,
                    maxContainerDiskGbPerVcpu=8,price=dict(securePerVcpu=.05),availability="HIGH") for ram in [2,4]])
            if path.startswith("catalog/gpus?"):
                return dict(gpus=[dict(id="NVIDIA "+gpu,availability=stock,manufacturer="NVIDIA",
                           secure=True,memory=mem,price=dict(secure=price)) for gpu,price,mem,stock in
                       [("fixture",.4,24,"MEDIUM"),("small",.2,4,"HIGH"),("none",.05,24,"NONE")]])
            raise ValueError()
        self.remote=handler
        self.enterContext(patch.object(rental.cloud_runpod,"request",side_effect=handler))

    def test_cheapest_prepaid_offer_full_stop_and_no_secrets(self):
        self.allow()
        self.setup_pod(revision=1)
        self.choice={**GPU,"action":"gpu-large"}
        self.run_agent()
        self.tick()
        self.assertEqual(self.orders,[])
        self.assertEqual([m for m,_,_ in self.pod_requests],["GET","GET","POST"])
        body=self.pod_requests[-1][-1]
        self.assertEqual(body["gpu"]["id"],"NVIDIA fixture")
        self.assertNotIn("mounts",body)
        self.assertFalse(body["startSsh"])
        self.assertEqual(body["ports"],[])
        self.assertEqual(body["restarts"],dict(policy="NEVER",terminateOnExit=True))
        self.assertNotIn(self.key,str(body))
        self.assertNotIn(GPU["purpose"],str(body))
        token=body["env"]["STUDIO_LEASE"]
        self.assertNotIn(token,str(self.state()))
        self.assertNotIn(token,str(self.packet))
        self.assertEqual(self.state()["leases"][0]["amount"],"0.41")
        def pod(data,seconds=10):
            return rental.exchange(self.f.cold(),token,data,clock=lambda:self.now+seconds)
        self.assertEqual(pod({})["job"],1)
        self.assertTrue(pod({"job":1,"output":"[0.05]"})["ok"])
        self.assertEqual(pod({}),{"ok":True})
        self.assertTrue(pod({},55)["stop"])
        self.assertEqual(self.state()["leases"][0]["state"],"stopping")
        self.assertEqual(self.state()["jobs"][0]["output"],"[0.05]")
        with self.assertRaises(PermissionError):
            pod({})

    def test_empty_runpod_account_uses_verified_clore(self):
        self.allow()
        self.setup_pod(revision=1,funds=0)
        self.run_agent()
        self.tick()
        self.assertEqual(self.state()["leases"][0]["provider"],"clore")
        self.assertEqual([m for m,_,_ in self.pod_requests],["GET"])

    def test_prepaid_only_not_postpaid(self):
        self.setup_pod(mode="POSTPAID")
        self.run_agent()
        self.tick()
        self.assertFalse(self.state()["leases"])
        self.assertFalse(self.orders)
        self.assertEqual(len(self.pod_requests),1)

    def test_pod_budget_and_key_rotation(self):
        self.setup_pod(budget="0.10")
        self.run_agent()
        self.tick()
        self.assertFalse(self.state()["leases"])
        self.assertFalse(self.orders)
        self.assertEqual([m for m,_,_ in self.pod_requests],["GET","GET"])
        self.f.action("resource",slot="runpod",action="remove",revision=1)
        self.assertFalse(self.state()["runpod"])
        self.assertEqual(self.state()["jobs"][0]["state"],"cancelled")

    def test_cpu_order_lost_receipt_is_never_retried(self):
        self.setup_pod()
        self.choice={**GPU,"action":"cpu-large"}
        self.run_agent()
        def lost(*args):
            result=self.remote(*args)
            if args[1]=="POST":
                raise TimeoutError()
            return result
        with patch.object(rental.cloud_runpod,"request",side_effect=lost):
            self.tick()
            self.worker=self.f.cold()
            self.tick(300)
        self.assertEqual(self.state()["leases"][0]["state"],"uncertain")
        self.assertEqual([m for m,_,_ in self.pod_requests].count("POST"),1)
        body=self.pod_requests[-1][-1]
        self.assertEqual(body["cpu"],dict(id="cpu5c",vcpuCount=8))
        self.assertNotIn("gpu",body)

    def test_pod_quote_changed_releases_only_verified_creation(self):
        self.setup_pod()
        self.run_agent()
        def changed(*args):
            result=self.remote(*args)
            if args[1]=="POST":
                result["cost"]=.8
            return result
        with patch.object(rental.cloud_runpod,"request",side_effect=changed):
            self.tick()
            self.tick(200)
        self.assertEqual(self.state()["leases"][0]["state"],"released")
        self.assertEqual(self.state()["jobs"][0]["state"],"failed")
        self.assertEqual(self.pod_requests[-1][:2],("DELETE","pods/fixture-id"))
        self.assertEqual(len(self.pod_requests),4)

    def test_clore_minimum_balance_and_failed_lookup_prevent_orders(self):
        self.allow()
        self.run_agent()
        self.balance.return_value=Decimal(".98")
        self.tick()
        self.balance.side_effect=TimeoutError()
        self.tick(200)
        self.assertEqual(self.orders,[])
        self.assertEqual(self.state()["leases"],[])

    def test_runpod_early_callback_and_delayed_exit(self):
        self.setup_pod()
        self.run_agent()
        receipts=[]
        def delayed(key,method,path,body=None):
            if path=="pods/fixture-id":
                return receipts.pop(0)
            if method=="POST":
                self.assertEqual(rental.exchange(self.worker,body["env"]["STUDIO_LEASE"],{},
                    clock=lambda:self.now+2),{"ok":True})
            return self.remote(key,method,path,body)
        with patch.object(rental.cloud_runpod,"request",side_effect=delayed):
            self.tick()
            token=self.pod_requests[-1][2]["env"]["STUDIO_LEASE"]
            def poll(at,data=None):
                return rental.exchange(self.worker,token,data or {},clock=lambda:self.now+at)
            self.assertEqual(poll(4)["job"],1)
            poll(8,{"job":1,"output":"[0.5]"})
            self.assertEqual(poll(10),{"ok":True})
            self.assertTrue(poll(60)["stop"])
            with org_store.database(self.worker.swarm.db_path,write=True) as db:
                who=org_store.member(db,"engineering")
                ctx={}
                pool.attach(db,who,self.now+65,ctx,{"properties":{},"required":[]})
                pool.stage(db,who,4,self.now+65,ctx,dict(GPU,action="gpu-large"))
            receipts.extend([dict(id="fixture-id",status="RUNNING"),dict(id="other",status="TERMINATED"),
                             dict(id="fixture-id",status="TERMINATED")])
            self.worker=self.f.cold()
            for at in (70,91,92,122):
                self.tick(at)
                self.assertEqual(len(self.state()["leases"]),1)
            self.tick(153)
            self.assertFalse(receipts)
            self.assertEqual([row["state"] for row in self.state()["leases"]],["ordered","released"])
