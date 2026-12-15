"""Desk settings and notebook receipts survive independent owner actions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import personas
from studio.capabilities import connect

DESK = "core-watch"
NOTE = "Trace the example back to its original block."
REQUEST = "notebook-request-01"


class PersonaSettingsTests(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.path = Path(data.name) / "fixture.sqlite"
        # An installation from before scoped notebook modes and retry IDs.
        with closing(connect(self.path)) as db, db:
            db.execute("CREATE TABLE persona_notes(id INTEGER PRIMARY KEY,persona_id TEXT,body TEXT,created_at INTEGER)")
            db.execute("INSERT INTO persona_notes VALUES(1,?,'Previous observation',100)", (DESK,))
        personas.init(self.path)

    def profile(self):
        with closing(connect(self.path)) as db:
            return personas._profile(db, DESK)

    def settings(self):
        profile = self.profile()
        return {k:profile[k] for k in ("enabled","mode","hours","voice","beat")}

    def test_voice_save_keeps_an_unseen_manager_pause_and_updated_schedule(self):
        old = self.settings()
        manager = {**old, "enabled":False, "mode":"demo", "beat":"New assignment", "hours":9}
        with closing(connect(self.path)) as db, db:
            personas._configure_desk(db, DESK, manager, 12345)
        personas.configure(self.path, DESK, {**old, "voice":"Explain one example.", "expected":{"voice":old["voice"]}})
        self.assertEqual(self.settings(), {**manager, "voice":"Explain one example."})
        self.assertEqual(self.profile()["next_due"], 12345)
        self.assertEqual(self.profile()["lifecycle"]["state"], "owner_paused")

    def test_deliberate_resume_schedules_once_even_when_replaying_a_save(self):
        personas.configure(self.path, DESK, {"enabled":False, "expected":{"enabled":True}})
        change = {"enabled":True, "expected":{"enabled":False}}
        with patch.object(personas.time, "time", return_value=200):
            personas.configure(self.path, DESK, change)
        personas.configure(self.path, DESK, change)
        self.assertEqual(self.profile()["lifecycle"]["state"], "active")
        self.assertEqual(self.profile()["next_due"], 200 + self.settings()["hours"] * 3600)

    def test_same_field_conflict_is_atomic_and_unknown_fields_are_rejected(self):
        old = self.settings()
        personas.configure(self.path, DESK, {**old, "voice":"Another editor's version"})
        with self.assertRaisesRegex(ValueError, "changed elsewhere"):
            personas.configure(self.path, DESK, {
                "enabled":False,"voice":"My version","expected":{"voice":old["voice"],"enabled":True},
            })
        self.assertEqual(self.settings(), {**old, "voice":"Another editor's version"})
        for invalid in (None, {}, {"unknown":"skip"}, {"mode":"demo"}, {"enabled":1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                personas.configure(self.path, DESK, {"enabled":False, "expected":invalid})

    def test_concurrent_retries_keep_one_observation_and_one_memory(self):
        def retry(_):
            personas.add_note(self.path, DESK, NOTE, "openai", request_id=REQUEST)
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(retry, range(2)))
        personas.init(self.path)
        retry(None)
        entries = self.profile()["notes"]
        self.assertEqual([(n["body"], n["mode"]) for n in entries], [(NOTE, "openai"), ("Previous observation", "demo")])
        self.assertNotIn("request_id", entries[0])
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM desk_memories WHERE origin=?",
                                        (f"note:{entries[0]['id']}",)).fetchone()[0], 1)

    def test_retry_ids_are_bound_to_desk_mode_and_body_but_can_be_replaced(self):
        personas.add_note(self.path, DESK, NOTE, "openai", request_id=REQUEST)
        for ident, mode, body in ((DESK,"demo",NOTE), ("tanenbaum-lab","openai",NOTE), (DESK,"openai","Different")):
            with self.subTest(ident=ident, mode=mode, body=body), self.assertRaisesRegex(ValueError,"different notebook"):
                personas.add_note(self.path, ident, body, mode, request_id=REQUEST)
        with self.assertRaisesRegex(ValueError, "Invalid notebook"):
            personas.add_note(self.path, DESK, NOTE, "openai", request_id=" ")
        personas.add_note(self.path, DESK, NOTE, "openai", request_id="notebook-request-02")
        self.assertEqual(sum(n["body"] == NOTE for n in self.profile()["notes"]), 2)
