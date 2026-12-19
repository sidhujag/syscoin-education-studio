"""Aster coordinates separate SQLite-backed people and stops at unverified outcomes."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from scripts import team_pilot as pilot
from studio.agent import Agent
from studio.agent_connector import Unavailable
from studio.agent_store import digest


class MissionJourney(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.home / "pilot"

    def _reserved(self):
        board = pilot.setup(self.root, 96)
        job = board.select(list(pilot.work.volunteers(96)), version=board.inspect()["version"])
        return board, job, Agent(pilot._profile(self.root, job["member"]))

    def test_durable_acceptance_cannot_override_a_pause(self):
        board, job, agent = self._reserved()
        pilot._assignment(self.root, job)
        agent.pause()
        with patch.object(pilot, "_worker", side_effect=AssertionError("started while paused")):
            with self.assertRaises(Unavailable):
                pilot.run(self.root, resume=True)
        self.assertEqual(board.inspect()["active"], job)
        agent.resume()
        result = pilot.run(self.root, resume=True, steps=1)
        self.assertEqual(result["jobs"][0]["operation"], job["operation"])
        self.assertEqual(result["jobs"][0]["state"], "verified")

    def test_preflight_sees_pause_during_input_review(self):
        board, job, peer = self._reserved()
        with patch.object(pilot, "_inputs", side_effect=lambda *args: peer.pause()), \
             patch.object(pilot, "_worker", side_effect=AssertionError("dispatched")):
            with self.assertRaises(Unavailable):
                pilot.run(self.root, resume=True)
        self.assertEqual(board.inspect()["active"], job)

    def test_local_acceptance_without_receipt_does_not_start_worker(self):
        board, job, _ = self._reserved()
        send = pilot.agent_relay.send
        def hold(studio, grant, entry):
            if entry["kind"] == "accept":
                raise OSError("unconfirmed")
            return send(studio, grant, entry)
        with patch.object(pilot.agent_relay, "send", side_effect=hold), \
             patch.object(pilot, "_worker", side_effect=AssertionError("dispatch")):
            with self.assertRaises(Unavailable):
                pilot.run(self.root, resume=True)
        self.assertEqual(board.inspect()["active"], job)
        self.assertFalse(board.coordinator.inbox())
        result = pilot.run(self.root, resume=True, steps=1)
        self.assertEqual(result["jobs"][0]["operation"], job["operation"])
        self.assertEqual(len(board.coordinator.inbox()), 4)

    def test_initial_board_only_reads_receipts_from_its_confirmed_roster(self):
        with patch.object(pilot.agent_relay, "send", side_effect=AssertionError("setup sent work")):
            board = pilot.setup(self.root, 96)
        self.assertFalse(board.coordinator.inspect()["connected"])
        sender = pilot._person(self.root, "community")
        first = sender.message(pilot.LEAD, "First observation.")
        sender.sync()
        pilot._person(self.root, pilot.LEAD)
        self.assertEqual([x["operation"] for x in board.coordinator.inbox()], [first])

        pilot._service(self.root, "community").bump(sender)
        sender = pilot._person(self.root, "community")
        second = sender.message(pilot.LEAD, "Updated observation.")
        sender.sync()
        current = pilot._person(self.root, pilot.LEAD)
        self.assertIn(second, [x["operation"] for x in current.inbox()])
        self.assertEqual(board.coordinator.inbox(), [])
        with self.assertRaises(Unavailable):
            board.coordinator.message("community", "Which input?")

    def test_unresolved_final_answer_cannot_become_a_fresh_start(self):
        board, job, _ = self._reserved()
        ticket = pilot._assignment(self.root, job)
        agent = pilot._person(self.root, job["member"])
        agent.reply(ticket, "No confirmation. Reconcile the first attempt.")
        agent.sync()
        with patch.object(pilot, "_worker", side_effect=AssertionError("repeat dispatch")):
            with self.assertRaises(Unavailable):
                pilot.run(self.root, resume=True)
        self.assertEqual(board.inspect()["active"], job)

    def test_paused_reviewer_resumes_original_result(self):
        board, job, _ = self._reserved()
        reviewer = Agent(pilot._profile(self.root, pilot.work.REVIEW[job["need"]]))
        reviewer.pause()
        with patch.object(pilot.work, "assess", side_effect=AssertionError("checked while paused")):
            with self.assertRaises(Unavailable):
                pilot.run(self.root, resume=True)
        self.assertEqual(board.inspect()["active"]["state"], "running")
        reviewer.resume()
        with patch.object(pilot, "_worker", side_effect=AssertionError("second dispatch")):
            self.assertEqual(pilot.run(self.root, resume=True, steps=1)["jobs"][0]["state"], "verified")

    def test_concurrent_snapshot_cannot_replace_later_progress(self):
        board = pilot.setup(self.root, 96)
        original = pilot._write
        writes = []

        def finish_between_save_and_replace(path, record):
            original(path, record)
            if path.name == "report.json" and not writes:
                writes.append(path)
                pilot.run(self.root, resume=True, steps=1)

        with patch.object(pilot, "_write", side_effect=finish_between_save_and_replace):
            latest = pilot.report(self.root, board)
        self.assertEqual(len(latest["jobs"]), 1)
        self.assertEqual(latest, pilot._read(self.root / "report.json"))

    def test_inconclusive_report_charges_the_true_overrun(self):
        board, job, _ = self._reserved()
        op = job["operation"]
        self.assertTrue(board.begin(op))
        folder = self.root / "jobs" / op
        folder.mkdir()
        raw = dict(operation=op, record=dict(provider_fees_micros=355))
        pilot._write(folder / "result.json", raw)
        board.finish(op, reviewer=pilot.work.REVIEW[job["need"]], outcome="verified",
                     evidence=digest(raw), note="The check passed.", calls=105, peak=101,
                     elapsed_ms=10, cost_micros=355)
        report = pilot.report(self.root, board)
        self.assertEqual(report["state"], "incomplete")
        self.assertEqual(report["peak_bound"], 101)
        self.assertEqual(report["provider_fees_micros"], 355)
        self.assertIn("exceeded", report["waiting"])

    def test_rejected_measurement_must_still_match_its_receipt(self):
        job = pilot.run(self.root, steps=2)["jobs"][-1]
        self.assertEqual(job["state"], "rejected")
        path = self.root / "jobs" / job["operation"] / "result.json"
        raw = pilot._read(path)
        raw["record"]["calls"] = 31
        pilot._write(path, raw)
        with self.assertRaisesRegex(ValueError, "evidence file changed"):
            pilot.report(self.root, pilot.reopen(self.root))

    def test_restart_after_rejection_finds_a_different_collaborator(self):
        first = pilot.run(self.root, steps=2)
        self.assertEqual([i["state"] for i in first["jobs"]], ["verified", "rejected"])
        self.assertIn("3 of 6", first["jobs"][1]["note"])
        second = pilot.run(self.root, steps=1, resume=True)
        self.assertEqual(second["jobs"][:2], first["jobs"])
        change = second["jobs"][-1]
        self.assertEqual(change["need"], "diagnosis")
        self.assertNotEqual(change["member"], first["jobs"][-1]["member"])
        self.assertEqual(change["state"], "verified")
        self.assertEqual(change["inputs"], {"control": first["jobs"][0]["operation"]})
        self.assertEqual(second["total_calls"], 0)
        self.assertEqual(second["missing"], ["guide", "operations", "repair", "trial"])
        self.assertEqual(pilot._input(self.root, change)["replication"]["trials"], 16)

    def test_recover_result_on_disk_without_repeating_work_or_messages(self):
        with patch.object(pilot.Mission, "finish", side_effect=OSError("lost receipt")):
            with self.assertRaises(OSError):
                pilot.run(self.root, steps=1)
        board = pilot.reopen(self.root)
        self.assertEqual(board.inspect()["active"]["state"], "running")
        previous = board.coordinator.inbox()
        self.assertEqual(len(previous), 4)
        with patch.object(pilot, "_worker", side_effect=AssertionError("second execution")):
            after = pilot.run(self.root, steps=1, resume=True)
        self.assertEqual([job["state"] for job in after["jobs"]], ["verified"])
        self.assertEqual(previous, board.coordinator.inbox())

    def test_unconfirmed_attempt_keeps_its_reservation(self):
        with patch.object(pilot, "_worker", side_effect=OSError("crashed worker")):
            with self.assertRaises(OSError):
                pilot.run(self.root)
        with patch.object(pilot, "_worker", side_effect=AssertionError("repeat dispatch")):
            held = pilot.run(self.root, resume=True)
        self.assertEqual(held["active"]["state"], "running")
        self.assertIn("Reconcile", held["waiting"])
        self.assertFalse(held["jobs"])
        with self.assertRaises(ValueError):
            pilot.run(self.root, resume=True, budget=200)

    def test_revocation_on_assignment_prevents_dispatch(self):
        pilot.setup(self.root, 96)
        actor = "community"
        agent = Agent(pilot._profile(self.root, actor))
        pilot._service(self.root, actor).revoke(agent)
        with patch.object(pilot, "_worker", side_effect=AssertionError("dispatch")):
            with self.assertRaises((ValueError, Unavailable)):
                pilot.run(self.root, resume=True)
        self.assertEqual(pilot.reopen(self.root).inspect()["active"]["state"], "reserved")

    def test_changed_input_does_not_trigger_an_assignment(self):
        job, = pilot.run(self.root, steps=1)["jobs"]
        path = self.root / "jobs" / job["operation"] / "result.json"
        original = pilot._read(path)
        original["record"]["observations"].pop()
        pilot._write(path, original)
        with patch.object(pilot, "_worker", side_effect=AssertionError("dispatch")):
            with self.assertRaisesRegex(ValueError, "evidence file changed"):
                pilot.run(self.root, resume=True)

    def test_reuse_needs_fresh_directory_or_explicit_resume(self):
        pilot.setup(self.root, 96)
        with self.assertRaises(ValueError):
            pilot.run(self.root)
        with self.assertRaises(ValueError):
            pilot.run(self.home / "bad", budget=10)

    @skipUnless(os.getenv("CHROME_PATH"), "Set CHROME_PATH for the real local media and RPC pilot")
    def test_one_objective_restarts_and_closes_with_no_active_advice_after_withdrawal(self):
        initial = pilot.run(self.root, budget=96, steps=3)
        result = pilot.run(self.root, resume=True)
        self.assertEqual(result["state"], "verified",
                         msg={"missing": result["missing"], "waiting": result["waiting"],
                              "steps": [(job["method"], job["state"]) for job in result["jobs"]]})
        self.assertEqual(result["jobs"][:3], initial["jobs"])
        self.assertEqual(result["interventions"], 0)
        self.assertEqual(result["commitments"][0]["disposition"], "declined")
        self.assertEqual(result["budget"], 96)
        self.assertLessEqual(result["peak_bound"], result["budget"])
        self.assertGreater(result["total_calls"], result["budget"])
        self.assertIsNone(result["total_cost_micros"])
        self.assertEqual(result["after_withdrawal"], ["withdrawn", "withdrawn"])
        self.assertFalse(result["active_advice"])
        self.assertEqual(result["decision"], "gather evidence")
        self.assertEqual([(r["builds"], r["returns"]) for r in result["cohorts"]], [(5,2), (6,5), (6,5)])
        for job in result["jobs"]:
            self.assertNotEqual(job["member"], job["reviewer"])
            self.assertEqual(digest(pilot._read(self.root / "jobs" / job["operation"] / "result.json")),
                             job["evidence"])
        with patch.object(pilot, "_worker", side_effect=AssertionError("repeat dispatch")):
            self.assertEqual(pilot.run(self.root, resume=True), result)
        self.assertEqual(json.loads((self.root / "report.json").read_text()), result)
