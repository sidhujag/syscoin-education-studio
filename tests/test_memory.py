from contextlib import closing
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import editorial, memory, triage


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "studio.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
              CREATE TABLE personas (id TEXT PRIMARY KEY, beat TEXT NOT NULL);
              INSERT INTO personas VALUES ('core','Syscoin protocol and mining'),('lab','wallets and bridges');
              CREATE TABLE persona_notes (
                id INTEGER PRIMARY KEY,persona_id TEXT,body TEXT,created_at INTEGER,mode TEXT);
              CREATE TABLE persona_decisions (
                id INTEGER PRIMARY KEY,persona_id TEXT,mode TEXT,action TEXT,subject TEXT,
                note TEXT,reason TEXT,evidence TEXT,run_id TEXT,created_at INTEGER);
              CREATE TABLE runs (
                id TEXT PRIMARY KEY,topic TEXT,mode TEXT,status TEXT,result TEXT,
                persona TEXT,updated_at INTEGER,editorial_parent TEXT);
            """)

    def note(self, persona, mode, body):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO persona_notes(persona_id,mode,body,created_at) VALUES(?,?,?,1000)",
                (persona, mode, body),
            )

    def decide(self, topic, url, *, persona="core", mode="openai", run_id=None):
        sources = [{"id": "official", "title": "Protocol evidence", "status": "released", "url": url}]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT INTO persona_decisions
                   (persona_id,mode,action,subject,note,reason,evidence,run_id,created_at)
                   VALUES(?,?,'field_note',?,?,?, ?,?,1000)""",
                (persona, mode, topic, "A grounded factual observation.", "A specific source is in scope.",
                 json.dumps(sources), run_id),
            )

    def only(self, kind, *, mode="openai", persona="core"):
        return [
            row for row in memory.archive(self.path, persona, mode)
            if row["kind"] == kind
        ]

    def test_draft_memory_requires_an_approved_editorial_decision(self):
        run_id = "1" * 32
        packet = json.dumps({"title":"Syscoin AuxPoW draft", "next_question":"Which check happens next?"})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO runs VALUES(?,?,?,'done',?,?,1000,NULL)",
                       (run_id, "Syscoin merge mining", "openai", packet, json.dumps({"id":"core"})))
        # Upgraded studios may have imported a draft before tracking board outcomes.
        self.assertEqual(1, memory.sync(self.path, "core", "openai"))
        editorial.init(self.path)
        self.assertEqual([], memory.archive(self.path, "core", "openai"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery',?,1000,1000,'complete','discard')""",
                       (run_id, editorial.version_of(json.loads(packet)), packet))
        self.assertEqual([], memory.recall(self.path, "core", "openai", "Syscoin merge mining"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE editorial_rounds SET decision='release' WHERE run_id=?", (run_id,))
        self.assertEqual(1, len(memory.archive(self.path, "core", "openai")))

    def test_persona_mode_and_scope_isolation_including_legacy_notes(self):
        self.note("core", "demo", "demo-only book entry")
        self.note("core", "openai", "live-only book entry")
        self.note("core", None, "mode-less book entry")
        self.note("lab", "openai", "another desk's book entry")

        self.assertEqual(memory.sync(self.path, "core", "openai"), 1)
        self.assertEqual(memory.sync(self.path, "core", "openai"), 0)
        self.assertEqual(memory.sync(self.path, "core", "demo"), 2)
        self.assertEqual(memory.sync(self.path, "lab", "openai"), 1)
        self.assertEqual(
            [row["body"] for row in memory.recall(self.path, "core", "openai", "book entry")],
            ["live-only book entry"],
        )
        self.assertEqual(memory.archive(self.path, "core", "openai", scope="project"), [])
        self.assertEqual(
            {row["body"] for row in memory.archive(self.path, "core", "demo")},
            {"demo-only book entry", "mode-less book entry"},
        )

    def test_only_independent_topics_promote_and_reflections_remain_hypotheses(self):
        first = "What confirms the AuxPoW coinbase commitment?"
        second = "How do we check zkSYS proof settlement?"
        self.decide(first, "https://example.test/auxpow#first")
        self.decide(first, "https://EXAMPLE.test/auxpow?view=again")
        memory.sync(self.path, "core", "openai")
        self.assertEqual(self.only("core"), [])
        self.decide(first, "https://example.test/verify")
        self.decide(second, "https://example.test/proof")
        self.decide(second, "https://example.test/settlement")
        memory.sync(self.path, "core", "openai")
        cores = self.only("core")
        self.assertEqual(len(cores), 2)
        self.assertTrue(all(len(row["parent_ids"]) >= 2 for row in cores))
        self.assertTrue(all(row["importance_label"] == "high" for row in cores))
        self.assertTrue(all(len(row["provenance"]["sources"]) >= 2 for row in cores))
        self.assertEqual(memory.sync(self.path, "core", "openai"), 0)

        parents = [row["id"] for row in cores]
        body = "Both topics could benefit from a parallel sidebar tracing verification boundaries."
        observation = memory.reflect(self.path, "core", "openai", body, parents, topic="Verification boundaries")
        self.assertEqual(observation["kind"], "reflection")
        self.assertEqual(observation["parent_ids"], sorted(parents))
        self.assertTrue(observation["body"].startswith("Working hypothesis."))
        self.assertEqual(
            memory.reflect(self.path, "core", "openai", body, parents)["id"],
            observation["id"],
        )
        with self.assertRaises(ValueError):
            memory.reflect(self.path, "core", "demo", body, parents)
        with self.assertRaises(ValueError):
            memory.reflect(self.path, "lab", "openai", body, parents)
        with self.assertRaises(ValueError):
            memory.reflect(self.path, "core", "openai", body, parents, scope="project")
        with self.assertRaises(ValueError):
            memory.reflect(self.path, "core", "openai", body, [parents[0], parents[0]])

    def test_same_run_provenance_does_not_corroborate_itself(self):
        self.decide("Check auxpow coinbase", "https://example.test/chain", run_id="same")
        self.decide("Check auxpow coinbase", "https://example.test/source", run_id="same")
        memory.sync(self.path, "core", "openai")
        self.assertEqual(self.only("core"), [])

    def test_decay_compacts_recall_but_keeps_original_searchable(self):
        body = " ".join(["general archived editorial context"] * 20) + " uniqueevidence"
        self.note("core", "openai", body)
        memory.sync(self.path, "core", "openai")
        early = memory.recall(self.path, "core", "openai", "uniqueevidence", now=1000)
        self.assertEqual(early[0]["summary_count"], 0)
        self.assertIn("uniqueevidence", early[0]["body"])
        late = memory.recall(self.path, "core", "openai", "uniqueevidence", mark_used=True,
                             now=1000 + 200 * memory.DAY)
        self.assertEqual(late[0]["summary_count"], 2)
        self.assertNotIn("uniqueevidence", late[0]["body"])
        archive = memory.archive(self.path, "core", "openai")
        self.assertEqual(archive[0]["access_count"], 1)
        self.assertIn("uniqueevidence", archive[0]["body"])
        self.assertEqual(archive[0]["provenance"]["origin"], "note:1")

    def test_completed_episode_import_uses_frozen_persona_and_mode(self):
        evidence = {"id": "verified", "title": "Verified source", "url": "https://example.test/ref", "status": "reviewed"}
        result = {"title": "Shared hash", "sources": [evidence], "next_question": "Which part needs confirmation?"}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "INSERT INTO runs VALUES(?,?,'demo',?,?,?,1000,NULL)",
                [
                    ("complete", "Merge mining", "done", json.dumps(result), json.dumps({"id": "core"})),
                    ("unfinished", "Draft", "running", json.dumps(result), json.dumps({"id": "core"})),
                    ("other", "Merge mining", "done", json.dumps(result), json.dumps({"id": "lab"})),
                ],
            )
        self.assertEqual(memory.sync(self.path, "core", "openai"), 0)
        self.assertEqual(memory.sync(self.path, "core", "demo"), 1)
        row = memory.archive(self.path, "core", "demo")[0]
        self.assertEqual(row["provenance"]["run_id"], "complete")
        self.assertEqual(row["provenance"]["sources"], [evidence])

    def test_live_semantic_paraphrase_recall_is_private_cached_and_receipted(self):
        self.note("core", "openai", "Feline alopecia affects companion animals.")
        self.note("core", "openai", "Steam lifts the turbine blades.")
        self.note("core", "demo", "Demo-only feline material.")
        self.note("lab", "openai", "Other persona has a private cat fact.")
        for desk, mode in (("core", "demo"), ("core", "openai"), ("lab", "openai")):
            memory.sync(self.path, desk, mode)

        def embed(model, inputs, key):
            self.assertEqual(model, "text-embedding-3-small")
            self.assertEqual(key, "test-only-credential")
            self.assertTrue(all("private cat fact" not in item and "Demo-only" not in item for item in inputs))
            return [[1, 0] if "turbine" not in item else [0, 1] for item in inputs], 42

        self.assertEqual(memory.recall(self.path, "core", "openai", "Why do cats lose their fur?"), [])
        with patch.dict(os.environ, {
            "STUDIO_SEMANTIC_RECALL": "1",
            "STUDIO_EMBED_MODEL": "text-embedding-3-small",
            "OPENAI_API_KEY": "test-only-credential",
        }):
            with patch.object(memory, "_request_embeddings", side_effect=embed) as provider:
                ranked = memory.recall(self.path, "core", "openai", "Why do cats lose their fur?", mark_used=True)
                self.assertEqual(ranked[0]["body"], "Feline alopecia affects companion animals.")
                self.assertEqual(ranked[0]["semantic_score"], 1.0)
                self.assertEqual(ranked[0]["ranking"], "semantic+lexical")
                memory.recall(self.path, "core", "openai", "Why do cats lose their fur?", mark_used=True)
                memory.recall(self.path, "core", "openai", "feline")
                memory.recall(self.path, "core", "demo", "feline", mark_used=True)
                self.assertEqual(provider.call_count, 1)
            state = memory.semantic_state(self.path, "core", "openai")
            self.assertEqual(state["calls"], 1)
            self.assertEqual(state["input_tokens"], 42)
            self.assertEqual(state["receipts"][0]["input_count"], 3)
            self.assertNotIn("test-only-credential", json.dumps(state))

    def test_embedding_failure_uses_lexical_results_and_one_error_receipt(self):
        self.note("core", "openai", "Recall the historical checkpoint.")
        memory.sync(self.path, "core", "openai")
        with patch.dict(os.environ, {"STUDIO_SEMANTIC_RECALL": "1", "OPENAI_API_KEY": "mocked"}):
            with patch.object(memory, "_request_embeddings", side_effect=TimeoutError):
                recalled = memory.recall(self.path, "core", "openai", "checkpoint", mark_used=True)
        self.assertEqual(recalled[0]["ranking"], "lexical")
        self.assertIsNone(recalled[0]["semantic_score"])
        state = memory.semantic_state(self.path, "core", "openai")
        self.assertEqual(state["calls"], 1)
        self.assertEqual(state["receipts"][0]["status"], "error")

    def test_quarantine_excludes_descendants_and_existing_derived_memories(self):
        parent = "a" * 32
        child = "b" * 32
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "INSERT INTO runs VALUES(?,'Held fixture','openai','failed',NULL,NULL,1000,?)",
                [(parent, None), (child, parent)],
            )
        self.decide("Check confidential checkpoint", "https://example.test/checkpoint", run_id=child)
        self.decide("Check confidential checkpoint", "https://example.test/independent")
        self.decide("Verify clean commitments", "https://example.test/core")
        self.decide("Verify clean commitments", "https://example.test/proof")
        memory.sync(self.path, "core", "openai")
        cores = self.only("core")
        self.assertEqual(len(cores), 2)
        parents = [row["id"] for row in cores]
        body = "Confidential checkpoint assumptions might inform a future explainer."
        reflected = memory.reflect(self.path, "core", "openai", body, parents)
        triage.flag(self.path, "Fixture report", "Private report detail remains on the specialist desk.", parent)

        archive = memory.archive(self.path, "core", "openai")
        self.assertNotIn(child, json.dumps(archive))
        self.assertNotIn(reflected["id"], {row["id"] for row in archive})
        self.assertEqual(len(self.only("core")), 1)
        with self.assertRaises(ValueError):
            memory.reflect(self.path, "core", "openai", body, parents)
        self.decide("Check confidential checkpoint", "https://example.test/late", run_id=child)
        self.assertEqual(memory.sync(self.path, "core", "openai"), 0)

        def embed(model, inputs, key):
            self.assertNotIn("future explainer", json.dumps(inputs))
            self.assertNotIn("Private report detail", json.dumps(inputs))
            return [[1, 0] for _ in inputs], 20

        with patch.dict(os.environ, {"STUDIO_SEMANTIC_RECALL": "1", "OPENAI_API_KEY": "mocked"}):
            with patch.object(memory, "_request_embeddings", side_effect=embed):
                recalled = memory.recall(self.path, "core", "openai", "related editorial notes", mark_used=True)
        self.assertNotIn(child, json.dumps(recalled))
        self.assertNotIn(reflected["id"], {row["id"] for row in recalled})


if __name__ == "__main__":
    unittest.main()
