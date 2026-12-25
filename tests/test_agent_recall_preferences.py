"""Ordinary local display preferences must leave both recall paths usable."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_recall, agent_store
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks


class Local(TestCase):
    postgres = False

    def setUp(self):
        PersonChecks.setUp(self)
        self.agent = Agent.create(PersonChecks.location(self, "personal"), "Reader")
        for i in range(8):
            self.agent.remember(f"Ceramic tile {i}.")
        if not self.postgres:
            for target in ("socket.socket.connect", "socket.getaddrinfo"):
                self.enterContext(patch(target, side_effect=AssertionError("Offline only")))

    def raw(self, agent):
        with agent.store() as db:
            return db.execute("SELECT preferences FROM person").fetchone()[0]

    def assert_recalls(self, agent, count):
        self.assertEqual(len(agent.recall("ceramic")), count)
        with agent.store() as db:
            page = agent_recall.page(db, "ceramic")
            self.assertEqual(len(page["items"]), count)
            self.assertTrue(page["cursor"])
            self.assertLessEqual(len(agent_recall.page(db, "ceramic", cursor=page["cursor"])["items"]), count)
            with self.assertRaises(ValueError):
                agent_recall.page(db, "ceramic", limit=float(count))

    def test_exact_numeric_preferences_canonicalize_and_stay_usable(self):
        a = self.agent
        for choice in (3.0, 6.0, 3, 6):
            with self.subTest(choice=choice, type=type(choice)):
                updated = a.preferences(recall=choice, voice="calm")
                self.assert_recalls(a, int(choice))
                self.assertIs(type(updated["recall"]), int)
                self.assertIs(type(json.loads(self.raw(a))["recall"]), int)
                self.assertEqual(updated["voice"], "calm")
        old = self.raw(a)
        for invalid in (True, False, 2, 3.1, 6.5, "3", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                a.preferences(recall=invalid)
        self.assertEqual(self.raw(a), old)

    def test_old_float_snapshot_and_archive_are_readable_without_hidden_write(self):
        a = self.agent
        for old in (3.0, 6.0):
            with self.subTest(old=old):
                # Exactly the JSON written by the prior public preference setter.
                raw = agent_store.encode(dict(recall=old, voice="calm"))
                with a.store(write=True) as db:
                    db.execute("UPDATE person SET preferences=?", (raw,))
                reopened = Agent(a.path)
                with patch.object(reopened, "store", wraps=reopened.store) as opened:
                    self.assert_recalls(reopened, int(old))
                    self.assertIs(type(reopened.preferences()["recall"]), int)
                    self.assertIs(type(reopened.inspect(person_only=True)["person"]["preferences"]["recall"]), int)
                    self.assertFalse(any(c.kwargs.get("write") for c in opened.call_args_list))
                self.assertEqual(self.raw(reopened), raw)
                archive = self.root / f"legacy-{int(old)}.json"
                reopened.export(archive)
                restored = Agent.restore(PersonChecks.location(self, f"restored-{int(old)}"), archive)
                self.assertEqual(self.raw(restored), raw)
                self.assert_recalls(restored, int(old))
                self.assertEqual(restored.preferences(), dict(recall=int(old), voice="calm"))
                self.assertEqual(restored.preferences(voice="ash"), dict(recall=int(old), voice="ash"))
                self.assertIs(type(json.loads(self.raw(restored))["recall"]), int)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class Postgres(Local):
    postgres = True
