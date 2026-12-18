"""A real local controller bridge and two disposable RPC services. No live credentials."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import ops_node, ops_pilot, ops_probe
from studio import cloud_rpc_runner, org_rpc_runbook as rpc, org_store


class LocalMaintenance(TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))/"pilot output"
        root.mkdir()
        cls.existing = root/"workspace.db"
        cls.existing.write_text("unrelated")
        with patch.dict(os.environ, {"STUDIO_RPC_ROLLOUTS": "disabled-in-parent"}):
            cls.report = ops_pilot.run(root)
            cls.parent_manifest = os.environ["STUDIO_RPC_ROLLOUTS"]
        cls.paths = {k:Path(v) for k,v in cls.report["evidence"].items()}
        cls.journal = [json.loads(line) for line in cls.paths["journal"].read_text().splitlines()]
        cls.first, cls.retry = cls.report["attempts"]

    def test_fresh_isolated_workspace_and_no_provider_turns(self):
        self.assertEqual(self.existing.read_text(), "unrelated")
        self.assertEqual(self.parent_manifest, "disabled-in-parent")
        self.assertEqual(cloud_rpc_runner._EXECUTABLE, "/opt/studio/bin/testnet-rpc-runner")
        self.assertEqual(json.loads(self.paths["report"].read_text()), self.report)
        self.assertEqual(self.report["cost_micros"], 0)
        self.assertEqual(self.report["human_interventions"], 0)
        self.assertEqual(len([v for v in self.report["simulated_admin_actions"] if v.startswith("Approve")]), 2)
        with org_store.database(self.paths["workspace"]) as db:
            self.assertEqual(org_store.settings(db)["goal"], ops_pilot.OBJECTIVE)
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)

    def test_active_incident_clears_only_after_service_restart(self):
        recovery = self.report["recovery"]
        self.assertEqual(recovery["failure"], "connection refused")
        for node in (recovery["standby"], recovery["restored"]):
            self.assertTrue(node["serving"])
            self.assertEqual(node["results_sha256"], self.report["baseline"]["results_sha256"])
        with org_store.database(self.paths["workspace"]) as db:
            event = db.execute("SELECT * FROM org_events WHERE id=?", (recovery["incident"],)).fetchone()
            self.assertEqual(event["peer_id"], "engineering")
            self.assertIn("failed", event["title"])
            self.assertTrue(event["resolved_at"])
            self.assertFalse(event["unread"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_servers WHERE service='active' AND issue=''")
                             .fetchone()[0], 2)

    def test_grants_and_confirmed_step_replay_use_only_two_claims(self):
        with org_store.database(self.paths["workspace"]) as db:
            rows = db.execute("""SELECT o.*, c.outcome, c.spent_micros, g.day_limit, g.actor AS permitted,
                                      g.target AS approved_scope, g.max_micros
                FROM org_operations o JOIN org_grant_claims c ON o.claim=c.id
                JOIN org_grants g ON c.grant_id=g.id ORDER BY o.id""").fetchall()
        self.assertEqual([row["outcome"] for row in rows], ["failed", "succeeded"])
        self.assertNotEqual(rows[0]["scope"], rows[1]["scope"])
        stages = {}
        for row in rows:
            self.assertEqual(row["actor"], "operations")
            self.assertEqual(row["permitted"], row["actor"])
            self.assertEqual(row["approved_scope"], row["scope"])
            self.assertEqual((row["day_limit"], row["max_micros"], row["spent_micros"]), (1, 0, 0))
            for item in json.loads(row["receipt"])["stages"]:
                stages[item["request_id"]] = item["step"]
        self.assertEqual(len(stages), 16)
        self.assertEqual(len(self.journal), 16)
        for record in self.journal:
            request, reply = record["request"], record["reply"]
            expected = rpc.Request(rpc.Plan(**request["plan"]), request["step"], request["sequence"], 0)
            self.assertEqual(request, expected.payload())
            self.assertEqual(stages.pop(request["request_id"]), request["step"])
            self.assertEqual(reply["request_id"], request["request_id"])
            self.assertEqual((reply["status"], reply["cost_micros"]), ("ok", 0))

    def test_wrong_hash_cannot_pass_a_successful_http_response(self):
        self.assertEqual((self.first["state"], self.first["reason"]), ("rolled_back", "errors"))
        self.assertEqual(self.first["stages"], ["preflight", "drain", "drained", "apply", "candidate",
                                               "rollback", "reverted", "recover", "recovered"])
        bad = self.first["canary"]
        self.assertTrue(bad["ready"])
        self.assertFalse(bad["serving"])
        self.assertEqual(bad["version"], ops_node.digest("stale"))
        self.assertEqual((bad["requests"], bad["mismatches"]), (100, 100))
        self.assertNotEqual(bad["results_sha256"], self.report["baseline"]["results_sha256"])
        self.assertEqual(self.first["primary"]["version"], ops_node.digest("baseline"))
        for record in self.journal:
            if "observation" not in record["reply"]:
                continue
            data = record["reply"]["observation"]
            self.assertTrue(data["peer"]["serving"])
            self.assertEqual(data["peer"]["version"], ops_node.digest("baseline"))
            self.assertEqual(data["peer"]["mismatches"], 0)
            step = record["request"]["step"]
            self.assertEqual(data["target"]["serving"], step in ("preflight", "recovered", "served"))
            if step == "reverted":
                self.assertEqual(data["target"]["version"], ops_node.digest("baseline"))
                self.assertEqual(data["target"]["mismatches"], 0)

    def test_same_developer_queries_measure_real_sqlite_work_and_space(self):
        self.assertEqual(self.retry["state"], "verified")
        self.assertEqual(self.retry["stages"][-3:], ["candidate", "restore", "served"])
        self.assertEqual(self.retry["primary"]["version"], ops_node.digest("indexed"))
        values = [(hex(n), "0x"+ops_probe.expected(n)) for n in ops_probe.SAMPLE]
        digest = sha256(json.dumps(values).encode()).hexdigest()
        for node in (self.report["baseline"], self.first["primary"], self.retry["canary"],
                     self.retry["primary"], self.retry["standby"]):
            self.assertEqual(node["chain_id"], 57057)
            self.assertEqual(node["results_sha256"], digest)
            self.assertEqual(node["mismatches"], 0)
        saved = self.report["optimization"]
        self.assertEqual(saved["before"], self.report["baseline"]["sqlite_vm_steps"])
        self.assertEqual(saved["after"], self.retry["primary"]["sqlite_vm_steps"])
        self.assertGreater(saved["after"], 0)
        self.assertLess(saved["after"], saved["before"])
        self.assertGreater(saved["additional_db_bytes"], 0)
