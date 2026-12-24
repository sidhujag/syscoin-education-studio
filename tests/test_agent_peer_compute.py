"""Two signed placements on encrypted block fixtures. No program or connection is run."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_cloud, agent_peer_compute as client
from studio import org_fleet, org_formation, org_peer_compute as cpu, org_shared_work
from tests.peer_workspace import peer_workspace
from tests.independent_fixtures import current
from tests.test_peer_records import HTTPStatusError


IMAGE = "sha256:" + "e" * 64
PROGRAM = "print([9007199254740993, 1 / 400])\n"
OUTPUT = "[9007199254740993,0.0025]"


class PeerCompute(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.run"):
            self.enterContext(patch(method, side_effect=AssertionError("No network or program execution.")))
        w = self.w = self.enterContext(peer_workspace(postgres=False))
        with w.db(write=True) as db:
            plan = current(org_formation.packet(db, "", w.now, reorganize=True))
            plan[w.names[1]]["rank"] = "manager"
            plan[w.names[0]]["manager"] = plan[w.names[1]]["application"]
            org_formation.apply(db, "", w.now, dict(placements=list(plan.values())), reorganize=True)
            org_shared_work.change(db, w.now, w.goal, True)
            sample = dict(cores=4, load100=100, ram_available_mib=3000,
                          disk_total_mib=20000, disk_free_mib=12000)
            org_fleet.sample(db, "worker", 1, "Build worker", w.now, sample, jobs=True, offer=True)
            self.assertTrue(cpu.offer(db, "worker", 1, w.now, IMAGE))
            actors = cpu.owner(db, w.now, deployment="fixture")["actors"]
            scope = next(v["scope"] for v in actors if v["actor"] == w.members[0])
            cpu.decide(db, w.now, dict(action="grant", actor=w.members[0], scope=scope, slot="worker",
                       revision=1, limit=2, minutes=10, operation="permit"), deployment="fixture")
        self.a, self.manager = (client.Client(a, w.transport) for a in w.agents)
        grant, = self.a.status()["grants"]
        self.grant = grant["id"]
        self.data = dict(operation="sample", purpose="Check the two public values.",
                         program=PROGRAM, grant=grant["grant"])

    def lose(self, request):
        self.dropped = request
        self.ack = self.w.transport(request)["result"]
        raise TimeoutError("Reply lost after commit.")

    def running(self):
        w = self.w
        job = self.a.submit(**self.data)["id"]
        with w.db(write=True) as db:
            task = cpu.claim(db, w.now, "worker", 1, IMAGE, deployment="fixture")
        self.assertEqual((task["job"], task["program"]), (job, PROGRAM))
        self.assertEqual(self.a.pull(job, grant=self.data["grant"])["state"], "claimed")
        with w.db(write=True) as db:
            self.assertTrue(cpu.preflight(db, w.now, "worker", 1, task, deployment="fixture"))
        self.assertEqual(self.manager.inspect(job)["state"], "running")
        return task

    def test_lost_write_and_explicit_replay_after_restart(self):
        self.w.reopen(0).remember("Private review schedule")
        with self.assertRaises(TimeoutError):
            client.Client(self.w.reopen(0), self.lose).submit(**self.data)
        self.assertNotIn("Private review schedule", json.dumps(self.dropped))
        send = Mock(wraps=self.w.transport)
        cold = client.Client(self.w.reopen(0), send)
        with self.assertRaises(ValueError):
            cold.submit(**dict(self.data, program=PROGRAM.strip()))
        send.assert_not_called()
        self.assertEqual(cold.submit(**self.data), self.ack)
        self.assertNotEqual(send.call_args.args[0]["nonce"], self.dropped["nonce"])
        queued = cold.pull(self.ack["id"], grant=self.data["grant"])
        self.assertNotIn("output", queued)
        self.assertEqual(queued["request"], self.dropped)
        self.assertEqual(cold.status()["grants"][0]["used"], 1)

    def test_exact_output_and_independent_proof_after_reopen(self):
        task = self.running()
        with self.w.db(write=True) as db:
            self.assertTrue(cpu.finish(db, self.w.now, "worker", 1, task, OUTPUT))
        job = task["job"]
        result = self.a.pull(job, grant=self.data["grant"])
        manager = client.Client(self.w.reopen(1), self.w.transport)
        record = manager.inspect(job)
        self.assertEqual((record["output"], record["proof"]), (OUTPUT, result["proof"]))
        facts = client.verify(record, workspace=manager.workspace, job=job)
        self.assertEqual((facts["identity"], facts["program"], facts["purpose"]),
                         (self.w.reopen(0).identity, PROGRAM, self.data["purpose"]))
        self.assertNotIn("name", facts)
        self.assertNotIn("grant_state", facts)
        # A different valid signature for the same data still isn't the original request.
        retry = wire._request(self.w.reopen(0), "compute", record["request"]["data"], "")
        for key, value in dict(id=True, actor="other", program=PROGRAM.strip(), purpose="Something else",
                               output="[9007199254740992,0.0025]", request=retry, state="running",
                               output_sha256="0"*64, program_sha256="0"*64).items():
            with self.subTest(field=key), self.assertRaises(ValueError):
                client.verify(dict(record, **{key: value}), workspace=manager.workspace, job=job)
        for field in ("proof", "request"):
            altered = deepcopy(record)
            altered[field]["signature"] = "0" * 128
            with self.assertRaises(ValueError):
                client.verify(altered, workspace=manager.workspace, job=job)
        with self.assertRaises(ValueError):
            client.verify(record, workspace="1" * 64, job=job)
        with self.assertRaises(ValueError):
            client.verify(record, workspace=manager.workspace, job=job + 1)

    def test_unknown_result_and_explicit_replay_do_not_requeue(self):
        task = self.running()
        with self.w.db(write=True) as db:
            self.assertTrue(cpu.lost(db, self.w.now, "worker", 1, task))
        self.assertEqual(self.a.submit(**self.data)["id"], task["job"])
        status = self.a.pull(task["job"], grant=self.data["grant"])
        self.assertEqual(status["state"], "unknown")
        self.assertNotIn("output", status)
        self.assertEqual(len(self.a.status()["jobs"]), 1)

    def test_scoped_inspection_and_lost_revocation(self):
        job = self.a.submit(**self.data)["id"]
        self.assertFalse(self.a.overview()["grants"])
        review = self.manager.overview()
        self.assertNotIn("request", review["jobs"][0])
        self.assertNotIn(PROGRAM, json.dumps(review))
        self.assertNotIn(self.data["grant"], json.dumps(review))
        with self.assertRaises(HTTPStatusError):
            self.a.inspect(job)
        with self.assertRaises(HTTPStatusError):
            self.manager.pull(job, grant=self.data["grant"])
        stop = dict(operation="stop-1", reason="The question changed.")
        with self.assertRaises(HTTPStatusError):
            self.a.revoke(self.grant, **stop)
        with self.assertRaises(TimeoutError):
            client.Client(self.w.reopen(1), self.lose).revoke(self.grant, **stop)
        cold = client.Client(self.w.reopen(1), self.w.transport)
        self.assertEqual(cold.revoke(self.grant, **stop), self.ack)
        self.assertEqual(cold.inspect(job)["state"], "cancelled")
        self.assertFalse(self.a.status()["grants"])
        with self.assertRaises(HTTPStatusError):
            self.a.submit(**self.data)
        with self.assertRaises(HTTPStatusError):
            self.a.pull(job, grant=self.data["grant"])

    def test_unapproved_inputs_and_paused_worker_never_send(self):
        transport = Mock()
        transport.studio_origin = ""
        a = self.w.reopen(0)
        c = client.Client(a, transport)
        for change in (dict(program="print('text')"), dict(purpose="https://example.invalid"),
                       dict(grant=""), dict(operation="")):
            with self.assertRaises(ValueError):
                c.submit(**dict(self.data, **change))
        unreachable = client.Client(a, Mock(side_effect=TimeoutError, studio_origin=""))
        with self.assertRaises(TimeoutError):
            unreachable.submit(**self.data)
        a.pause()
        with self.assertRaises(ValueError):
            c.status()
        a.resume()
        with self.assertRaises(ValueError):
            client.Client(a, transport).submit(**self.data)
        transport.assert_not_called()

    def test_former_supervisor_cannot_use_the_old_scope(self):
        job = self.a.submit(**self.data)["id"]
        saved = self.manager.inspect(job)
        w = self.w
        with w.db(write=True) as db:
            plan = current(org_formation.packet(db, "", w.now, reorganize=True))
            plan[w.names[0]]["manager"] = plan[w.names[1]]["manager"]
            org_formation.apply(db, "", w.now, dict(placements=list(plan.values())), reorganize=True)
        self.assertFalse(self.manager.overview()["grants"])
        with self.assertRaises(HTTPStatusError):
            self.manager.inspect(job)
        with self.assertRaises(HTTPStatusError):
            self.manager.revoke(self.grant, operation="later", reason="Changed branch.")
        with self.assertRaises(HTTPStatusError):
            self.a.pull(job, grant=self.data["grant"])
        self.assertEqual(client.verify(saved, workspace=self.manager.workspace, job=job)["state"], "queued")

    def invoke(self, actor, *args, offline=False):
        out = StringIO()
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(self.w.fleet(actor))), \
             patch.object(wire, "https", return_value=self.w.transport) as connect, redirect_stdout(out):
            self.assertEqual(client.main(["--cloud", "worker", *args]), 0)
            if offline:
                connect.assert_not_called()
        return json.loads(out.getvalue())

    def test_cli_manual_approval_and_detached_verification(self):
        file = Path(self.enterContext(TemporaryDirectory())) / "choice.json"
        file.write_text(json.dumps(self.data))
        for flags in ([], ["--approv"]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                client.main(["--cloud", "worker", "submit", str(file), *flags])
        job = str(self.invoke(0, "submit", str(file), "--approve")["id"])
        self.assertEqual(self.invoke(0, "pull", job, "--grant", self.data["grant"])["state"], "queued")
        file.write_text(json.dumps(self.invoke(1, "inspect", job)))
        facts = self.invoke(1, "verify", job, str(file), offline=True)
        self.assertEqual(facts["program"], PROGRAM)
        file.write_text(json.dumps(dict(operation="stop", reason="Check inputs again.", id=self.grant)))
        self.assertEqual(self.invoke(1, "revoke", str(file), "--approve")["state"], "revoked")
