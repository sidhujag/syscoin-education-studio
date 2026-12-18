"""No accounts or RPC. Every reported observation came from a local zipapp and verifier."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import developer_adaptive as policy, developer_pilot as pilot
from studio import developer_evidence as proof, org_learning, org_store as store


HELP = ("Use zkSYS Genesis, chain ID 57057 (0xdee1). Tanenbaum 5700 is a different network. "
        "Convert 0x-prefixed values from hexadecimal.")


class Adaptive(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(policy._CONTROLS,clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline test only")))

    def verify_trace(self, report):
        paths = {k:Path(v) for k,v in report["artifacts"].items()}
        self.assertTrue(all(p.exists() for p in paths.values()))
        self.assertEqual(json.loads(paths["summary"].read_text()),report)
        self.assertEqual(proof.digest(report["guide"].encode()),report["trial"]["guide_digest"])
        self.assertEqual(report["repeat"]["guide_digest"],report["trial"]["guide_digest"])
        self.assertEqual(paths["guide"].read_text().strip(),report["guide"])
        self.assertIsNone(report["cost_micros"])
        self.assertEqual((report["provider_fees_micros"],report["human_interventions"]),(0,0))
        self.assertEqual(report["consenting_participants"],18)
        stages = report["cost_observations"]
        self.assertEqual(sum(r["local_executions"] for r in stages),report["local_executions"])
        self.assertEqual(sum(r["simulated_calls"] for r in stages),report["simulated_calls"])
        self.assertEqual(sum(report["calls_by_day"].values()),report["simulated_calls"])
        with store.database(paths["workspace"]) as db:
            calls = {k:v for k,v in db.execute("""SELECT date(sent_at,'unixepoch'),count(*)
                FROM org_turns WHERE charged=1 GROUP BY 1""")}
            self.assertEqual(report["calls_by_day"],calls)
            self.assertGreater(report["peak_24h_calls"],0)
            self.assertLessEqual(report["peak_24h_calls"],report["budget_calls_per_day"])
            final = db.execute("SELECT max(finished_at) FROM org_turns").fetchone()[0]+store.DAY
            if report["after_withdrawal"]:
                self.assertEqual(org_learning.lessons(db,final),[])
        traces = [json.loads(line) for line in paths["runs"].read_text().splitlines()]
        verified = {}
        key = paths["observer"].read_text().strip()
        for row in traces:
            payload = row["observation"]
            checked = proof.verified(key,payload["challenge"],payload)
            self.assertEqual(checked["artifact"],proof.digest((paths["runs"].parent/row["sample"]).read_bytes()))
            self.assertEqual(payload["output"],proof.digest(proof.canonical(row["output"])))
            self.assertNotIn(checked["receipt"],verified)
            verified[checked["receipt"]] = checked
        choices = [json.loads(line) for line in paths["choices"].read_text().splitlines()]
        self.assertEqual(len({r["observation"]["participant"] for r in choices}),18)
        for i,group in enumerate(("baseline","trial","repeat")):
            attempts = choices[i*6:i*6+6]
            self.assertEqual([c["profile"] for c in attempts],[p._asdict() for p in policy.PROFILES])
            built = [verified[c["receipt"]] for c in attempts if verified[c["receipt"]]["passed"]]
            follow = [verified[c["return_receipt"]] for c in attempts if c["returned"]]
            self.assertEqual(report[group]["builds"],len(built))
            self.assertEqual(report[group]["returns"],len(follow))
            self.assertTrue({r["artifact"] for r in follow}<={r["artifact"] for r in built})
        self.assertEqual(report["local_executions"],2*len(traces)+
                         sum(r["local_executions"] for r in stages if r["stage"]=="original_probe"))

    def test_matching_guide_in_same_process_uses_the_observed_control_once(self):
        probe = pilot.control_telemetry(self.root)
        self.assertEqual(len(probe["observations"]),6)
        for record in probe["observations"]:
            self.assertEqual(set(record),{"participant","target","input","actual","message"})
        self.assertEqual([(r["input"],r["actual"]) for r in probe["observations"] if r["message"]=="wrong-network"],
                         [("0xdee1",5700)])
        report = pilot.run_adaptive(probe["output"],hint=HELP)
        self.assertEqual(report["control_mode"],"continued")
        self.assertEqual(report["baseline"],probe["baseline"])
        self.assertEqual(report["local_executions"],60)
        self.assertEqual(report["simulated_human_actions"]["consents"],18)
        for phase in ("trial","repeat"):
            row = report[phase]
            self.assertEqual((row["builds"],row["returns"],row["decision"]),(6,5,"adopt"))
            self.assertEqual(len(set(row["reviewers_checked"])),2)
            self.assertTrue(row["verified"])
        self.assertEqual(report["repeat"]["reused_from"],report["trial"]["id"])
        self.assertEqual(report["prior_lesson"]["id"],report["trial"]["id"])
        self.assertEqual(report["after_withdrawal"],["withdrawn","withdrawn"])
        self.verify_trace(report)

    def test_restarted_process_never_reuses_old_signing_authority(self):
        output = subprocess.check_output([sys.executable,"-B","-m","scripts.developer_pilot",
            "--control-only","--output",str(self.root)],cwd=Path(__file__).resolve().parents[1])
        probe = json.loads(output)
        original = Path(probe["artifacts"]["workspace"])
        before = proof.digest(original.read_bytes())
        old_key = Path(probe["artifacts"]["observer"]).read_text()
        report = pilot.run_adaptive(probe["output"],hint=HELP)
        self.assertEqual(report["control_mode"],"matched_restart")
        self.assertNotEqual(Path(report["artifacts"]["observer"]).read_text(),old_key)
        self.assertEqual(proof.digest(original.read_bytes()),before)
        self.assertEqual(report["observations_digest"],probe["observations_digest"])
        self.assertNotEqual(report["baseline"]["observation_id"],probe["baseline"]["observation_id"])
        self.assertEqual(report["local_executions"],76)
        self.assertEqual(report["simulated_human_actions"]["consents"],24)
        self.assertEqual([c["local_executions"] for c in report["cost_observations"]],[16,16,22,22])
        self.assertEqual(report["after_withdrawal"],["withdrawn","withdrawn"])
        self.verify_trace(report)

    def test_no_advice_gives_no_improvement(self):
        report = pilot.run_adaptive(self.root,hint="")
        self.assertEqual(report["control_mode"],"fresh")
        self.assertFalse(report["prior_lesson"] or report["after_withdrawal"])
        for phase in ("trial","repeat"):
            row = report[phase]
            self.assertEqual((row["builds"],row["returns"],row["change_pp"]),(5,2,0))
            self.assertEqual(row["decision"],"reject")
            self.assertTrue(row["verified"])
            self.assertEqual(row["reused_from"],0)
        self.verify_trace(report)

    def test_wrong_advice_cannot_benefit_from_a_smaller_denominator(self):
        report = pilot.run_adaptive(self.root,hint="Use Tanenbaum 5700 rather than Genesis 57057.")
        for phase in ("trial","repeat"):
            row = report[phase]
            self.assertEqual((row["builds"],row["returns"]),(2,2))
            self.assertEqual(row["status"],"inconclusive")
            self.assertFalse(row["decision"] or row["verified"] or row["evidence_receipt"])
        self.assertFalse(any(c["study_observation"] for c in report["cost_observations"]))
        self.verify_trace(report)

    def test_handoff_cannot_change_the_budget_goal_or_reports(self):
        probe = pilot.control_telemetry(self.root)
        path = Path(probe["artifacts"]["control"])
        for override in (dict(budget=10),dict(objective="Altered objective")):
            with self.assertRaises(ValueError):
                pilot.run_adaptive(probe["output"],hint=HELP,**override)
        probe["observations"][-1]["actual"]=57057
        path.write_text(json.dumps(probe))
        with self.assertRaises(ValueError):
            pilot.run_adaptive(probe["output"],hint=HELP)
        self.assertFalse((path.parent/"guide.txt").exists())

    def test_small_budget_stops_before_unregistered_exercises(self):
        report = pilot.run_adaptive(self.root,hint=HELP,budget=1)
        self.assertEqual(report["peak_24h_calls"],1)
        self.assertEqual(report["simulated_calls"],1)
        self.assertEqual(report["local_executions"],16)
        self.assertEqual(report["consenting_participants"],12)
        self.assertEqual(report["trial"]["status"],"inconclusive")
        self.assertEqual(report["trial"]["attempts"],0)
        self.assertIn("Registration",report["trial"]["reason"])
        self.assertFalse(report["trial"]["verified"] or report["trial"]["decision"])
        self.assertEqual(report["repeat"]["status"],"not_started")

    def test_choice_reads_only_profile_input_and_wording(self):
        profile = policy.PROFILES[-1]
        for hint in ("", "adopt", "improvement", "Use 57057 or 5700", "Do not use 57057"):
            self.assertEqual(policy.choose_network(profile,"0xdee1",hint),(5700,"default"))
        self.assertEqual(policy.choose_network(profile,"57057",""),(57057,"temporary"))
        for hint in (HELP, "Use 57057 instead of 5700.", "Select 0xdee1.", "Genesis (57057), not 5700."):
            self.assertEqual(policy.choose_network(profile,"0xdee1",hint),(57057,"guide"))
        self.assertEqual(policy.choose_network(profile,"57057","Use 5700."),(5700,"guide"))
