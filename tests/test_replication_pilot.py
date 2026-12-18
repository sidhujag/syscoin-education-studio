"""Offline onboarding replication with the shipped sample and two fresh interpreters."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import replication_audit as audit, replication_pilot as pilot


class ReplicationPilot(TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Keep the study offline.")))

    def execute(self, observations=None, folder="run"):
        return pilot.run(self.out/folder, objective="Measure the sample's onboarding obstacle.",
                         observations=observations if observations is not None else pilot.reports())

    def test_fresh_cohort_retains_wrong_network_and_both_unsuccessful_approaches(self):
        observations = pilot.reports()
        self.assertEqual(len(observations), 6)
        for row in observations:
            self.assertEqual(set(row), {"participant","target","input","actual","message"})
        result = self.execute(observations)
        self.assertEqual((result["hypothesis"], result["decision"]), ("hexadecimal-input","replicated"))
        evidence = result["evidence"]
        self.assertEqual(evidence["sample"],"zksys-genesis-1.0.0")
        self.assertEqual(evidence["baseline"]["matched"],5)
        failure, = evidence["baseline"]["failures"]
        self.assertEqual((failure["selected"], failure["status"], failure["other_chain"]),
                         (5700, "wrong-network", "head"))
        self.assertEqual(evidence["negative"],["decimal-only","hex-only"])
        self.assertEqual({k:v["matched"] for k,v in evidence["methods"].items()},
                         {"decimal-only":3,"hex-only":3,"prefix-aware":6})
        self.assertEqual(evidence["methods"]["decimal-only"]["failures"][0]["status"],"parse-rejected")
        self.assertEqual(evidence["methods"]["hex-only"]["failures"][0]["selected"], int("57057",16))
        self.assertEqual(result["engineering"],[dict(input="0xdee1",expected=57057),
                                                dict(input="57057",expected=57057)])
        self.assertEqual(result["engineering_controls"],[dict(input="0x1644",expected=5700),
                                                         dict(input="5700",expected=5700)])
        self.assertIn("zkSYS Genesis", result["hint"])
        self.assertIn("57057 (0xdee1)", result["hint"])
        self.assertIn("Tanenbaum 5700", result["hint"])
        self.assertEqual((result["calls"], result["cost_micros"], result["human_interventions"]), (0,None,0))
        self.assertGreaterEqual(result["elapsed_ms"],0)
        plan = json.loads((self.out/"run/replication-plan.json").read_text())
        self.assertEqual(pilot._hash(plan),result["replication"]["commitment"])
        self.assertEqual(plan["evidence"],evidence)
        self.assertEqual(json.loads((self.out/"run/replication.json").read_text()),result)

    def test_different_failure_patterns_choose_different_hypotheses(self):
        rows = pilot.reports()
        rows[0]["actual"], rows[0]["message"] = 5700, "wrong-network"
        equal = self.execute(rows)
        self.assertEqual(equal["evidence"]["baseline"]["matched"],4)
        self.assertEqual(equal["hypothesis"],"network-selection")
        rows[-1]["actual"], rows[-1]["message"] = 57057, "head"
        decimal = self.execute(rows,"decimal")
        self.assertEqual(decimal["hypothesis"],"decimal-input")
        self.assertIn("decimal",decimal["hint"])
        self.assertNotEqual(decimal["hint"],equal["hint"])
        self.assertNotEqual(equal["replication"]["seed"],decimal["replication"]["seed"])

    def test_a_local_winner_can_lose_the_independent_test(self):
        # In the pilot data a reader that assumes all settings are hex
        # now looks ideal. It fails unseen decimal settings in replication.
        rows = pilot.reports()
        for row in rows:
            if row["input"] == "57057":
                row["input"] = "dee1"
        result = self.execute(rows)
        self.assertEqual(result["evidence"]["candidate"], "hex-only")
        self.assertEqual(result["evidence"]["methods"]["hex-only"]["matched"],6)
        check = result["replication"]
        self.assertEqual(check["scores"][check["selected"]]["matched"],8)
        self.assertFalse(check["passed"])
        self.assertEqual((result["decision"],result["hint"],result["engineering"]), ("hold","",[]))

    def test_existing_success_tie_empty_or_bad_target_cannot_trigger_replication(self):
        clean = pilot.reports()
        clean[-1].update(actual=57057,message="head")
        same = [dict(row,input="0xdee1") for row in pilot.reports()]
        other = [dict(row,input="5700") for row in pilot.reports()]
        with patch.object(subprocess, "run", side_effect=AssertionError("No proposed improvement.")):
            for index, rows in enumerate((clean, same, [], other)):
                with self.subTest(case=index):
                    result=self.execute(rows,str(index))
                    self.assertEqual((result["decision"],result["engineering"],result["hint"]),
                                     ("inconclusive",[],""))

    def test_deduplication_and_deidentification(self):
        rows = pilot.reports()
        a = self.execute(rows,"a")
        rows[0]["participant"] = "synthetic-private-reference"
        b = self.execute([*reversed(rows),dict(rows[0])],"b")
        self.assertEqual(a["evidence"],b["evidence"])
        self.assertNotEqual(a["observations_digest"],b["observations_digest"])
        self.assertEqual(a["replication"]["commitment"],b["replication"]["commitment"])
        self.assertNotIn("synthetic-private-reference",json.dumps(b))
        self.assertEqual(b["evidence"]["baseline"]["trials"],6)

    def test_false_status_duplicate_conflict_and_non_handoff_rows_are_rejected(self):
        rows = pilot.reports()
        for change in (dict(message="wrong-network"),dict(target="Tanenbaum"),dict(actual=True),
                       dict(input="5_7057"),dict(email="example.invalid"),dict(participant="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.execute([dict(rows[0],**change)])
        with self.assertRaisesRegex(ValueError,"Conflicting"):
            self.execute([*rows,dict(rows[0],actual=5700,message="wrong-network")])
        self.assertFalse((self.out/"run/replication.json").exists())

    def test_source_change_and_duplicate_invocation_do_not_replace_a_receipt(self):
        with patch.object(pilot,"SOURCE","a"*64), self.assertRaisesRegex(ValueError,"pinned"):
            self.execute()
        before = self.execute()
        with self.assertRaises(FileExistsError):
            self.execute([])
        self.assertEqual(json.loads((self.out/"run/replication.json").read_text()),before)

    def test_loss_or_malformed_receipt_holds_every_handoff(self):
        for index, error in enumerate((subprocess.TimeoutExpired("auditor", 1), None)):
            process = subprocess.CompletedProcess([],0,stdout='{"trials":16}')
            with patch.object(subprocess,"run",side_effect=error,return_value=process):
                result = self.execute(folder=str(index))
                self.assertEqual(result["decision"],"hold")
                self.assertFalse(result["engineering"] or result["engineering_controls"] or result["hint"])
                self.assertTrue(result["evidence"]["negative"])

    def test_auditor_sees_only_the_prior_commitment_and_replays_after_unblinding(self):
        invoke = subprocess.run
        requests = []

        def record(command, **kwargs):
            requests.append((command,kwargs))
            self.assertTrue((self.out/"run/replication-plan.json").is_file())
            self.assertFalse((self.out/"run/replication.json").exists())
            return invoke(command, **kwargs)

        with patch.object(subprocess,"run",side_effect=record):
            result = self.execute()
        (command, kwargs), = requests
        self.assertEqual(command[:3],[sys.executable,"-I","-B"])
        self.assertEqual(Path(command[3]).name,"replication_audit.py")
        self.assertEqual(kwargs["env"],{})
        receipt = result["replication"]
        self.assertEqual(kwargs["input"],receipt["commitment"])
        self.assertRegex(kwargs["input"],"^[a-f0-9]{64}$")
        self.assertEqual(receipt["trials"],16)
        self.assertEqual(sorted(s["matched"] for s in receipt["scores"].values()),[8,8,16])
        self.assertEqual(receipt["scores"][receipt["selected"]]["matched"],16)
        for method in pilot.BASES:
            self.assertNotIn(method, json.dumps(receipt))
        replay = audit.audit(receipt["commitment"], seed=receipt["seed"])
        self.assertEqual(replay, {k:v for k,v in receipt.items() if k not in ("selected","passed")})

    def test_predictor_gets_no_expected_answers_candidate_names_or_fixture_seed(self):
        seed = "5"*32
        with patch.object(subprocess,"run",wraps=subprocess.run) as process:
            receipt = audit.audit(sha256(b"test").hexdigest(), seed=seed)
        request = json.loads(process.call_args.kwargs["input"])
        self.assertEqual(set(request),{"nonce","inputs"})
        self.assertNotIn(seed,json.dumps(request))
        self.assertEqual(request["inputs"],receipt["inputs"])
        self.assertTrue(all(type(v) is str for v in request["inputs"]))
        self.assertEqual(len(set(request["inputs"])),16)
        self.assertEqual(len({int(v,0) for v in request["inputs"]}),8)

    def test_constant_network_setting_cannot_pass_the_audit(self):
        cases = audit.challenges("f"*32)
        passed = sum(audit.verify(57057,n,h) for _,n,h in cases)
        self.assertEqual(passed,2)
        self.assertTrue(all(audit.verify(n,n,h) for _,n,h in cases))

    def test_cli_runs_from_an_empty_directory_without_site_packages(self):
        script = Path(pilot.__file__).resolve()
        process = subprocess.run([sys.executable,"-I","-B",str(script),"results","--objective","Check testnets"],
                                 cwd=self.out,env={},capture_output=True,text=True,timeout=30,check=True)
        record = json.loads(process.stdout)
        self.assertEqual(record["objective"],"Check testnets")
        self.assertEqual(record["decision"],"replicated")
        self.assertEqual(record,json.loads((self.out/"results/replication.json").read_text()))
