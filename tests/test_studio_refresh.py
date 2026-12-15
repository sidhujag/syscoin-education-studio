import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import documents, personas, source_registry
from studio.__main__ import Studio
from tests.test_persona_coordination import FIRST, SECOND, consult, decision, reply


class StudioRefresh(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.swarm = Studio(Path(folder.name), 2).swarm

    def check(self, desk, response):
        with patch.object(personas, "_offline", return_value=response):
            return personas.check(self.swarm, desk, "demo")

    def test_sender_echo_on_reply_and_unused_recipient_have_no_outbound_effect(self):
        message = self.check(FIRST, consult())["message_id"]
        answer = reply(message, "accept", "research")
        answer["peer"]["to"] = FIRST
        self.assertEqual(self.check(SECOND, answer)["action"], "research")
        silent = decision("idle", peer={"to": SECOND})
        self.assertEqual(self.check(FIRST, silent)["action"], "idle")
        with self.swarm._connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT status FROM persona_messages")], ["accepted"])

    def test_invalid_reply_cannot_change_recipient(self):
        message = self.check(FIRST, consult())["message_id"]
        answer = reply(message, "accept", "research")
        answer["peer"]["to"] = SECOND
        self.assertEqual(self.check(SECOND, answer)["action"], "error")
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT status FROM persona_messages").fetchone()[0], "pending")

    def test_consult_brings_forward_an_active_desk(self):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET mode='demo',next_due=9000000000")
        self.check(FIRST, consult())
        with self.swarm._connection() as db:
            self.assertLess(db.execute("SELECT next_due FROM personas WHERE id=?", (SECOND,)).fetchone()[0], 9000000000)

    def test_docs_refresh_preserves_old_work_and_recovers_after_failure(self):
        question = "Syscoin native proofs and historical sync"
        first = self.swarm.create_run(question, 2, "demo")
        revision = "a" * 40
        raw = "---\ntitle: Native proofs\n---\n\n" + "New information from the technical reference. " * 15
        with patch.object(documents, "head", return_value=revision), patch.object(documents, "_read", return_value=raw):
            self.assertTrue(documents.refresh(self.swarm))
            self.assertFalse(documents.refresh(self.swarm))
        with patch.object(documents, "head", return_value="b" * 40), patch.object(
                documents, "_read", side_effect=[raw, OSError("partial refresh")]):
            self.assertFalse(documents.refresh(self.swarm, force=True))
        with self.swarm._connection() as db:
            original = json.loads(db.execute("SELECT catalog FROM runs WHERE id=?", (first,)).fetchone()[0])
            state = documents.status(db, self.swarm.catalog)
        self.assertNotIn(revision, original["native-proofs"]["source_pin"])
        self.assertEqual(state["revision"], revision)
        self.assertTrue(state["problem"])
        restarted = Studio(self.swarm.db_path.parent, 2)
        for key, item in restarted.swarm.research_sources().items():
            if key in documents.PAGES:
                self.assertIn(revision, item["source_pin"])
                self.assertIn("New information", item["excerpt"])

    def test_saved_snapshot_cannot_shadow_official_docs(self):
        with self.swarm._connection(write=True) as db:
            saved = {**self.swarm.catalog["zksys"], "excerpt": "Archived material"}
            db.execute("INSERT INTO managed_research_sources VALUES ('zksys',?,1)", (json.dumps(saved),))
            with self.assertRaises(ValueError):
                source_registry.save(db, source_id="zksys", **{key: saved[key] for key in
                                     ("title", "url", "status", "summary", "excerpt")})
        self.assertEqual(self.swarm.research_sources()["owner-zksys"]["excerpt"], "Archived material")
        current = self.swarm.research_sources("zkSYS settlement")
        self.assertNotIn("owner-zksys", current)
        self.assertNotIn("Archived material", current["zksys"]["excerpt"])
        self.assertIn("owner-zksys", self.swarm.research_sources("Compare owner-zksys"))
