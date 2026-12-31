"""Signed outside workers and the real service queue. All transport stays in this process."""
import json
import os
from psycopg import IntegrityError
from unittest import TestCase, skipUnless
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from studio import agent_arrival, cloud_assembly, cloud_learning, cloud_requests, cloud_services
from studio import org_formation, org_grants, org_peer_resources, org_peer_services, org_private_records
from studio import org_store, organization
from studio.agent_store import digest
from tests.peer_workspace import PeerWorkspace, peer_workspace
from tests.native_pg_metrics import measure_reads,index_exists
from tests.independent_fixtures import current
from tests.test_org_requests import PowerLoss, profile


_KEY = "synthetic-only-service-fixture"


class SignedServices(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
            self.addCleanup(guard.assert_not_called)
        # Actual worker callbacks reopen the original HTTPS placement. The
        # offline transport must label it before the signed enrollment.
        origin=agent_arrival.https("https://peers.example.invalid").studio_origin
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",origin,create=True))
        self.w = w = self.enterContext(peer_workspace())
        self.actor = w.members[0]
        self.deployment = w.service.config.deployment
        self.number = 0
        with w.db() as db:
            ctl = org_store.settings(db)
            self.parent = org_store.member(db, self.actor)["parent_id"]
        swarm = w.service.swarm
        self.assertNotIn("enabled",ctl.keys())
        swarm.org_shutdown.clear()
        self.enterContext(patch.object(swarm, "org_api_request", side_effect=AssertionError("No hosted inference.")))
        self.addCleanup(swarm.org_api_request.assert_not_called)
        w.service.vault.metadata = lambda: dict(configured=False, revision=2)
        self.enterContext(patch.dict(os.environ, {"STUDIO_CONNECTION_SAMPLE_KEY": _KEY}))
        self.connection()
        self.transport = self.enterContext(patch.object(cloud_services, "_exchange",
            return_value=(200, b'{"state":"worker-only","ignored":"hidden","cost":25}')))

    def connection(self, action="service_read", **extra):
        spec = dict(profile(action), **extra)
        if action == "service_compute":
            path = spec["spec"]["paths"]["/items/{id}"]
            path["post"] = path.pop("get")
        os.environ["CLOUD_SERVICE_CONNECTIONS"] = json.dumps([spec])

    def share(self, enabled=True, goal=None):
        service = self.w.service
        args = dict(action="access", enabled=enabled, goal=goal or self.w.goal,
                    preview=cloud_assembly.status(service)["access"]["preview"])
        return cloud_assembly.change(service, args, authorize=lambda: True)

    def permission(self, *, deployment=None, team=False):
        build = self.deployment if deployment is None else deployment
        with self.w.db() as db:
            board = cloud_learning.view(db, self.w.now, deployment=build)
        target, = [t for t in board["targets"] if t["action"] in org_grants.SERVICE_ACTIONS]
        self.number += 1
        extra = {"managed": True} if target["action"] in org_grants.MANAGED_SERVICES else {}
        return dict(action="grant", actor=self.parent if team else self.actor, team=team,
                    target=target["target"], operation=target["action"], max_micros=80, limit_micros=120,
                    day_limit=3, expires_at=self.w.now + 3600, evidence="Current receipt",
                    remedy="Inspect an unresolved attempt", confirm=True, scope=board["scope"],
                    request_id="approval-" + str(self.number), **extra)

    def approve(self, permission=None, *, deployment=None):
        build = self.deployment if deployment is None else deployment
        data = permission or self.permission(deployment=build)
        with self.w.db(write=True) as db:
            self.approved = cloud_learning.decide(db, self.w.now, data, deployment=build)["result"]
        return self.approved

    def revoke(self):
        return self.approve(dict(self.approved, action="revoke", request_id="cancel-" + str(self.number)))

    def call(self, data, *, index=0, transport=None):
        reply = agent_arrival.call(self.w.reopen(index), "resource", data, transport or self.w.transport)
        self.assertNotIn(_KEY, str(reply))
        return reply["result"]

    def denied(self, data, **options):
        with self.assertRaises(HTTPStatusError) as error:
            self.call(data, **options)
        self.assertIn(error.exception.response.status_code, (403, 409))

    def menu(self, index=0):
        return self.call(dict(action="services"), index=index)

    def prepare(self):
        self.share()
        self.approve()
        menu = self.menu()
        service, = menu["services"]
        self.assertEqual((service["grant_id"], service["remaining"], service["available_micros"]),
                         (self.approved["id"], 3, 120))
        args = dict(action="preview", grant=menu["grant"], grant_id=service["grant_id"],
                    revision=service["revision"], target=service["target"], method="check",
                    arguments=dict(id="private-input"), purpose="Verify the release candidate.")
        preview = self.call(args)
        self.assertEqual(preview["max_micros"], 80)
        self.assertFalse(self.tick())
        self.transport.assert_not_called()
        self.lookup = dict(action="result", operation="release-1", grant=menu["grant"])
        self.request = dict(args, action="request", digest=preview["digest"], operation="release-1")

    def tick(self):
        return cloud_requests.tick(self.w.service, lambda: self.w.now)

    def usage(self):
        with self.w.db() as db:
            return tuple(org_grants._usage(db, self.w.now, self.approved["id"]))

    def test_service_named_launch_workers_keeps_its_own_form_and_receipt(self):
        from studio import agent_resource_turn, agent_shared
        service = profile("service_read")
        service["spec"]["paths"]["/items/{id}"]["get"]["operationId"] = "launch_workers"
        service["allow"]["launch_workers"] = service["allow"].pop("check")
        self.connection(**service)
        self.share()
        self.approve()
        entries = agent_shared.menu(self.w.reopen(0), self.w.transport, public=False, owner=True)
        entry, = (e for e in entries if e["method"] == "launch_workers")
        offer=agent_resource_turn._Use({entry["key"]: entry}, {}, {}, 0, 0, "scope")
        self.assertNotIn("request workers",offer.native_instructions())
        tool,=offer.native_contract()
        self.assertEqual(tool["name"],"use_resource")
        self.assertEqual(tool["parameters"]["properties"]["arguments_json"],{"type":"string"})

        def submit(offer):
            return agent_shared.use(self.w.reopen(0), self.w.transport, offer, "Review the release.",
                                    dict(id="sample"), "release", current=lambda db: True, owner=True)

        self.assertEqual(submit(dict(entry, kind="host"))["state"], "held")
        self.assertFalse(self.tick())
        queued = submit(entry)
        self.assertEqual(queued["state"], "waiting")
        self.assertTrue(self.tick())
        receipt = submit(entry)
        self.assertEqual(receipt["job"], queued["job"])
        self.assertEqual(receipt["response"], {"state": "worker-only"})
        self.assertNotIn("owner_report", receipt)
        self.assertEqual(submit(entry), receipt)
        self.transport.assert_called_once()


    def _independent_service_requests(self, action, maximum):
        rule=dict(action=action,fields=["state"],max_micros=maximum)
        if maximum:
            rule["spent_field"]="cost"
        self.connection(action,allow={"check":rule})
        self.share()
        requests=[]
        for index,actor in enumerate(self.w.members):
            self.approve(dict(self.permission(),actor=actor,max_micros=maximum,limit_micros=3*maximum))
            menu=self.menu(index)
            service,=menu["services"]
            self.assertEqual((service["grant_id"],service["remaining"],service["available_micros"]),
                             (self.approved["id"],3,3*maximum))
            args=dict(action="preview",grant=menu["grant"],grant_id=service["grant_id"],
                      revision=service["revision"],target=service["target"],method="check",
                      purpose="Read the current build",arguments={"id":"private-input"})
            preview=self.call(args,index=index)
            self.assertEqual(preview["max_micros"],maximum)
            requests.append(dict(args,action="request",operation="identical-read",digest=preview["digest"]))
        self.assertEqual(requests[0]["digest"],requests[1]["digest"])
        self.assertNotEqual(requests[0]["grant_id"],requests[1]["grant_id"])
        self.assertNotEqual(requests[0]["grant"],requests[1]["grant"])
        return requests

    def test_independent_zero_cost_read_can_continue_after_other_actor_unknown(self):
        first,other=self._independent_service_requests("service_read",0)
        original=self.call(first)
        self.assertEqual(original["state"],"queued")
        self.denied(dict(first,operation="another-read"))
        self.transport.side_effect=TimeoutError()
        self.assertTrue(self.tick())
        lookup=dict(action="result",operation=first["operation"],grant=first["grant"])
        unknown=self.call(lookup)
        self.assertEqual((unknown["id"],unknown["state"],unknown["spent_micros"]),
                         (original["id"],"unknown",0))
        self.denied(dict(first,operation="another-read"))
        self.assertEqual(self.call(first),unknown)
        self.denied(dict(lookup,grant=other["grant"]),index=1)
        self.transport.assert_called_once()
        # A different read also remains available under the second actor's
        # own live grant. The unknown first read does not consume its budget.
        preview=dict(other,action="preview",arguments={"id":"other-input"})
        del preview["operation"],preview["digest"]
        digest2=self.call(preview,index=1)["digest"]
        different=dict(preview,action="request",operation="different-read",digest=digest2)
        self.assertEqual(self.call(different,index=1)["state"],"queued")
        self.transport.side_effect=None
        self.assertTrue(self.tick())
        self.assertEqual(self.call(dict(action="result",grant=other["grant"],operation="different-read"),
                                  index=1)["state"],"succeeded")
        queued=self.call(other,index=1)
        self.assertEqual(queued["state"],"queued")
        self.assertNotEqual(queued["id"],original["id"])
        # The original actor still cannot repeat an unknown operation under
        # another ID. The second actor also cannot duplicate its own pending read.
        self.denied(dict(first,operation="another-read"))
        self.denied(dict(other,operation="another-read"),index=1)
        self.assertEqual(self.call(first),unknown)
        self.assertEqual(self.call(other,index=1),queued)
        self.assertTrue(self.tick())
        result=self.call(dict(action="result",grant=other["grant"],operation=other["operation"]),index=1)
        self.assertEqual((result["id"],result["state"],result["spent_micros"],result["response"]),
                         (queued["id"],"succeeded",0,{"state":"worker-only"}))
        self.assertEqual(self.call(lookup),unknown)
        self.denied(dict(first,operation="another-read"))
        # A new permission for the same actor does not clear that actor's
        # unresolved effect or permit another request ID for it.
        self.approve(dict(action="revoke",id=first["grant_id"],revision=first["revision"],
                          request_id="revoke-original-read"))
        new=self.approve(dict(self.permission(),actor=self.w.members[0],max_micros=0,limit_micros=0))
        menu=self.menu()
        self.assertNotEqual(new["id"],first["grant_id"])
        self.denied(dict(first,operation="after-grant-change",grant=menu["grant"],
                         grant_id=new["id"],revision=new["revision"]))
        self.assertEqual(self.call(dict(lookup,grant=menu["grant"])),unknown)
        self.assertEqual(self.transport.call_count,3)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_service_requests").fetchone()[0],3)

    def test_independent_zero_cost_read_can_queue_while_other_actor_pending(self):
        first,other=self._independent_service_requests("service_read",0)
        queued=self.call(first)
        independent=self.call(other,index=1)
        self.assertEqual((queued["state"],independent["state"]),("queued","queued"))
        self.assertNotEqual(queued["id"],independent["id"])
        self.denied(dict(first,operation="another-read"))
        self.denied(dict(other,operation="another-read"),index=1)
        self.assertEqual(self.call(first),queued)
        self.assertEqual(self.call(other,index=1),independent)
        self.transport.assert_not_called()
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        for index,request in enumerate((first,other)):
            result=self.call(dict(action="result",grant=request["grant"],
                                  operation=request["operation"]),index=index)
            self.assertEqual((result["state"],result["spent_micros"],result["response"]),
                             ("succeeded",0,{"state":"worker-only"}))
        self.assertFalse(self.tick())
        self.assertEqual(self.transport.call_count,2)

    def _global_paid_claim_witness(self, action):
        first,other=self._independent_service_requests(action,80)
        original=self.call(first)
        self.assertEqual(original["state"],"queued")
        self.denied(other,index=1)
        self.transport.side_effect=TimeoutError()
        self.assertTrue(self.tick())
        self.assertEqual(self.call(dict(action="result",grant=first["grant"],operation=first["operation"]))["state"],"unknown")
        self.denied(other,index=1)
        self.denied(dict(first,operation="another-read"))
        self.transport.assert_called_once()

    def test_paid_read_unresolved_claim_stays_global(self):
        self._global_paid_claim_witness("service_read")

    def test_compute_unresolved_claim_stays_global(self):
        self._global_paid_claim_witness("service_compute")

    def test_zero_cost_write_unresolved_claim_stays_global(self):
        # Shared agent SDK admission excludes writes; preserve the existing
        # owner-approved claim ledger's global write boundary directly.
        self.connection("service_write",allow={"check":dict(action="service_write",fields=["state"],max_micros=0)})
        self.share()
        grants=[]
        for actor in self.w.members:
            permission=dict(self.permission(),actor=actor,max_micros=0,limit_micros=0)
            grants.append((self.approve(permission)["id"],permission["target"]))
        self.assertEqual(grants[0][1],grants[1][1])
        target=grants[0][1]
        plan=cloud_services.prepare(target,"check",{"id":"private-input"})
        with self.w.db(write=True) as db:
            def claim(index,operation):
                return org_grants.claim(db,self.w.now,self.w.members[index],"service_write",target,operation,
                    max_micros=0,evidence=plan["digest"],grant_id=grants[index][0])
            first=claim(0,"write-first")
            self.assertTrue(first)
            self.assertIsNone(claim(1,"write-other"))
            self.assertTrue(org_grants.finish(db,self.w.now,first,"unknown",spent_micros=0))
            self.assertIsNone(claim(1,"write-other"))
        self.transport.assert_not_called()

    def test_confirmed_terminal_service_inputs_do_not_reach_the_old_transport(self):
        from studio import agent_resources
        self.prepare()
        actor=self.w.reopen(0)
        packets=[]
        def send(packet):
            packets.append(packet)
            return self.w.transport(packet)
        send.studio_origin=self.w.transport.studio_origin
        warm=agent_resources.Client(actor,send)
        arguments={k:v for k,v in self.request.items() if k not in ("action","operation","digest")}
        preview=warm.preview(**arguments)
        self.assertEqual((preview["digest"],preview["max_micros"]),(self.request["digest"],80))
        self.assertEqual(agent_arrival.call(actor,"leave",{},self.w.transport)["state"],"left")
        reopened=self.w.reopen(0)
        cold=agent_resources.Client(reopened,send)
        def local():
            with reopened.store() as db:
                return tuple(db.execute("SELECT state,serial FROM arrival_link").fetchone())
        self.assertEqual(local()[0],"left")
        for label,client in (("warm",warm),("cold",cold)):
            for kind in ("preview","request"):
                with self.subTest(client=label,action=kind):
                    before=local();count=len(packets)
                    with self.assertRaises((ValueError,HTTPStatusError)):
                        if kind=="preview":client.preview(**arguments)
                        else:client.submit(preview,operation=self.request["operation"])
                    self.assertEqual(self.usage(),(0,0,0))
                    self.assertEqual((local(),len(packets)),(before,count))
        self.transport.assert_not_called()

    def test_service_receipt_recovery_and_terminal_read_keep_original_operation(self):
        from studio import agent_resources
        self.prepare()
        packets=[];lost=True
        def send(packet):
            nonlocal lost
            packets.append(packet)
            result=self.w.transport(packet)
            if lost and packet["data"]["action"]=="request":
                lost=False
                raise TimeoutError("Synthetic lost acknowledgment after commit.")
            return result
        send.studio_origin=self.w.transport.studio_origin
        actor=self.w.reopen(0)
        warm=agent_resources.Client(actor,send)
        args={k:v for k,v in self.request.items() if k not in ("action","operation","digest")}
        preview=warm.preview(**args)
        with self.assertRaises(TimeoutError):warm.submit(preview,operation=self.request["operation"])
        cold=agent_resources.Client(self.w.reopen(0),send)
        lookup={k:v for k,v in self.lookup.items() if k!="action"}
        queued=cold.result(**lookup)
        self.assertEqual((queued["state"],self.usage()),("queued",(0,80,1)))
        self.assertEqual(cold.submit(preview,operation=self.request["operation"]),queued)
        self.assertTrue(self.tick());self.assertFalse(self.tick())
        done=cold.result(**lookup)
        self.assertEqual((done["state"],done["id"],done["spent_micros"]),("succeeded",queued["id"],25))
        self.assertEqual(done["digest"],preview["digest"])
        self.assertEqual(done["response"],{"state":"worker-only"})
        self.assertEqual(self.usage(),(25,0,1));self.transport.assert_called_once()
        self.assertEqual(agent_arrival.call(actor,"leave",{},self.w.transport)["state"],"left")
        count=len(packets)
        # Receipt lookup has no original private arguments. The server still
        # decides if a departed member may read a historical result.
        with self.assertRaises((ValueError,HTTPStatusError)):
            agent_resources.Client(self.w.reopen(0),send).result(**lookup)
        self.assertEqual(len(packets),count+1)
        self.assertEqual(packets[-1]["data"],self.lookup)
        self.assertEqual([p["data"]["action"] for p in packets],
                         ["preview","request","result","request","result","result"])
        self.transport.assert_called_once()

    def test_lost_receipt_reopens_without_a_repeat_or_model_call(self):
        self.prepare()

        attempts = []

        def lost(packet):
            attempts.append(digest(packet))
            self.w.transport(packet)
            raise TimeoutError

        lost.studio_origin=self.w.transport.studio_origin
        with self.assertRaises(TimeoutError):
            self.call(self.request, transport=lost)
        queued = self.call(self.request)
        self.assertEqual((queued["state"], self.usage()), ("queued", (0, 80, 1)))
        self.denied(dict(self.request, purpose="Different purpose"))
        self.denied(self.lookup, index=1)
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        for data in (self.lookup, self.request):
            done = self.call(data)
            self.assertEqual((done["state"], done["id"], done["digest"], done["response"], done["spent_micros"]),
                             ("succeeded", queued["id"], self.request["digest"], {"state":"worker-only"}, 25))
            self.assertEqual(len(done["receipt"]), 64)
        self.transport.assert_called_once()
        self.assertEqual(self.usage(), (25, 0, 1))
        with self.w.db() as db:
            event, = org_peer_resources.overview(db, self.parent, self.w.now)["events"]
            proof = org_peer_resources.inspect(db, self.w.now, self.parent, event["id"])
            self.assertEqual(proof["request_digest"], attempts[0])
            self.assertEqual(proof["service"]["receipt"], done["receipt"])
            for value in ("private-input", "worker-only", _KEY):
                self.assertNotIn(value, str(proof))
            self.assertIsNone(org_peer_services.status(db, self.w.now, self.w.members[1], done["id"]))
        self.revoke()
        self.assertNotIn("response", self.call(self.lookup))

    def _worker_terminal_service(self, scenario):
        from studio import agent_shared
        self.prepare()
        agent=self.w.reopen(0)
        entry=next(e for e in agent_shared.menu(agent,self.w.transport,public=False,owner=True)
                   if e["method"]=="check")
        def use():
            return agent_shared.use(self.w.reopen(0),self.w.transport,entry,self.request["purpose"],
                self.request["arguments"],"worker-terminal",current=lambda db:True,owner=True)
        queued=use()
        self.assertEqual(queued["state"],"waiting")
        key=queued["job"]
        if scenario=="withheld":
            self.transport.side_effect=lambda *a:(self.revoke(),self.transport.return_value)[1]
        elif scenario=="held":
            self.revoke()
        elif scenario=="failed":
            self.transport.return_value=(400,b'{"cost":7}')
        elif scenario=="unknown":
            self.transport.side_effect=OSError("Synthetic incomplete provider reply")
        self.assertTrue(self.tick())
        if scenario=="revoked":
            self.revoke()
        lookup=dict(self.lookup,operation="worker-terminal")
        receipt=self.call(lookup)
        outcome=use()
        expected="withheld" if scenario=="revoked" else scenario
        self.assertEqual((outcome["state"],outcome["job"],outcome["spent_micros"]),
                         (expected,key,receipt["spent_micros"]))
        self.assertEqual(receipt["state"],"succeeded" if scenario=="revoked" else scenario)
        if expected=="withheld":
            self.assertEqual(receipt["spent_micros"],25)
            self.assertEqual(len(receipt["receipt"]),64)
            self.assertIn("succeeded but the answer is unavailable",outcome["summary"])
            self.assertIn("25 USD micros",outcome["summary"])
            self.assertNotIn("response",outcome)
            self.assertNotIn("worker-only",str(outcome))
        elif expected=="succeeded":
            self.assertEqual(outcome["response"],{"state":"worker-only"})
        elif expected=="held":
            self.assertIn("held before dispatch",outcome["owner_report"])
            self.assertEqual(outcome["spent_micros"],0)
        else:
            self.assertNotIn("response",outcome)
        self.assertEqual(use(),outcome)
        self.assertFalse(self.tick())
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_service_requests").fetchone()[0],1)
        self.assertEqual(self.transport.call_count,0 if expected=="held" else 1)

    def test_worker_reports_successful_service_receipt(self):
        self._worker_terminal_service("succeeded")

    def test_worker_reports_withheld_settled_service_receipt(self):
        self._worker_terminal_service("withheld")

    def test_worker_reports_known_service_success_after_grant_revoke(self):
        self._worker_terminal_service("revoked")

    def test_worker_reports_predispatch_held_service_receipt(self):
        self._worker_terminal_service("held")

    def test_worker_reports_failed_service_receipt(self):
        self._worker_terminal_service("failed")

    def test_worker_reports_unknown_service_receipt(self):
        self._worker_terminal_service("unknown")

    def test_work_callback_resumes_same_completed_service_interpretation(self):
        from contextlib import nullcontext
        from studio import agent_cloud,agent_inference,agent_initiative,agent_models,agent_online
        from studio.agent_store import Slot
        from tests.activity_fixture import track_activity_reporters
        self.prepare()
        agent=self.w.reopen(0)
        track_activity_reporters(self, owns=lambda a:
            isinstance(a.path, Slot) and a.path.file == agent.path.file)
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route="llama:test",private=True)
            agent_inference.prefer(db,agent.actor,route="llama:test",now=self.w.now)
        agent_initiative.volunteer(agent,operation="callback-work",objective=self.w.goal,
            focus="Check the current release",calls=3,allow_paid=True,transport=self.w.transport)
        inbox=agent_online.Inbox()
        argv=["worker","--participate","3","--allow-paid-participation","--resources","all"]
        calls=[]
        job=None
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            calls.append(packet)
            if len(calls)==1:
                entry=next(e for e in packet["services"] if e["method"]=="check")
                self.assertIsNone(kw["schema"])
                self.assertIn("board_action",{t["name"] for t in kw["functions"]})
                value=agent_models.NativeTurn("",dict(id="fixture-service",name="board_action",
                    arguments=dict(choice="use_"+entry["key"],title=self.request["purpose"],
                                   text=json.dumps(self.request["arguments"]))))
            else:
                self.assertEqual(packet["service_result"],f"Request {job} completed.")
                self.assertNotIn("services",packet)
                value=agent_models.NativeTurn("Nothing further to do for this receipt.")
            return value,(20,10)
        with (patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.w.fleet(0))),
              patch.object(agent_arrival,"https",return_value=self.w.transport),
              patch.object(agent_models,"complete",side_effect=choose)):
            inbox.wake("worker","work")
            self.assertEqual(inbox.respond(argv,inbox.take()),["waiting"])
            self.assertEqual(inbox.take(),{})
            self.assertEqual(len(calls),1)
            with self.w.db() as db:
                job=db.execute("SELECT id FROM org_service_requests").fetchone()[0]
            self.assertTrue(self.tick())
            # The signed terminal service update is work-capable. Its first
            # wake observes the existing receipt, and the next one permits
            # the same optional interpretation without another service call.
            inbox.wake("worker","work")
            self.assertEqual(inbox.respond(argv,inbox.take()),["ready"])
            self.assertEqual(len(calls),1)
            with agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM peer_revisit").fetchone()[0],1)
            self.assertEqual(inbox.take(),{"worker":"work"})
            self.assertEqual(inbox.respond(argv,{"worker":"work"}),["ready"])
            self.assertEqual(len(calls),2)
            with agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM peer_revisit").fetchone()[0],0)
            self.assertEqual(inbox.take(),{"worker":"work"})
            self.assertEqual(inbox.respond(argv,{"worker":"work"}),["waiting"])
            self.assertEqual(inbox.take(),{})
        self.assertEqual(agent_initiative.status(agent,"callback-work")["calls"],2)
        self.transport.assert_called_once()
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_service_requests").fetchone()[0],1)

    def test_empty_native_service_jobs_without_grants_have_no_result(self):
        self.share()
        menu = self.menu()
        self.assertEqual(menu["services"], [])
        request = dict(action="result", operation="not-present", grant=menu["grant"])
        self.denied(request)
        with self.w.db(write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_service_grants").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_service_jobs").fetchone()[0],0)
            # Fresh native schema enforces parent receipt authority immediately.
            with self.assertRaises(IntegrityError), db.transaction():
                db.execute("INSERT INTO org_peer_service_jobs VALUES(1,1,'p','d','plan')")
        self.assertEqual(self.menu(), menu)
        self.denied(request)
        with self.w.db() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertIsNone(org_peer_services.status(db, self.w.now, self.actor, 1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_service_grants").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_service_jobs").fetchone()[0],0)
        self.transport.assert_not_called()
        # A genuine new approval creates its current parent row and retains the
        # ordinary exact signed request/result/receipt path.
        self.prepare()
        queued = self.call(self.request)
        self.assertEqual(queued["state"], "queued")
        self.assertTrue(self.tick())
        result = self.call(self.lookup)
        self.assertEqual((result["id"], result["state"], result["response"], result["spent_micros"]),
                         (queued["id"], "succeeded", {"state":"worker-only"}, 25))
        self.assertEqual(self.call(self.request), result)
        self.transport.assert_called_once()


    def test_exact_service_result_seeks_original_audit_not_retained_history(self):
        self.prepare()
        earlier=self.call(dict(self.request,operation="earlier-service"))
        self.assertTrue(self.tick())
        self.w.now+=1
        queued=self.call(self.request)
        self.assertTrue(self.tick())
        expected=self.call(self.lookup)
        self.assertEqual((expected["id"],expected["response"]),(queued["id"],{"state":"worker-only"}))
        self.assertEqual(self.usage(),(50,0,2))
        self.assertEqual(self.transport.call_count,2)

        def measured():
            with self.w.db() as db:
                scope=org_peer_resources._scope(db,self.w.now,self.actor)
                row=org_peer_services._record(db,self.actor,key=queued["id"])
                with measure_reads() as work:
                    result=org_peer_services._result(scope,self.deployment,row)
                self.assertEqual(result,expected)
                return work.blocks
        small=measured()
        with self.w.db(write=True) as db:
            old=dict(db.execute("SELECT * FROM org_peer_use WHERE resource='services' AND reference=%s",(earlier["id"],)).fetchone())
            fields=[k for k in old if k!="id"]
            for i in range(12000):
                row=dict(old,operation=f"retained-service-{i}",reference=queued["id"]+1000+i,at=self.w.now-12001+i)
                db.execute(f"INSERT INTO org_peer_use({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",tuple(row[k] for k in fields))
            db.execute("ANALYZE org_peer_use")
        self.assertLessEqual(measured(),small+20)
        self.assertEqual(self.call(self.lookup),expected)
        with self.w.db(write=True) as db:
            db.execute("UPDATE org_peer_use SET at=%s WHERE operation LIKE %s",(self.w.now,"retained-service-%"))
        self.assertLessEqual(measured(),small+20)
        self.assertEqual(self.call(self.lookup),expected)
        with self.w.db(write=True) as db:
            # Exercise indexless correctness and explicit repair before the
            # synthetic proof HOT chain. PostgreSQL may correctly delay use
            # of a newly rebuilt index containing old HOT versions until
            # unrelated transactions advance their MVCC horizon.
            db.execute("DROP INDEX org_peer_service_reference")
        self.assertEqual(self.call(self.lookup),expected)
        with self.w.db(write=True) as db:
            self.assertFalse(index_exists(db,"org_peer_service_reference"))
            count=db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0]
            db.execute("""CREATE INDEX org_peer_service_reference
                ON org_peer_use(reference,actor,binding) WHERE resource='services'""")
            db.execute("""CREATE FUNCTION synthetic_abort_knowledge() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  IF NEW.resource='knowledge' THEN RAISE EXCEPTION 'Synthetic rollback' USING ERRCODE='23514'; END IF;
                  RETURN NEW;
                END $$""")
            db.execute("""CREATE TRIGGER synthetic_abort_knowledge BEFORE INSERT ON org_peer_use
                FOR EACH ROW EXECUTE FUNCTION synthetic_abort_knowledge()""")
        grant=self.call(dict(action="catalog"))["resources"]["knowledge"]
        search=dict(action="knowledge",grant=grant,purpose="Check current local evidence.",query="Synthetic fixture query",ids=[])
        with self.assertRaises((IntegrityError,HTTPStatusError)):
            self.call(search)
        with self.w.db(write=True) as db:
            self.assertTrue(index_exists(db,"org_peer_service_reference"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0],count)
            db.execute("DROP TRIGGER synthetic_abort_knowledge ON org_peer_use")
            db.execute("DROP FUNCTION synthetic_abort_knowledge()")
        self.call(search)
        with self.w.db() as db:
            self.assertTrue(index_exists(db,"org_peer_service_reference"))
        self.assertLessEqual(measured(),small+20)
        with self.w.db(write=True) as db:
            audit=db.execute("SELECT id,request FROM org_peer_use WHERE resource='services' AND reference=%s",(queued["id"],)).fetchone()
            key,proof=audit
            db.execute("UPDATE org_peer_use SET request=%s WHERE id=%s",(old["request"],key))
        self.assertNotIn("response",self.call(self.lookup))
        with self.w.db(write=True) as db:
            db.execute("UPDATE org_peer_use SET request=%s WHERE id=%s",(proof,key))
        self.assertLessEqual(measured(),small+20)
        self.assertEqual(self.call(self.request),expected)
        self.assertEqual(self.usage(),(50,0,2))
        self.assertEqual(self.transport.call_count,2)


    def test_compute_uses_one_reservation_and_rejects_another_over_budget(self):
        self.connection("service_compute")
        self.prepare()
        self.call(self.request)
        self.denied(dict(self.request, operation="release-2"))
        self.assertTrue(self.tick())
        self.assertEqual(self.call(self.lookup)["response"], {"state":"worker-only"})
        self.assertEqual(self.transport.call_args.args[2], "POST")
        self.transport.assert_called_once()

    def test_signed_menu_keeps_its_own_gate_and_projects_actual_charges(self):
        from studio import org_requests
        self.prepare()
        self.call(self.request)
        for settled,available in ((False,40),(True,95)):
            if settled:
                self.assertTrue(self.tick())
            with self.w.db() as db:
                self.assertNotIn("enabled",org_store.settings(db).keys())
                self.assertEqual(org_requests.discover(db,self.actor,self.w.now,seat_grant=lambda _:False),[])
            service, = self.menu()["services"]
            self.assertEqual((service["remaining"],service["available_micros"]),(2,available))
            self.assertEqual(self.menu(1)["services"],[])
        self.transport.assert_called_once()

    def test_exact_approval_method_plan_and_actor_are_required(self):
        self.prepare()
        self.assertFalse(self.menu(1)["services"])
        self.denied(self.request, index=1)
        for change in (dict(grant_id=0), dict(revision=True), dict(grant="stale"), dict(target=None),
                       dict(method="GET /items/{id}"), dict(arguments=dict(id="changed")), dict(purpose=""),
                       dict(digest="0"*64), dict(target="other"), dict(method="other")):
            self.denied(dict(self.request, **change))
        self.assertEqual(self.usage(), (0, 0, 0))
        self.assertFalse(self.tick())

    def test_old_shared_epoch_write_or_private_grants_are_not_eligible(self):
        self.approve()
        self.share(False)
        self.share(True)
        self.assertFalse(self.menu()["services"])
        self.revoke()
        self.approve(deployment="")
        self.assertFalse(self.menu()["services"])
        self.revoke()
        self.approve(self.permission(team=True))
        self.assertFalse(self.menu()["services"])
        self.revoke()
        self.connection("service_write")
        self.approve()
        self.assertFalse(self.menu()["services"])
        account = dict(actor=self.actor, slot="personal", revision=1, account="a"*32)
        self.connection(member=account)
        records = org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)), namespace="local")
        with self.w.db(write=True) as db:
            from studio import cloud_services
            target,=cloud_services.catalogue()
            records.put_credential(db,self.actor,"personal",0,"Test",
                cloud_services.member_binding(target),b"opaque-example-q23K")
            self.assertIn(target,cloud_services.catalogue(db,self.actor))
            self.assertNotIn(target,cloud_services.catalogue(db,""))
        self.approve()
        self.assertFalse(self.menu()["services"])
        self.assertFalse(self.tick())
        self.transport.assert_not_called()

    def test_current_receipt_and_unknown_hold_survive_switch_to_dedicated_connection(self):
        from studio import cloud_services, org_service_receipts
        self.prepare()
        queued=self.call(self.request)
        self.transport.side_effect=PowerLoss
        with self.assertRaises(PowerLoss):
            self.tick()
        self.w.now+=121
        self.assertTrue(self.tick())
        unknown=self.call(self.lookup)
        self.assertEqual((unknown["id"],unknown["state"]),(queued["id"],"unknown"))
        self.assertEqual(self.usage(),(0,80,1))
        # Even a valid encrypted dedicated account and owner permission do not
        # become a centrally dispatched signed service.
        self.connection(member=dict(actor=self.actor,slot="personal",revision=1,account="a"*32))
        target,=cloud_services.catalogue()
        records=org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="local")
        with self.w.db(write=True) as db:
            records.put_credential(db,self.actor,"personal",0,"Test",
                cloud_services.member_binding(target),b"opaque-example-q23K")
        self.approve()
        self.assertFalse(self.menu()["services"])
        self.assertEqual(self.call(self.lookup),unknown)
        self.denied(dict(self.request,operation="not-a-new-attempt"))
        self.assertFalse(self.tick())
        with self.w.db() as db:
            review,=org_service_receipts.reviews(db)
            self.assertEqual((review["id"],review["state"],review["spent_micros"]),(queued["id"],"unknown",None))
            self.assertEqual(db.execute("SELECT count(*) FROM org_service_requests").fetchone()[0],1)
            self.assertEqual(org_grants._usage(db,self.w.now,unknown["grant_id"]),(0,80,1))
        self.assertEqual(self.usage(),(0,0,0))
        self.transport.assert_called_once()

    def test_confirmed_shared_result_keeps_charge_but_not_private_body_after_dedicated_switch(self):
        from studio import cloud_services
        self.prepare()
        queued=self.call(self.request)
        self.assertTrue(self.tick())
        known=self.call(self.lookup)
        self.assertEqual((known["id"],known["state"],known["response"],known["spent_micros"]),
            (queued["id"],"succeeded",{"state":"worker-only"},25))
        # No automatic owner answer: current signed receipt and its separate
        # proof/notice are the only service-produced records.
        with self.w.db() as db:
            work,notice=db.execute("SELECT work,notice FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
            self.assertTrue(work and notice)
            proof=db.execute("SELECT body FROM org_work WHERE id=%s",(work,)).fetchone()[0]
            self.assertIn(known["receipt"],proof)
            self.assertNotIn("worker-only",proof)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='owner' AND reply_to IS NOT NULL").fetchone())

        self.connection(member=dict(actor=self.actor,slot="personal",revision=1,account="a"*32))
        target,=cloud_services.catalogue()
        records=org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="local")
        with self.w.db(write=True) as db:
            records.put_credential(db,self.actor,"personal",0,"Test",
                cloud_services.member_binding(target),b"opaque-example-q23K")
        self.approve()
        self.assertFalse(self.menu()["services"])
        current=self.call(self.lookup)
        self.assertEqual(current,{k:v for k,v in known.items() if k!="response"})
        with self.w.db() as db:
            self.assertEqual(org_grants._usage(db,self.w.now,known["grant_id"]),(25,0,1))
        self.assertEqual(self.usage(),(0,0,0))
        self.denied(dict(self.request,operation="not-a-new-attempt"))
        self.assertFalse(self.tick())
        self.transport.assert_called_once()

    def test_service_members_require_open_sharing_and_a_direct_connection(self):
        def offered(deployment=self.deployment):
            with self.w.db() as db:
                return cloud_learning.view(db, self.w.now, deployment=deployment)["service_members"]

        with self.w.db() as db:
            # All of this fixture's founder, managers and staff are genuinely
            # independently signed placements; none is centrally hosted.
            members=[r[0] for r in db.execute("SELECT member FROM org_arrivals WHERE state='placed' AND sponsor=''")]
        self.assertEqual(len(members),len(self.w.members)+len(self.w.leads)+1)
        self.share(False)
        self.assertEqual(offered(), [])
        self.share(True)
        self.assertCountEqual(offered(), members)
        self.assertEqual(offered(""), [])
        self.connection("service_write")
        self.assertEqual(offered(), [])
        self.connection("service_compute")
        self.assertCountEqual(offered(), members)
        data = self.permission()
        data.pop("managed")
        self.approve(data)
        self.assertEqual(self.menu()["services"][0]["grant_id"], self.approved["id"])
        self.revoke()
        self.assertEqual(self.menu()["services"], [])
        self.share(False)
        self.assertEqual(offered(), [])
        self.transport.assert_not_called()

    def test_owner_preview_pins_build_and_shared_direction(self):
        self.share()
        data = self.permission()
        with self.assertRaises(org_store.Conflict):
            self.approve(data, deployment="replacement")
        self.share(goal="Prepare a different release.")
        with self.assertRaises(org_store.Conflict):
            self.approve(data)

    def test_disabling_and_restoring_sharing_does_not_revive_old_permission(self):
        self.prepare()
        self.call(self.request)
        self.share(False)
        self.share(True)
        self.assertFalse(self.menu()["services"])
        self.assertTrue(self.tick())
        self.assertEqual(self.usage(), (0, 0, 1))
        self.transport.assert_not_called()

    def test_reassigned_and_restored_seat_requires_a_fresh_approval(self):
        self.prepare()
        self.call(self.request)
        for role in ("Packaging checks", "Build verification"):
            self.w.now+=1
            view=self.w.founder.work.placements()
            plan=current(view["packet"])
            plan[self.w.names[0]].update(role=role)
            result=self.w.founder.work.place(view,dict(placements=list(plan.values())),
                                             operation="role-"+str(self.w.now))
            self.assertEqual(result["changed"],1)
        self.assertFalse(self.menu()["services"])
        self.assertTrue(self.tick())
        self.transport.assert_not_called()

    def test_permission_revoked_during_transport_withholds_result_and_keeps_charge(self):
        self.prepare()
        self.call(self.request)
        self.transport.side_effect = lambda *a: (self.revoke(), self.transport.return_value)[1]
        self.assertTrue(self.tick())
        result = self.call(self.lookup)
        self.assertEqual((result["state"], result["spent_micros"]), ("withheld", 25))
        self.assertNotIn("response", result)
        self.transport.assert_called_once()

    def test_shared_key_rotation_during_transport_settles_old_charge(self):
        self.prepare()
        queued = self.call(self.request)
        def rotate(*args):
            os.environ["STUDIO_CONNECTION_SAMPLE_KEY"] = "fixture-only-rotated-service"
            return self.transport.return_value
        self.transport.side_effect = rotate
        self.assertTrue(self.tick())
        result = self.call(self.lookup)
        self.assertEqual((result["id"],result["state"],result["spent_micros"]),(queued["id"],"withheld",25))
        self.assertEqual(len(result["receipt"]),64)
        self.assertNotIn("response",result)
        self.assertEqual(self.usage(),(25,0,1))
        self.assertFalse(self.tick())
        self.transport.assert_called_once()
        with self.w.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_work").fetchone())

    def test_shared_key_rotation_after_response_cannot_publish_the_result(self):
        self.prepare()
        queued = self.call(self.request)
        dispatcher = cloud_services.dispatcher
        def rotated_dispatcher(*args,**kwargs):
            send,verify = dispatcher(*args,**kwargs)
            def rotated_send(plan,*,authorized):
                result = send(plan,authorized=authorized)
                self.assertEqual(result["response"],{"state":"worker-only"})
                os.environ["STUDIO_CONNECTION_SAMPLE_KEY"] = "fixture-only-rotated-service"
                return result
            return rotated_send,verify
        with patch.object(cloud_services,"dispatcher",side_effect=rotated_dispatcher):
            self.assertTrue(self.tick())
        result = self.call(self.lookup)
        self.assertEqual((result["id"],result["state"],result["spent_micros"]),(queued["id"],"withheld",25))
        self.assertEqual(len(result["receipt"]),64)
        self.assertNotIn("response",result)
        self.assertEqual(self.usage(),(25,0,1))
        self.assertFalse(self.tick())
        self.transport.assert_called_once()
        with self.w.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_work").fetchone())

    def test_worker_lost_after_lease_never_retries_or_drops_hold(self):
        self.prepare()
        self.call(self.request)
        self.transport.side_effect = PowerLoss
        with self.assertRaises(PowerLoss):
            self.tick()
        self.w.now += 121
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.call(self.request)["state"], "unknown")
        self.assertEqual(self.usage(), (0, 80, 1))
        self.denied(dict(self.request, operation="release-2"))
        self.transport.assert_called_once()

    def test_departure_closes_access_and_never_dispatches(self):
        self.prepare()
        self.call(self.request)
        agent_arrival.call(self.w.reopen(0), "leave", {}, self.w.transport)
        self.denied(self.lookup)
        self.assertTrue(self.tick())
        self.transport.assert_not_called()

    def test_replacement_build_cannot_dispatch_the_previous_approval(self):
        self.prepare()
        self.call(self.request)
        self.w.service.swarm.org_deployment = "replacement"
        self.assertTrue(self.tick())
        self.assertEqual(self.call(self.lookup)["state"], "held")
        self.transport.assert_not_called()

    def test_preflight_rechecks_permission_immediately_before_sending(self):
        self.prepare()
        self.call(self.request)

        def revoke_and_check(*args):
            self.revoke()
            if not args[-1]():
                raise cloud_services._NotSent
            self.fail("Stale request remained authorized.")

        self.transport.side_effect = revoke_and_check
        self.assertTrue(self.tick())
        self.assertEqual(self.call(self.lookup)["state"], "held")
        self.assertFalse(self.tick())
        self.assertEqual(self.usage(), (0, 0, 1))

    def test_key_revision_holds_queued_request(self):
        self.prepare()
        self.call(self.request)
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"] = "fixture-only-rotated-service"
        self.assertTrue(self.tick())
        self.assertEqual(self.call(self.lookup)["state"], "held")
        self.assertFalse(self.menu()["services"])
        self.transport.assert_not_called()

    def test_manager_hold_and_owner_restoration_require_new_service_approval(self):
        self.prepare()
        self.call(self.request)
        with self.w.db(write=True) as db:
            event, = org_peer_resources.overview(db, self.parent, self.w.now)["events"]
            org_peer_resources.restrict(db, self.parent, self.w.now, event["id"], "block", "Check this charge.")
        self.denied(self.lookup)
        with self.w.db(write=True) as db:
            org_peer_resources.restrict(db, None, self.w.now, event["id"], "clear", "Approved again.", restore=True)
        self.assertTrue(self.tick())
        self.transport.assert_not_called()
        self.assertFalse(self.menu()["services"])
        self.denied(self.request)
        self.revoke()
        self.approve()
        self.assertEqual(self.menu()["services"][0]["grant_id"], self.approved["id"])


class CurrentServiceScope(TestCase):
    def test_owner_and_profile_label_stale_bound_approval(self):
        self._bound_approval()


    def _bound_approval(self):
        from studio import cloud_inspection
        f=self.case()
        w=f.w
        old=f.approved["id"]
        def read():
            with w.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                board=cloud_learning.view(db,w.now,deployment=f.deployment)
                profile=cloud_inspection.view(db,w.service.swarm,f.actor,w.now)
                return ({g["id"]:g for g in board["grants"]},
                        {g["id"]:g for g in profile["permissions"]},profile["attention"])
        def status(key, expected, profile_expected=None):
            board,profile,attention=read()
            self.assertEqual(board[key]["status"],expected)
            if profile_expected is None:
                self.assertNotIn(key,profile)
            else:
                self.assertEqual(profile[key]["status"],profile_expected)
            if profile_expected=="paused":
                self.assertTrue(any("needs a new approval" in note for note in attention))
            return board[key]
        with patch.object(org_peer_services,"approval",wraps=org_peer_services.approval) as approval:
            status(old,"active","active")
            approval.assert_called_once() # reuse the owner form's current-seat snapshot
        with w.db() as db:
            saved=list(db.execute("SELECT * FROM org_peer_service_grants WHERE grant_id=%s",(old,)).fetchone())
        f.share(False)
        status(old,"paused","paused")
        f.share(True)
        self.assertFalse(f.menu()["services"])
        self.assertTrue(status(old,"paused","paused")["available"])
        with w.db() as db:
            self.assertEqual(db.execute("SELECT status FROM org_grants WHERE id=%s",(old,)).fetchone()[0],"active")
            self.assertEqual(list(db.execute("SELECT * FROM org_peer_service_grants WHERE grant_id=%s",(old,)).fetchone()),saved)
        with self.assertRaises(org_store.Conflict): f.approve()
        f.revoke()
        status(old,"revoked")
        new=f.approve()["id"]
        status(new,"active","active")
        self.assertEqual(f.menu()["services"][0]["grant_id"],new)
        # A disconnected target is not a changed seat. Preserve the separate
        # target unavailable state and the exact original approval.
        with patch.dict(os.environ,{"CLOUD_SERVICE_CONNECTIONS":"[]"}):
            self.assertFalse(status(new,"active","unavailable")["available"])
        # A signed role change on the same path, even returning to the old
        # label, invalidates the old exact direct grant.
        for role in ("Packaging checks","Build verification"):
            w.now+=1
            review=w.founder.work.placements()
            plan=current(review["packet"])
            plan[w.names[0]].update(role=role)
            self.assertEqual(w.founder.work.place(review,dict(placements=list(plan.values())),
                                                 operation=f"approval-role-{w.now}")["changed"],1)
            status(new,"paused","paused")
            self.assertFalse(f.menu()["services"])
        # Moving to a different reporting branch removes it from the profile's
        # current-path access, but Learning still shows the historical grant.
        w.now+=1
        review=w.founder.work.placements()
        plan=current(review["packet"])
        lead,=[p for p in plan.values() if p["manager"]=="founder" and p["sector"]=="marketing"]
        plan[w.names[0]].update(sector="marketing",manager=lead["application"])
        self.assertEqual(w.founder.work.place(review,dict(placements=list(plan.values())),
                                             operation=f"approval-move-{w.now}")["changed"],1)
        status(new,"paused")
        self.assertFalse(f.menu()["services"])
        f.revoke()
        last=f.approve()["id"]
        status(last,"active","active")
        self.assertEqual(f.menu()["services"][0]["grant_id"],last)
        self.assertEqual(f.menu(1)["services"],[])
        f.transport.assert_not_called()

    def test_current_service_and_profile_only_read_the_actor_lineage(self):
        from studio import org_peer_access, org_roster
        f=self.case()
        w=f.w
        queued=f.call(f.request)
        with w.db(write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
            lineage={r["id"] for r in org_roster._lineage(db,f.actor)}
            projection=org_peer_access._roster_projection
            with patch.object(org_peer_access,"_roster_projection",wraps=projection) as read:
                self.assertTrue(org_peer_services.current(db,w.now,row,f.deployment))
                self.assertEqual(org_peer_services.stale_approvals(db,w.now,f.deployment,[f.approved["id"]],
                                                                  actor=f.actor),set())
                self.assertEqual(read.call_count,2)
                for call in read.call_args_list:
                    self.assertEqual(len(call.args),2,"Current service opened the whole roster")
                    self.assertEqual(set(call.args[1]),lineage)
            with patch.object(org_peer_access,"_roster_projection",wraps=projection) as read:
                approval=org_peer_services.approval(db,w.now,f.deployment)
                self.assertEqual(dict(approval[1])[f.actor],f.request["grant"])
                self.assertEqual(read.call_count,1)
                self.assertEqual(len(read.call_args.args),1)
        f.transport.assert_not_called()

    def test_owner_service_approval_reuses_limits_for_current_placements(self):
        from studio import org_arrivals, sdk
        from tests.independent_fixtures import place
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only
        from tests.test_peer_placement import PROFILE

        f=self.case()
        w=f.w
        names=[f"Fictional service reader {i:02d}" for i in range(30)]
        clients=[]
        for name in names:
            with w.db(write=True) as db:
                token=org_arrivals.invite(db,w.now,batch=w.batch)
            client=sdk.Client.create(w.root/name,w.transport)
            self.assertEqual(client.join(token,dict(PROFILE,name=name,role="Review release notes"))["state"],"submitted")
            clients.append(client)
        review=w.founder.work.placements()
        refs={p["name"]:p["application"] for p in review["packet"]["applications"]}
        plan=current(review["packet"])
        sectors=("engineering","marketing","community")
        for i,name in enumerate(names):
            sector=sectors[i%3]
            plan[name]=place(refs[name],refs[sector.title()+" lead"],sector,role="Review release notes")
        receipt=w.founder.work.place(review,dict(placements=list(plan.values())),operation="approval-scale")
        self.assertEqual(receipt["placed"],len(names))
        ids=[c.status()["member"] for c in clients]

        # Keep real service settlement/hold authority and an unrelated category.
        f.call(f.request)
        with w.db(write=True) as db:
            event,=org_peer_resources.overview(db,f.parent,w.now)["events"]
            org_peer_resources.restrict(db,f.parent,w.now,event["id"],"approval-scale-hold","Check the original receipt.")
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'knowledge',1,4,0)",(ids[0],))
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(ids[1],))
        self.assertEqual(clients[-1].leave()["state"],"left")

        def check(placed,limit_reads,*,whole=False):
            # The direct writer path remains the exact original read oracle.
            def approval(db):
                return org_peer_services.approval(db,w.now,f.deployment)
            with w.db(write=True) as db:
                self.assertFalse(db.repeatable_snapshot)
                with trace_statements() as direct:
                    expected=approval(db)
                assert_read_only(direct)
                self.assertEqual(sum("WHERE actor=%s AND resource=%s" in q for q in direct),placed)
                if whole:
                    board=cloud_learning.view(db,w.now,deployment=f.deployment)
            with w.db() as db:
                self.assertTrue(db.repeatable_snapshot)
                with trace_statements() as sql:
                    actual=approval(db)
                assert_read_only(sql)
                self.assertEqual(actual,expected)
                self.assertEqual(sum("SELECT * FROM org_peer_limits" in q for q in sql),limit_reads)
                if whole:
                    self.assertEqual(cloud_learning.view(db,w.now,deployment=f.deployment),board)
                    self.assertEqual(board["service_members"],[member for member,seat in actual[1] if seat])
                    grant,=board["grants"]
                    self.assertEqual(grant["status"],"paused")
                return actual

        approval=check(35,1,whole=True)
        seats=dict(approval[1])
        self.assertEqual(len(seats),35)
        self.assertIsNone(seats[f.actor])
        self.assertIsNone(seats[ids[1]])
        self.assertNotIn(ids[-1],seats)
        self.assertTrue(seats[ids[0]])
        with w.db(write=True) as db:
            org_peer_resources.restrict(db,None,w.now,event["id"],"approval-scale-restore","Approved again.",restore=True)
        self.assertTrue(dict(check(35,1)[1])[f.actor])
        f.share(False)
        self.assertIsNone(check(0,0))
        f.share(True)
        # Retain the previous optional-table default, without schema repair.
        with w.db(write=True) as db:
            db.execute("DROP TABLE org_peer_limits")
        missing=dict(check(0,0)[1])
        self.assertTrue(missing[f.actor])
        self.assertIsNone(missing[ids[1]])
        self.assertNotIn(ids[-1],missing)
        f.transport.assert_not_called()

    def test_current_authority_is_bounded_without_changing_the_full_placement_stamp(self):
        self._scope()


    def case(self):
        f=SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.prepare()
        return f

    def _scope(self):
        from studio import org_peer_access, org_peer_placement
        f=self.case()
        w=f.w
        queued=f.call(f.request)
        old_menu=f.menu()
        old_chart=w.founder.work.placements()

        def project():
            with w.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                row=db.execute("SELECT * FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
                with measure_reads() as work:
                    scope=org_peer_resources._scope(db,w.now,f.actor)
                    view=dict(catalog=org_peer_resources._catalog(db,scope),
                              approval=org_peer_services.approval(db,w.now,f.deployment),
                              current=bool(org_peer_services.current(db,w.now,row,f.deployment)))
                self.assertEqual(view["catalog"]["grant"],scope.seat(f.actor).grant)
                return view,work.blocks
        original,baseline=project()
        self.assertTrue(original["current"])
        count=12000
        with w.db(write=True) as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,'coordinator','studio','staff',%s,'Prior role','Global','','',0,1,2)""",
                ((f"archive-{i}",f"Former member {i}") for i in range(count)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'left',%s,%s,%s,1)""",((w.batch,f"archive-{i}",f"prior-{i}","old") for i in range(count)))
            db.executemany("INSERT INTO org_peer_positions VALUES(%s,1)",((f"archive-{i}",) for i in range(count)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",((f"archive-{i}",) for i in range(count)))
            db.execute("ANALYZE org_members,org_arrivals,org_peer_positions,org_reading")
        view,ticks=project()
        self.assertEqual(view,original)
        self.assertLessEqual(ticks,baseline+80)
        self.assertEqual(f.menu(),old_menu)
        chart=w.founder.work.placements()
        self.assertEqual(chart["packet"],old_chart["packet"])
        self.assertEqual(chart["grant"],old_chart["grant"])
        self.assertNotEqual(chart["stamp"],old_chart["stamp"])
        # The previous signing digest binds every historical position
        # revision. Compute that exact basis independently of the new scope.
        for standing in (False,True):
            preview=w.founder.work.placements(standing=standing)
            with w.db() as db:
                scope=org_peer_access.Scope(db,w.now,"coordinator")
                offer=org_formation._snapshot(db,w.batch,w.now,True,bounded=True)
                evidence,notices=org_peer_placement._signals(scope,offer,standing)
                revisions=dict(db.execute("SELECT actor,revision FROM org_peer_positions"))
                grants=list(map(list,db.execute("""SELECT id,revision,status,expires_at,(expires_at>%s)::integer
                    FROM org_grants ORDER BY id""",(w.now,))))
                old_basis=[w.batch,scope.grant,org_store.settings(db)["version"],revisions,
                           offer.packet,evidence,grants]
                self.assertEqual(preview["stamp"],digest(old_basis+[notices] if standing else old_basis))
                self.assertEqual(set(scope._changes),scope._members.keys()&revisions.keys())
                self.assertIsNone(scope.seat("archive-0"))
                self.assertNotIn("archive-0",scope._readers)
        stale=dict(placements=list(current(old_chart["packet"]).values()))
        self.assertEqual(w.founder.work.place(old_chart,stale,operation="archived-stamp"),{"held":True})
        # An older restored layout without an optional active index must
        # remain usable for ordinary signed resource access and placement.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(project()[0],original)
        self.assertEqual(f.menu(),old_menu)
        self.assertEqual(w.founder.work.placements()["stamp"],chart["stamp"])
        with w.db() as db:
            self.assertFalse(index_exists(db,"org_active_role"))
        with w.db(write=True) as db:
            db.execute("CREATE INDEX org_active_role ON org_members(sector,rank) WHERE active=1")
        for role in ("Packaging checks","Build verification"):
            w.now+=1
            review=w.founder.work.placements()
            plan=current(review["packet"])
            plan[w.names[0]].update(role=role)
            self.assertEqual(w.founder.work.place(review,dict(placements=list(plan.values())),
                                                 operation=f"role-{w.now}")["changed"],1)
        self.assertFalse(f.menu()["services"])
        self.assertTrue(f.tick())
        f.transport.assert_not_called()
        with w.db() as db:
            self.assertEqual(org_peer_services.status(db,w.now,f.actor,queued["id"])["state"],"held")
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active=0 AND id LIKE 'archive-%'").fetchone()[0],count)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_positions WHERE actor LIKE 'archive-%'").fetchone()[0],count)

    def test_expiry_renewal_and_exact_old_receipts(self):
        self._expiry()


    def _expiry(self):
        for dispatch in (False,True):
            f=self.case()
            queued=f.call(f.request)
            previous=f.approved["id"]
            if dispatch:
                f.transport.side_effect=lambda *args:(setattr(f.w,"now",f.w.now+3600),f.transport.return_value)[1]
            else:
                f.w.now+=3600
            self.assertTrue(f.tick())
            old=f.call(f.lookup)
            self.assertEqual((old["id"],old["state"]),(queued["id"],"withheld" if dispatch else "held"))
            self.assertNotIn("response",old)
            self.assertEqual(f.usage(),(25 if dispatch else 0,0,1))
            self.assertEqual(f.transport.call_count,int(dispatch))
            self.assertFalse(f.menu()["services"])
            f.transport.side_effect=None
            f.approve()
            self.assertNotEqual(f.approved["id"],previous)
            menu=f.menu()
            service,=menu["services"]
            fresh=dict(f.request,grant=menu["grant"],grant_id=service["grant_id"],
                       revision=service["revision"],operation="fresh")
            preview=f.call({k:v for k,v in fresh.items() if k not in ("operation","digest")}|{"action":"preview"})
            fresh["digest"]=preview["digest"]
            self.assertNotEqual(f.call(fresh)["id"],old["id"])
            self.assertTrue(f.tick())
            lookup=dict(action="result",operation="fresh",grant=menu["grant"])
            self.assertEqual(f.call(lookup)["response"],{"state":"worker-only"})
            self.assertEqual(f.call(f.lookup),old)
            f.w.now+=3600
            self.assertNotIn("response",f.call(lookup))
            self.assertEqual(f.transport.call_count,int(dispatch)+1)


class IndependentService(TestCase):
    def test_owner_http_grant_without_any_prior_hosted_start(self):
        from types import SimpleNamespace
        from studio import cloud
        from tests import test_independent_founder as fixture
        from tests.test_org_grants import payload

        f = fixture.Independent()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.join(f.invite())
        f.api(dict(action="access", enabled=True, goal="Review a build", preview=f.api()["access"]["preview"]))
        f.service.swarm.org_deployment = f.service.config.deployment
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: f.now)))
        self.enterContext(patch.dict(os.environ, {"STUDIO_CONNECTION_SAMPLE_KEY": _KEY,
            "CLOUD_SERVICE_CONNECTIONS": json.dumps([profile("service_read")])}))
        headers = {"X-Studio-Request":"1", "Origin":f.service.config.origin}
        board = f.http.get("/api/studio?op=learning", headers=headers).json()
        target, = [t for t in board["targets"] if t["action"] == "service_read"]
        permission = payload(operation="service_read", actor="coordinator", team=False, managed=True,
                             max_micros=80, target=target["target"], scope=board["scope"])
        response = f.http.post("/api/studio?op=learning_action", headers=headers, json=permission)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(_KEY, response.text)

        def signed(**data):
            return agent_arrival.call(f.agent, "resource", data, f.send)["result"]

        menu = signed(action="services")
        service, = menu["services"]
        self.assertEqual(service["grant_id"], response.json()["result"]["id"])
        args = dict(grant=menu["grant"], grant_id=service["grant_id"], revision=service["revision"],
                    target=service["target"], method="check", arguments=dict(id="sample"), purpose="Check status.")
        preview = signed(action="preview", **args)
        signed(action="request", **args, digest=preview["digest"], operation="first")
        with patch.object(cloud_services, "_exchange", return_value=(200, b'{"state":"ready","cost":12}')) as send:
            self.assertTrue(cloud_requests.tick(f.service, lambda: f.now))
            send.assert_called_once()
        receipt = signed(action="result", grant=menu["grant"], operation="first")
        self.assertEqual((receipt["response"], receipt["spent_micros"]), ({"state":"ready"}, 12))
        with f.db() as db:
            self.assertNotIn("enabled",org_store.settings(db).keys())
            self.assertFalse(db.table_exists("org_turns"))
        f.service.swarm.org_api_request.assert_not_called()
