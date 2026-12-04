from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from studio import attention, manager_admin, personas, triage
from studio.__main__ import Studio


DESK = "core-watch"


class ManagerAdminTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.swarm = Studio(Path(directory.name), 1).swarm
        self.path = self.swarm.db_path

    def execute(self, action, arguments, ident="request-1"):
        return manager_admin.execute(self.swarm, action, arguments, ident)

    def profile(self, ident=DESK):
        with self.swarm._connection() as db:
            return personas._profile(db, ident)

    def inbox_row(self, ident):
        with triage._connection(self.path) as db:
            return dict(db.execute("SELECT * FROM owner_attention WHERE id=?", (ident,)).fetchone())

    def test_partial_settings_status_and_replay_preserve_later_schedule(self):
        start = self.profile()
        paused = self.execute("configure_desk", {"desk_id": DESK, "enabled": False})
        self.assertFalse(paused["enabled"])
        self.assertEqual(start["hours"], paused["hours"])
        self.assertEqual(start["next_due"], paused["next_due"])
        resumed = self.execute("configure_desk", {"desk_id": DESK, "enabled": True, "next_check_in_hours": 2,
                                                   "voice": "Explain the source, then identify its limits.",
                                                   "beat": "Follow educational comparisons in the Syscoin ecosystem."}, "request-2")
        self.assertTrue(resumed["enabled"])
        self.assertGreaterEqual(resumed["next_due"], int(time.time()) + 7200 - 1)
        self.assertEqual(paused, self.execute("configure_desk", {"desk_id": DESK, "enabled": False}))
        self.assertTrue(self.profile()["enabled"])
        self.assertEqual(resumed["next_due"], self.profile()["next_due"])

    def test_concurrent_notebook_write_and_independent_interest(self):
        ready = Barrier(4)
        def worker(_):
            ready.wait(timeout=5)
            return self.execute("add_desk_note", {"desk_id": DESK, "mode": "demo", "body": "Trace the public mining claim."})
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(worker, range(4)))
        self.assertTrue(all(item == receipts[0] for item in receipts))
        self.assertEqual(1, len(self.profile()["notes"]))
        self.execute("set_desk_interest", {"desk_id": DESK, "mode": "demo", "interest": "Trace proof of work"}, "interest-demo")
        self.execute("set_desk_interest", {"desk_id": DESK, "mode": "openai", "interest": "Verify hash commitments"}, "interest-live")
        self.assertEqual({"demo": "Trace proof of work", "openai": "Verify hash commitments"}, self.profile()["interests"])
        self.assertNotIn("Trace the public mining claim", str(manager_admin.history(self.path)))

    def test_source_creation_and_specialist_provenance_are_available_in_same_conversation(self):
        source = {"source_id": "owner-verified-work", "title": "Public mining reference",
                  "url": "https://syscoin.org/learn/mining", "status": "educational reference",
                  "summary": "A public primary reference for the illustrative mining procedure.",
                  "excerpt": "Nodes compare a mined header against the applicable system-specific threshold."}
        self.assertEqual(source["source_id"], self.execute("save_research_source", source)["source_id"])
        command = {"name": "Evidence Review", "voice": "Work through provenance in plain language.",
                   "beat": "Audit source wording and track release caveats across teaching drafts.", "hours": 3,
                   "syscoin_value": "Help Syscoin readers identify the evidence for each claim.",
                   "source_ids": [source["source_id"]], "mode": "demo"}
        created = self.execute("form_desk", command, "create")
        manager_admin.init(self.path)
        self.assertEqual(created, self.execute("form_desk", command, "create"))
        profile = self.profile(created["desk_id"])
        self.assertEqual("Evidence Review · AI desk", profile["name"])
        self.assertEqual("owner_manager", profile["formation"]["origin"])
        self.assertEqual(source["source_id"], profile["formation"]["sources"][0]["id"])
        parent_decision = self.profile()["decisions"][0]
        self.assertEqual((created["decision_id"], "owner_manager"), (parent_decision["id"], parent_decision["formation_origin"]))
        with self.assertRaisesRegex(ValueError, "stays in Local demo"):
            self.execute("configure_desk", {"desk_id": profile["id"], "mode": "openai"}, "illegal-live")

    def test_running_check_preserves_new_owner_schedule_and_interest(self):
        self.execute("configure_desk", {"desk_id": DESK, "mode": "demo"}, "initial")

        def during_check(profile, catalog):
            self.due = self.execute("configure_desk", {"desk_id": DESK, "next_check_in_hours": 2}, "reschedule")["next_due"]
            self.execute("set_desk_interest", {"desk_id": DESK, "interest": "Review the assigned assumption"}, "owner-interest")
            return {"action": "idle", "subject": "A quiet check-in", "reason": "The current evidence is settled.",
                    "note": "", "source_ids": [], "next_interest": "Follow a prior assumption"}

        with patch.object(personas, "_offline", side_effect=during_check):
            self.assertEqual("idle", personas.check(self.swarm, DESK, "demo")["action"])
        self.assertEqual(self.due, self.profile()["next_due"])
        self.assertEqual("Review the assigned assumption", self.profile()["interest"])

    def test_learning_feedback_and_schedule_apply_only_to_the_requested_settings(self):
        result = self.execute("add_learning_note", {"body": "Which source shows this contribution?", "topic": "Mining"})
        self.assertIsInstance(result["note_id"], int)
        self.assertEqual(result, self.execute("add_learning_note", {"body": "Which source shows this contribution?", "topic": "Mining"}))
        changed = self.execute("configure_learning", {"enabled": True, "hours": 12, "mode": "demo"}, "schedule-1")
        self.assertEqual((True, 12, "demo"), tuple(changed[k] for k in ("enabled", "hours", "mode")))
        paused = self.execute("configure_learning", {"enabled": False}, "schedule-2")
        self.assertEqual((False, 12, "demo"), tuple(paused[k] for k in ("enabled", "hours", "mode")))

    def test_new_inbox_item_stays_open_unread_and_replay_cannot_acknowledge_or_reopen(self):
        arguments = {"title": "Owner decision needed", "body": "Please confirm how the episode should describe this claim."}
        result = self.execute("add_owner_item", arguments)
        ident = result["item_id"]
        self.assertEqual(("open", 1), tuple(self.inbox_row(ident)[k] for k in ("status", "unread")))
        with patch.object(self.swarm, "persona_decision", side_effect=AssertionError("Owner item should skip classification")):
            attention.process_one(self.swarm)
        self.assertEqual(("open", 1), tuple(self.inbox_row(ident)[k] for k in ("status", "unread")))
        with patch.object(attention, "mirror_triage", side_effect=AssertionError("Status must be a pure read")):
            seen = self.execute("owner_status", {}, "status-1")
        self.assertEqual({"open": 1, "unread": 1}, seen["overview"]["inbox"])
        self.assertNotIn(arguments["body"], str(seen))
        attention.act(self.path, ident, "acknowledge")
        self.assertEqual(result, self.execute("add_owner_item", arguments))
        self.assertEqual(("acknowledged", 0), tuple(self.inbox_row(ident)[k] for k in ("status", "unread")))

    def test_inbox_replay_recovers_after_commit_without_duplicate_intake(self):
        command = {"title": "Check this wording", "body": "The owner should choose the phrasing for the next draft."}
        with patch.object(manager_admin, "_receipt", side_effect=RuntimeError("interrupted before receipt")):
            with self.assertRaises(RuntimeError):
                self.execute("add_owner_item", command)
        self.assertEqual("pending", manager_admin.history(self.path)[0]["status"])
        recovered = self.execute("add_owner_item", command)
        with triage._connection(self.path) as db:
            self.assertEqual(1, db.execute("SELECT COUNT(*) FROM owner_attention").fetchone()[0])
        self.assertEqual("open", self.inbox_row(recovered["item_id"])["status"])
        with self.assertRaisesRegex(ValueError, "different command"):
            self.execute("add_owner_item", {**command, "title": "Do something else"})

    def test_manifest_and_validation_do_not_offer_inbox_changes_or_secret_inputs(self):
        actions = {entry["action"]: entry for entry in manager_admin.capabilities()}
        self.assertFalse(actions["owner_status"]["mutates"])
        self.assertTrue(actions["add_owner_item"]["mutates"])
        self.assertFalse(any("resolve" in action or "delete" in action or "acknowledge" in action for action in actions))
        with self.assertRaisesRegex(ValueError, "Unknown administrative action"):
            self.execute("resolve_owner_item", {"item_id": 1})
        fake_key = "ghp_" + "SyntheticExampleOnlyAaBbCcDdEe9876543210"
        with self.assertRaisesRegex(ValueError, "Invalid or sensitive value for body") as error:
            self.execute("add_owner_item", {"title": "Unsafe text", "body": fake_key})
        self.assertNotIn(fake_key, str(error.exception))
        self.assertEqual([], manager_admin.history(self.path))


if __name__ == "__main__":
    unittest.main()
