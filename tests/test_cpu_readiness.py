"""Fixed Docker preflight through the owner Resources response, fully offline."""
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("psycopg") or not find_spec("cryptography"):
    raise SkipTest("Hosted worker dependencies required.")

from studio import cloud_machine, cloud_resources, cloud_servers, cloud_ssh, org_store as store

NOW = 1_800_000_000
IMAGE = "sha256:"+"a"*64
SAMPLE = dict(cores=4,load100=10,disk_total_mib=65536,disk_free_mib=48000,ram_available_mib=8192)


class Readiness(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))/"fixture.db"
        store.init(self.path,NOW)
        self.enterContext(patch.object(cloud_resources,"time",SimpleNamespace(time=lambda:NOW)))
        self.enterContext(patch.object(cloud_machine,"metrics",return_value=SAMPLE))
        for target in ("subprocess.Popen","socket.socket.connect","socket.getaddrinfo"):
            guard = self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
            self.addCleanup(guard.assert_not_called)

    def report(self, result, *, jobs=True, override=None):
        info = dict(jobs=jobs,unit="",label="Fixture")
        with patch.object(subprocess,"check_output",side_effect=[result]) as run:
            raw = cloud_machine.inspect("",jobs)
        if jobs:
            run.assert_called_once_with(["docker","image","inspect","--format={{.Id}}","python:3.12-slim"],
                                        timeout=10,text=True,errors="replace",stderr=subprocess.PIPE)
        else:
            run.assert_not_called()
        self.assertNotIn("private-detail",str(raw))
        if override is not None:
            raw["image_issue"] = override
        with patch.object(cloud_ssh,"_call",return_value=raw):
            sample = cloud_ssh.call(info)
        self.assertNotIn("private-detail",str(sample))
        self.assertEqual(sample[0],SAMPLE)
        with store.database(self.path,write=True) as db:
            self.assertTrue(cloud_servers._sample(db,"sequencer",1,info,NOW,sample))
        inventory = dict(servers={"sequencer":dict(online=True,jobs=jobs,revision=1)},providers={})
        service = SimpleNamespace(swarm=SimpleNamespace(db_path=self.path))
        with patch.object(cloud_resources,"_inventory",return_value=inventory):
            page = cloud_resources._report(service,None,None)
        self.assertNotIn("private-detail",str(page))
        server = page["servers"]["sequencer"]
        self.assertEqual(page["compute"]["hosts"],int(server["available"]))
        return server

    def test_only_known_diagnostics_cross_the_transport(self):
        def failed(text):
            return subprocess.CalledProcessError(1,"docker",stderr=text+"\nprivate-detail")
        warning = "WARNING: Error loading config file: private-detail: permission denied\n"
        api = "failed to connect to the docker API at unix:///private-detail: connect: "
        for failure, expected in (
            (FileNotFoundError("private-detail"),"CLI not found"),
            (PermissionError("private-detail"),"permission to run"),
            (failed("permission denied while trying to connect to the Docker daemon socket at unix:///private-detail"),"access denied"),
            (failed("Cannot connect to the Docker daemon at unix:///private-detail"),"could not reach"),
            (failed(warning+"Cannot connect to the Docker daemon at unix:///private-detail"),"could not reach"),
            (failed(warning+api+"no such file or directory"),"could not reach"),
            (failed(api+"permission denied"),"access denied"),
            (failed(warning+"unrecognized failure"),"unconfirmed"),
            (failed("WARNING: "+"x"*540+"\nNo such image: python:3.12-slim"),"image missing"),
            (failed("Error response from daemon: No such image: python:3.12-slim"),"image missing"),
            (subprocess.TimeoutExpired("docker",10),"timed out"),
            ("private-detail","invalid image ID"),
            (failed("unrecognized failure"),"unconfirmed"),
        ):
            with self.subTest(expected=expected):
                row = self.report(failure)
                self.assertFalse(row["available"])
                self.assertIn(expected,row["cpu_reason"])
                self.assertFalse(row["issue"])
        self.assertIn("unconfirmed",self.report("",override="private-detail")["cpu_reason"])

    def test_absent_metrics_are_not_a_confirmed_capacity_shortage(self):
        for field in ("ram_available_mib","load100"):
            with self.subTest(field=field),patch.dict(SAMPLE):
                del SAMPLE[field]
                result=self.report(IMAGE)
                self.assertFalse(result["available"])
                self.assertIn("not reported",result["cpu_reason"])

    def test_old_server_label_has_no_replacement_status(self):
        self.report(IMAGE)
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path))
        old={"label":"Previous","online":True,"revision":0}
        with patch.object(cloud_resources,"_inventory",return_value=dict(servers={"sequencer":old},providers={})):
            page=cloud_resources._report(service,None,None)
        self.assertNotIn("available",page["servers"]["sequencer"])

    def test_recovery_and_monitor_only_clear_the_reason(self):
        self.assertIn("cpu_reason",self.report(FileNotFoundError()))
        ready = self.report(IMAGE+"\n")
        self.assertTrue(ready["available"])
        self.assertNotIn("cpu_reason",ready)
        monitor = self.report(None,jobs=False)
        self.assertFalse(monitor["available"])
        self.assertNotIn("cpu_reason",monitor)


class Reporter(TestCase):
    def setUp(self):
        with patch.object(sys,"path",sys.path.copy()):
            from scripts import studio_reporter as reporter
        self.enterContext(patch.object(reporter,"metrics",return_value=SAMPLE))
        self.enterContext(patch.object(reporter.time,"sleep"))
        self.pair = self.enterContext(patch.object(reporter,"pairing",return_value=object()))
        self.send = self.enterContext(patch.object(reporter,"exchange"))
        self.run_job = self.enterContext(patch.object(reporter,"run_job",return_value="7"))
        self.main = reporter.main

    def run_reporter(self,results,*args):
        argv = ["reporter","--slot","sequencer",*args]
        with (patch.object(sys,"argv",argv), patch.object(subprocess,"check_output",side_effect=results) as inspect,
              redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out):
            status = self.main()
        self.assertNotIn("private-detail",out.getvalue()+err.getvalue())
        self.assertNotIn(IMAGE,out.getvalue()+err.getvalue())
        self.assertEqual(inspect.call_count,len(results))
        return status,err.getvalue()

    def test_local_checks_and_failed_startup_never_pair(self):
        self.assertEqual(self.run_reporter([],"--check"),(0,""))
        self.assertEqual(self.run_reporter([IMAGE],"--check","--jobs"),(0,"Local python:3.12-slim image confirmed\n"))
        for mode in (("--check",),("--origin","https://fixture.invalid")):
            status,error = self.run_reporter([FileNotFoundError("private-detail")],"--jobs",*mode)
            self.assertEqual(status,2)
            self.assertIn("Docker CLI not found",error)
            self.assertNotIn("HTTPS",error)
        self.pair.assert_not_called()
        self.send.assert_not_called()

    def test_recheck_at_dispatch_and_return_receipt_after_image_disappears(self):
        new = "sha256:"+"b"*64
        for checked, output in ((IMAGE,"7"),(new,"failed")):
            with self.subTest(output=output):
                offers, receipts = [], []
                def exchange(origin,token,data,op):
                    if op=="heartbeat":
                        offers.append(data["offer"])
                        return {"unpaired":True} if len(offers)==4 else {"ok":True}
                    if "job" in data:
                        receipts.append(data)
                        return {"ok":True}
                    return dict(ok=True,job=1,program="print(7)")
                self.send.side_effect = exchange
                self.run_job.reset_mock()
                status,error = self.run_reporter([IMAGE,checked,FileNotFoundError(),FileNotFoundError(),new],
                                                 "--jobs","--origin","https://fixture.invalid")
                self.assertEqual(status,1)
                self.assertEqual(offers,[True,False,False,True])
                self.assertEqual(error.count("Docker CLI not found"),1)
                self.assertEqual(self.run_job.call_count,int(checked==IMAGE))
                self.assertEqual(receipts,[dict(slot="sequencer",job=1,output=output,image=IMAGE)])
