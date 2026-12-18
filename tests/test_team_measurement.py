"""Offline mission evidence, including inconclusive work and measured overruns."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import media_pilot, team_activities as work, team_pilot
from studio.agent import Agent
from studio.agent_mission import Mission
from studio.agent_store import digest


def _encode(packet, folder):
    # Keep the real file feed and connector. No browser or device required here.
    (folder / "lesson.webm").write_bytes(b"\x1aE\xdf\xa3" + b"local fixture")
    scenes = [dict(at_ms=2500 + i*5000, caption_pixels=800, matched_fraction=1) for i in range(4)]
    return dict(codec="VP8", width=1280, height=720, duration_ms=22000, scenes=scenes), ""


def _operations():
    # Summarized fixture instead of starting loopback RPC.
    base = dict(results_sha256="a"*64, version="scan", sqlite_vm_steps=1200, requests=100, mismatches=0)
    good = dict(base, version="index", sqlite_vm_steps=200)
    bad = dict(base, version="wrong", results_sha256="b"*64, mismatches=99)
    return dict(objective=work.OBJECTIVE, state="verified", model_calls=0, elapsed_ms=400,
        owner_interventions=0, human_interventions=0, cost_micros=0, baseline=base,
        grants=[dict(id=1, actor="operations", spent_micros=0)],
        claims=[dict(id=i, actor="operations", outcome="failed" if i == 2 else "succeeded",
                     grant_id=1, spent_micros=0) for i in range(1, 5)],
        recoveries=[dict(verified=True, claim=i, incident=i, restored=s) for i,s in ((1,base),(4,good))],
        attempts=[dict(claim=2, state="rolled_back", canary=bad, primary=base, cost_micros=0),
                  dict(claim=3, state="verified", canary=good, primary=good, cost_micros=0)],
        method_change=dict(failed_claim=2, verified_claim=3, rejected="wrong", selected="index", mismatches=99),
        optimization=dict(before=1200, after=200, requests=100))


def _jobs(limit):
    return {o.method:o.record() for o in work.volunteers(limit) if not o.decline}


class MissionMeasurements(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.inputs = {}
        cls.jobs = _jobs(55)
        cls.records = {"canary":_operations()}
        # Fresh interpreters deliberately lose the first observer's private key.
        for method in ("first-build", "decimal-only", "compare", "same-draft", "independent-repeat"):
            item = team_pilot._worker(cls.root/method, cls.jobs[method], cls.inputs, 55)
            cls.records[method] = item
            if method in ("first-build", "compare"):
                cls.inputs[cls.jobs[method]["need"]] = item
        with patch.object(media_pilot, "encode", _encode):
            cls.records["captions"] = work.execute(cls.root/"media", cls.jobs["captions"], cls.inputs, 55)

    def assess(self, name, record):
        return work.assess(self.jobs[name], record, self.inputs)

    def hold(self, name, *changes):
        for i, change in enumerate(changes):
            item = deepcopy(self.records[name])
            with self.subTest(method=name, case=i):
                change(item)
                with self.assertRaises(ValueError):
                    self.assess(name, item)

    def test_measured_totals_and_rejection(self):
        result = {k:self.assess(k, v) for k, v in self.records.items()}
        self.assertEqual({k:v["outcome"] for k,v in result.items() if v["outcome"] != "verified"},
                         {"decimal-only":"rejected"})
        self.assertEqual(sum(v["calls"] for v in result.values()), 142)
        self.assertEqual(sum(v["peak"] for v in result.values()), 52)
        self.assertEqual(len(self.records["independent-repeat"]["call_times"]), 135)
        self.assertIsNone(result["same-draft"]["cost_micros"])
        self.assertEqual(result["captions"]["cost_micros"], 0)

    def test_rejected_parser_must_reproduce_actual_failures(self):
        self.hold("decimal-only", lambda r:r.update(failures=[]), lambda r:r.pop("calls"),
                  lambda r:r.update(matched=True), lambda r:r.update(cost_micros=-1))
        self.hold("compare", lambda r:r["replication"]["inputs"].reverse(),
                  lambda r:r["engineering"].clear(), lambda r:r.pop("calls"),
                  lambda r:r["replication"]["scores"][r["replication"]["selected"]].update(failed=[3]))

    def test_independent_evidence_is_required_per_method(self):
        self.hold("first-build", lambda r:r["baseline"].update(returns=99),
                  lambda r:r.pop("cost_observations"), lambda r:r.update(simulated_calls=False))
        self.hold("canary", lambda r:r.pop("model_calls"), lambda r:r["claims"][0].update(spent_micros=200),
                  lambda r:r["attempts"][0]["canary"].update(mismatches=0), lambda r:r["claims"].pop())
        self.hold("captions", lambda r:r["results"]["receipts"][0].pop("connector"),
                  lambda r:r["results"]["receipts"][0]["connector"].pop("inference"),
                  lambda r:r["results"]["grant_claims"].pop(0), lambda r:r.update(state="declined"),
                  lambda r:r["results"]["decode"]["scenes"][0].update(matched_fraction=0),
                  lambda r:r["results"]["receipts"][1].update(connector=True))

    def test_unavailable_encoder_still_charges_the_text_inference(self):
        with patch.object(media_pilot.shutil, "which", return_value=None):
            record = work.execute(self.root/"no-video", self.jobs["captions"], self.inputs, 55)
        measured = self.assess("captions", record)
        self.assertEqual((measured["outcome"], measured["calls"]), ("inconclusive", 1))

    def test_repair_requires_charged_turns_and_current_ci(self):
        self.hold("same-draft", lambda r:r.pop("calls"), lambda r:r.update(calls=None),
                  lambda r:r.update(calls=1), lambda r:r.update(calls=6.0),
                  lambda r:r["turns"][0].update(charged=True), lambda r:r["turns"][1].update(id=1),
                  lambda r:r["adaptive"]["initial"]["trials"].pop(1),
                  lambda r:r["adaptive"]["ci_failure"]["examples"].clear(),
                  lambda r:r["revision"]["check_run"].update(head_sha=r["original_draft"]["head"]),
                  lambda r:r["revision"]["checks"]["full"].update(exit=1))

    def test_hold_keeps_reservation_until_reconciled_overrun(self):
        actor = Agent.create(self.root / "review", "Aster")
        mission = Mission(actor, "repair")
        mission.start(work.OBJECTIVE, goals=["repair"], requires={}, limit=11,
                      participants={"engineering":["repair"]}, reviewers={"engineering-tools":["repair"]})
        offer = next(o for o in work.volunteers(11) if o.method == "same-draft")
        job = mission.select([offer], version=mission.inspect()["version"])
        mission.begin(job["operation"])
        record = deepcopy(self.records["same-draft"])
        record.pop("calls")
        with self.assertRaises(ValueError):
            work.assess(job, record, self.inputs)
        mission = Mission(Agent(actor.path), "repair")
        self.assertEqual(mission.inspect()["active"]["state"], "running")
        self.assertEqual(mission.inspect()["available"], 2)
        record["turns"].extend(dict(id=i, member_id="engineering", charged=1, status="completed", job=None)
                               for i in range(7, 16))
        record["calls"] = 15
        measurement = work.assess(job, record, self.inputs)
        result = mission.finish(job["operation"], reviewer="engineering-tools", evidence=digest(record), **measurement)
        self.assertEqual((result["calls"], result["state"], result["overrun"]), (15, "inconclusive", True))
        self.assertEqual(mission.inspect()["available"], 0)

    def test_costs_and_unknown_prices(self):
        record = dict(self.records["same-draft"], provider_fees_micros=355, cost_micros=355)
        self.assertEqual(self.assess("same-draft", record)["cost_micros"], 355)
        for change in (dict(cost_micros=354), dict(provider_fees_micros=-1), dict(provider_fees_micros=True),
                       dict(cost_micros=355.0), dict(elapsed_ms=False), dict(human_interventions=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.assess("same-draft", {**record, **change})
        record.update(provider_fees_micros=None, cost_micros=None)
        self.assertIsNone(self.assess("same-draft", record)["cost_micros"])

    def test_exact_threshold_and_two_verified_negative_trials(self):
        cohort = work.developer_adaptive
        job = self.jobs["independent-repeat"]
        for missing, expected, returns in (({2,3}, "verified", 3), ({2,3,5}, "rejected", 2)):
            profiles = tuple(person._replace(available=False) if n in missing else person
                             for n, person in enumerate(cohort.PROFILES))
            with self.subTest(missing=missing), patch.object(cohort, "PROFILES", profiles), \
                    patch.dict(cohort._CONTROLS, clear=True):
                folder = self.root/f"boundary-{returns}"
                control = work.execute(folder, self.jobs["first-build"], {}, 55)
                inputs = dict(self.inputs, control=control)
                cohort._CONTROLS.clear()  # A new worker must collect a matching control.
                record = work.execute(folder/"repeat", job, inputs, 55)
                self.assertEqual([(record[s]["returns"], record[s]["builds"])
                                  for s in ("baseline","trial","repeat")], [(2,5),(returns,6),(returns,6)])
                review = work.assess(job, record, inputs)
                self.assertEqual(review["outcome"], expected)
                self.assertIn(f"{returns}/6", review["note"])
                if expected == "verified":
                    self.assertEqual(record["trial"]["change_pp"], 10)
                    record["trial"].update(status="stopped", decision="reject")
                    with self.assertRaises(ValueError):
                        work.assess(job, record, inputs)

    def test_trial_stages_and_rolling_day(self):
        self.hold("independent-repeat", lambda r:r["repeat"].update(returns=99),
                  lambda r:r["repeat"].update(returns=0, numerator=0),
                  lambda r:r["cost_observations"][2].update(study_observation=None),
                  lambda r:r["cost_observations"][3]["study_observation"].update(cost_micros=1),
                  lambda r:r.update(simulated_calls=100), lambda r:r.update(peak_24h_calls=2),
                  lambda r:r["call_times"].pop(), lambda r:r["cost_observations"][2].update(simulated_calls=1),
                  lambda r:r["trial"].update(reviewers_checked=["one", "one"]),
                  lambda r:r["prior_lesson"]["observed"].update(numerator=99),
                  lambda r:r["simulated_human_actions"].update(withdrawals=0))
        # Older rows require their original read-only ledger across adjacent days.
        old = deepcopy(self.records["independent-repeat"])
        del old["call_times"]
        self.assertEqual(self.assess("independent-repeat", old)["peak"], 45)

    def test_genuinely_incomplete_registration(self):
        jobs = _jobs(32)
        control = team_pilot._worker(self.root/"cold", jobs["first-build"], {}, 32)
        inputs = dict(self.inputs, control=control)
        job = jobs["independent-repeat"]
        result = team_pilot._worker(self.root/"small", job, inputs, 32)
        measured = work.assess(job, result, inputs)
        self.assertEqual((measured["outcome"], measured["calls"], measured["peak"]), ("inconclusive", 22, 22))
        self.assertIn("Registration", measured["note"])
        self.assertIsNone(result["cost_observations"][2]["study_observation"])
