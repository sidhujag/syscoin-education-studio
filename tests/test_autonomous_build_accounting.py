"""Count real local worker attempts separately from acknowledged build results."""
from importlib.util import find_spec
import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from scripts import autonomous_build as pilot
from tests.native_pg_fixture import native_workspace


@skipUnless(find_spec("wasmtime") and which("make") and which("cc"), "Requires tools, GNU make and C")
class BuildAccounting(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "pilot"
        self.workspace = self.enterContext(native_workspace("demo"))

    def check_report(self, result):
        report = json.loads((self.root / "report.json").read_text())
        calls = 0
        unpriced = set()
        for member in [*pilot.LIMITS, "studio"]:
            path = self.root / (member + ".db")
            with (pilot.org_store.database(self.workspace) if member == "studio" else pilot.Agent(path).store()) as db:
                if member != "studio":
                    count, = db.execute("SELECT count(*) FROM agent_model_runs").fetchone()
                    self.assertLessEqual(count, pilot.LIMITS[member])
                    calls += count
                unpriced.update(charge for charge, in db.execute("""SELECT charge_ref FROM org_cost_usage
                    LEFT JOIN org_cost_receipts USING(charge_ref) WHERE kind='tools'
                    AND state!='native' AND cost_micros IS NULL"""))
        self.assertGreater(calls, 0)
        self.assertEqual((result["calls"], report["calls"]), (calls, calls))
        combined = report["expenses"]["combined"]
        self.assertEqual(combined["kinds"]["ordinary"], calls)
        self.assertGreater(combined["unknown"], 0)
        self.assertEqual(combined["unknown"], len(unpriced))
        self.assertEqual(combined["unknown"], combined["kinds"]["tools"])
        self.assertIsNone(combined["per_outcome_micros"])
        self.assertEqual(report["expenses"], pilot._ledger(self.root,self.workspace))
        return report["before"]

    def test_review_permission_hold_counts_call_without_a_delivery(self):
        authorize = pilot.Studio.authorize

        def restrict(studio, agent, *, kinds, **options):
            return authorize(studio, agent, kinds=set(kinds) - {"review"}, **options)

        with patch.object(pilot.Studio, "authorize", restrict):
            result = pilot.run(self.root,self.workspace)
        before = self.check_report(result)
        self.assertEqual((result["state"], result["calls"], result["deliveries"]), ("held", 1, 0))
        self.assertEqual(before["active"]["state"], "running")
        self.assertNotIn("calls", before["active"])
        self.assertEqual(sum(job.get("calls", 0) for job in before["jobs"]), 0)

    def test_interrupted_receipt_cannot_mask_or_overwrite_a_success(self):
        self.root.mkdir()
        path = self.root / "check.json"
        with patch.object(pilot.os, "fsync", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                pilot._write(path, {"passed": True})
        self.assertFalse(path.exists())
        pilot._write(path, {"passed": True})
        with self.assertRaises(FileExistsError):
            pilot._write(path, {"passed": False})
        self.assertEqual(json.loads(path.read_text()), {"passed": True})

    def lose_compile_receipt(self, number):
        pilot.prepare(self.root,self.workspace)
        verify = pilot.CompileCheck.verify
        operations = []

        def lose(check, *args, **options):
            receipt = verify(check, *args, **options)
            self.assertTrue(receipt["passed"])
            operations.append(options["operation"])
            if len(operations) == number:
                raise OSError("The successful compile receipt was lost.")
            return receipt

        with patch.object(pilot.CompileCheck, "verify", lose):
            for _ in range(20):
                step = pilot.workshop(self.root,self.workspace).tick()
                if step["state"] == "review":
                    pilot.scripted_vote(self.root,self.workspace,step)
                if step["state"] == "held":
                    break
        self.assertEqual(step["state"], "held")
        result = pilot._report(self.root,self.workspace,[step])
        before = self.check_report(result)
        operation = before["active"]["operation"]
        self.assertEqual(operation, operations[number - 1])
        self.assertTrue((self.root / f"verify-{operation}.json").exists())
        self.assertEqual(result["deliveries"], number - 1)
        self.assertEqual(pilot.workshop(self.root,self.workspace).board.inspect(), before)
        with patch.object(pilot, "_build", side_effect=AssertionError("Do not repeat the compile")):
            recovered = pilot.workshop(self.root,self.workspace).tick()
        self.assertEqual((recovered["operation"], recovered["state"]), (operation, "verified"))
        self.assertEqual(pilot._ledger(self.root,self.workspace), result["expenses"])

    def test_lost_successful_compile_receipt_needs_board_acknowledgement(self):
        self.lose_compile_receipt(1)

    def test_later_hold_keeps_prior_answers_and_can_still_finish(self):
        self.lose_compile_receipt(2)
        for _ in range(30):
            step = pilot.workshop(self.root,self.workspace).tick()
            if step["state"] == "review":
                pilot.scripted_vote(self.root,self.workspace,step)
            if step["state"] in ("held", "completed"):
                break
        self.assertEqual(step["state"], "completed")

    def test_complete_run_reconciles_model_calls_and_approved_answers(self):
        result = pilot.run(self.root,self.workspace)
        before = self.check_report(result)
        self.assertEqual((result["state"], result["deliveries"]), ("completed", 4))
        self.assertIsNone(before["active"])
        self.assertEqual(result["calls"], sum(job["calls"] for job in before["jobs"]))
        self.assertEqual({job["need"] for job in before["jobs"] if job["state"] == "verified"},
                         set(before["goals"]))
        self.assertEqual(len(pilot.workshop(self.root,self.workspace).board.inspect()["missing"]), 1)
