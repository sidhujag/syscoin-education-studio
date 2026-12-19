"""Independent approvals across menu reads, worker changes and overlapping symptoms."""
from copy import deepcopy
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_peer_compute, agent_resources, cloud_learning, cloud_machine, cloud_services
from studio import org_peer_numeric, org_peer_review
from tests import test_agent_supervision as supervision, test_peer_compute as cpu, test_peer_services as services
from tests.test_org_grants import payload
from tests.test_org_requests import profile


class Deployment(TestCase):
    def setUp(self):
        self.f = f = supervision.Supervision()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.approve(calls=3)
        self.assertEqual(f.wake(supervision.BOARD),"ready")
        self.assertEqual(f.wake(),"waiting")
        f.job()
        self.reviewer = agent_peer_compute.Client(f.p.agent,f.send)

    def replace(self):
        self.f.p.service.config.deployment = "replacement"
        self.f.p.now += 1
        self.assertEqual(self.reviewer.overview()["grants"][0]["state"],"stale")

    def test_no_obsolete_cpu_wake_or_direct_prompt(self):
        manager = agent_resources.Client(self.f.p.agent,self.f.send)
        self.assertIn("grants",manager.resource(dict(action="notice")))
        self.replace()
        self.assertNotIn("grants",manager.resource(dict(action="notice")))
        self.assertEqual(self.f.wake(),"waiting")
        self.assertEqual(self.f.status()["calls"],1)
        self.f.search()
        self.assertEqual(self.f.wake(supervision.LIMIT),"ready")
        self.assertEqual(self.f.status()["last"],"restricted")
        self.assertNotIn("grant:1",self.f.model.call_args.args[1])

    def test_supervisor_receipt_is_stale_when_new_build_takes_over(self):
        self.assertEqual(self.f.wake(supervision.REVOKE,during=self.replace),"ready")
        self.assertEqual(self.f.status()["last"],"stale")
        self.assertEqual(self.f.status()["calls"],2)
        grant, = self.reviewer.overview()["grants"]
        self.assertEqual((grant["state"],grant["revoked"]),("stale",0))


def _profile(name):
    spec = profile("service_read")
    spec["name"] = name
    original = spec["spec"]["paths"].pop("/items/{id}")["get"]
    rule = spec["allow"].pop("check")
    for i in range(16):
        method = deepcopy(original)
        label = method["operationId"] = f"sample{i:02}"
        for key in ("branch","release","version","architecture","format","locale"):
            method["parameters"].append({"name":key,"in":"query","schema":{"type":"string","maxLength":80}})
        spec["allow"][label] = dict(rule)
        spec["spec"]["paths"][f"/items/{i}/{{id}}"] = {"get":method}
    return spec


class Inventory(TestCase):
    def setUp(self):
        self.f = f = services.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.share()
        names = ("sample","second","unapproved")
        profiles = [_profile(name) for name in names]
        profiles[1]["allow"]["sample00"]["max_micros"] = 81
        self.enterContext(patch.dict(os.environ, {
            "CLOUD_SERVICE_CONNECTIONS":json.dumps(profiles),
            "STUDIO_CONNECTION_SECOND_KEY":"synthetic-only-second-account",
            "STUDIO_CONNECTION_UNAPPROVED_KEY":"synthetic-only-hidden-account"}))
        catalogue = cloud_services.catalogue()
        self.assertEqual(len(catalogue),3)
        for service in catalogue.values():
            if service["connection"]!="unapproved":
                self.approve(service)

    def approve(self, service):
        f = self.f
        with f.w.db() as db:
            board = cloud_learning.view(db,f.w.now,deployment=f.deployment)
        f.approve(payload(operation=service["action"],actor=f.actor,team=False,managed=True,
            target=service["target"],scope=board["scope"],max_micros=80,limit_micros=120,
            expires_at=f.w.now+3600,request_id="allow-"+service["connection"]+"-"+service["action"]))

    def reopen(self):
        return agent_resources.Client(self.f.w.reopen(0),self.f.w.transport)

    def test_small_compute_target_fits_beside_a_full_read_target(self):
        self.f.revoke()
        profiles = json.loads(os.environ["CLOUD_SERVICE_CONNECTIONS"])
        compute = profiles[1] = dict(profile("service_compute"),name="second")
        path = compute["spec"]["paths"]["/items/{id}"]
        path["post"] = path.pop("get")
        os.environ["CLOUD_SERVICE_CONNECTIONS"] = json.dumps(profiles)
        self.approve(next(s for s in cloud_services.catalogue().values() if s["action"]=="service_compute"))
        result = self.reopen().services()
        self.assertFalse(result["after"])
        self.assertEqual([(s["action"],len(s["operations"])) for s in result["services"]],
                         [("service_read",16),("service_compute",1)])
        self.assertEqual(self.reopen().services(),result)
        self.f.transport.assert_not_called()

    def test_complete_methods_survive_restart_and_only_one_approved_request_runs(self):
        first = self.reopen().services()
        self.assertTrue(first["after"])
        second = self.reopen().services(grant=first["grant"],after=first["after"])
        self.assertEqual(second["after"],"")
        self.assertEqual(list(self.reopen().service_pages()),[first,second])
        original, = first["services"]
        other, = second["services"]
        self.assertEqual((original["connection"],other["connection"]),("sample","second"))
        for start,entry in enumerate((original,other)):
            self.assertEqual([op["operation"] for op in entry["operations"]],
                             [f"sample{i:02}" for i in range(start,16)])
            self.assertEqual(len(entry["operations"][-1]["arguments"]),7)
        request = dict(grant=second["grant"],grant_id=other["grant_id"],revision=other["revision"],
            target=other["target"],purpose="Verify the public version.",arguments={"id":"test"})
        with self.assertRaises(services.HTTPStatusError):
            self.reopen().preview(**request,method="sample00")
        trial = self.reopen().preview(**request,method="sample15")
        self.assertFalse(self.f.tick())
        self.f.transport.assert_not_called()
        self.reopen().submit(trial,operation="one-operation")
        self.assertTrue(self.f.tick())
        self.assertEqual(self.reopen().result(grant=first["grant"],operation="one-operation")["state"],
                         "succeeded")
        self.f.transport.assert_called_once()
        with self.assertRaises(services.HTTPStatusError):
            self.reopen().services(grant=first["grant"],after=first["after"])

    def test_revocation_during_paging_requires_a_fresh_list(self):
        pages = self.reopen().service_pages()
        first = next(pages)
        self.assertTrue(first["after"])
        self.f.revoke()
        with self.assertRaises(services.HTTPStatusError):
            next(pages)
        remaining, = self.reopen().service_pages()
        self.assertFalse(remaining["after"])
        self.assertEqual(remaining["services"],first["services"])
        self.assertFalse(self.f.tick())
        self.f.transport.assert_not_called()


class Pressure(TestCase):
    def setUp(self):
        self.f = cpu.Queue()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.grant()

    def sample(self, offset, **metrics):
        with self.f.write() as db:
            cpu.sample(db,cpu.NOW+offset,**metrics)

    def notice(self, offset):
        with self.f.write() as db:
            grant, = org_peer_review.notice(db,"protocol",cpu.NOW+offset)["grants"]
            return grant.get("alert")

    def test_cpu_clock_does_not_inherit_prior_disk_or_memory_time(self):
        self.sample(1,disk_free_mib=600)
        self.sample(27,ram_available_mib=610)
        self.sample(52,ram_available_mib=650,load100=550)
        self.assertEqual(self.notice(52)["issue"],"Low available memory")
        self.sample(53,load100=510)
        self.assertIsNone(self.notice(76))
        self.assertEqual(self.notice(77),dict(issue="Sustained CPU load",since=cpu.NOW+52,checked=cpu.NOW+53))

    def test_measurement_gap_restarts_the_clock(self):
        self.sample(1,load100=450)
        self.sample(91,load100=480)
        self.assertIsNone(self.notice(115))
        self.assertEqual(self.notice(116)["since"],cpu.NOW+91)
        self.sample(117)
        self.assertIsNone(self.notice(118))


class Boundaries(TestCase):
    def test_exact_numeric_limit_before_submission_and_at_receipt(self):
        for sign in (-1,1):
            for value in (10**24,10**24-1):
                raw = str(sign*value)
                self.assertEqual(org_peer_numeric.program(f"print({raw})"),f"print({raw})")
                self.assertEqual(org_peer_numeric.output(raw),"["+raw+"]")
            for suffix in ("",".0"):
                raw = str(sign*(10**24+1))+suffix
                with self.assertRaises(ValueError):
                    org_peer_numeric.program(f"print({raw})")
                with self.assertRaises(ValueError):
                    org_peer_numeric.output(raw)

    def test_disposable_runner_checks_the_integer_boundary_before_reporting(self):
        for value in (10**24,10**24-1,-10**24,10**24+1):
            text = str(value)
            with (patch.object(cloud_machine.subprocess,"Popen") as start,
                  patch.object(cloud_machine.select,"select",return_value=([1],[],[])),
                  patch.object(cloud_machine.os,"read",side_effect=[text.encode(),b""])):
                start.return_value.wait.return_value = start.return_value.poll.return_value = 0
                self.assertEqual(cloud_machine.run_job(cpu.IMAGE,f"print({text})"),
                                 text if abs(value)<=10**24 else "failed")
