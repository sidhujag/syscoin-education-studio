"""The displayed excerpt and exact receipt both refer to the original note."""
import os
from unicodedata import normalize
from unittest import TestCase, skipUnless

from studio import agent_recall as recall, agent_store
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks


class UnicodeWindows:
    setUp = PersonChecks.setUp
    location = PersonChecks.location

    def restored(self, agent, selector):
        with agent.store() as db:
            page, pin = recall.capture_page(db, agent, selector)
        self.assertLessEqual(len(agent_store.encode(page).encode()), recall._BUDGET)
        cold = Agent(agent.path)
        with cold.store() as db:
            self.assertEqual(recall.restore_page(db, cold, selector, pin), page)
        return page, pin

    def test_normalized_terms_keep_the_source_spelling(self):
        agent = Agent.create(self.location("notes"), "Reader")
        decomposed = normalize("NFD", "résumé")
        notes = {}
        for word in (decomposed, "résumé"):
            for text in ("The project " + word + " " + "material " * 250 + "terminal",
                         "material " * 400 + word):
                notes[agent.remember(text)] = text, word
        notes[agent.remember(decomposed)] = decomposed, decomposed
        ascii_note = "resume " + "material " * 250
        notes[agent.remember(ascii_note)] = ascii_note, "resume"
        for query in ("résumé", "resume", decomposed, "resume archive"):
            with self.subTest(query=query):
                self.assertEqual({r["id"] for r in agent.recall(query)}, set(notes))
                page, _ = self.restored(agent, dict(query=query, open=[], cursor=""))
                self.assertEqual({r["id"] for r in page["items"]}, set(notes))
                for row in page["items"]:
                    text, word = notes[row["id"]]
                    self.assertIn(word, row["text"])
                    self.assertIn(row["text"], text)
                    self.assertLessEqual(len(row["text"].encode()), recall._FIELD)
        self.assertEqual(agent.history("resumes")["personal"]["items"], [])

    def test_offset_expansion_and_unchanged_source_required_through_continuation(self):
        agent = Agent.create(self.location("long"), "Reader")
        word = "क़लम"
        text = "각 ﬃ Straße " * 700 + word
        key = agent.remember(text)
        query = dict(query="कलम", open=[], cursor="")
        page, pin = self.restored(agent, query)
        hit, = page["items"]
        self.assertTrue(hit["excerpt"])
        self.assertTrue(hit["text"].endswith(word))
        self.assertTrue(text.endswith(hit["text"]))
        selector = dict(query="", open=[key], cursor="")
        first, _ = self.restored(agent, selector)
        second = dict(selector, cursor=first["cursor"])
        last, _ = self.restored(agent, second)
        self.assertFalse(last["truncated"])
        self.assertEqual(first["items"][0]["text"] + last["items"][0]["text"], text)
        # Changing the invisible prefix also invalidates the excerpt and cursor.
        with agent.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?", ("new " + text, key))
        with agent.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db, agent, query, pin)
            with self.assertRaises(ValueError):
                recall.model_page(db, agent, second)

    def test_existing_multiword_window_keeps_its_prior_projection(self):
        agent = Agent.create(self.location("mixed"), "Reader")
        text = normalize("NFD", "résumé") + " " + "material " * 250 + "terminal"
        agent.remember(text)
        # Version 6 already selected the readable final word for this query.
        page, _ = self.restored(agent, dict(query="resume terminal", open=[], cursor=""))
        self.assertTrue(page["items"][0]["text"].endswith("terminal"))


class LocalWindows(UnicodeWindows, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Disposable PostgreSQL")
class PostgresWindows(UnicodeWindows, TestCase):
    postgres = True
