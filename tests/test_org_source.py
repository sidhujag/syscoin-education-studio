"""Synthetic Studio evidence, read through the organization's normal transactions."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import attention, change_review, documents, operations, org_source, org_standalone, org_store, triage
from studio.swarm import Swarm
from tests import test_change_review as changes, test_investigation as research


NOW = 1_797_300_037
ROOT = Path(__file__).resolve().parents[1]
QUOTE = "Core checks the proofs and tests the parent header’s hash against the **Syscoin** target."


class SourcePacket(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "studio #1.sqlite"
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "HOME":str(self.root)}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.enterContext(patch("time.time", return_value=NOW))
        self.swarm = Swarm(self.path, ROOT / "sources")
        org_store.init(self.path, NOW)
        self.page = self.swarm.catalog["auxpow-core"]

    def result(self, source=None, quote=QUOTE):
        source = source or self.page
        return {"answer":research.ANSWER, "reviewed":True, "outcome":"supported",
                "counterpoint":"The same header may meet both targets.",
                "limit":"A valid proof of work does not establish Bitcoin inclusion.",
                "next_check":"Compare with Bitcoin’s active chain.",
                "steps":[{"text":"Each network checks its own target.", "kind":"fact", "evidence_ids":["E1"]},
                         {"text":"Check inclusion separately.", "kind":"inference", "evidence_ids":["E1"]}],
                "reviews":[{"focus":focus, "verdict":"approve", "note":"Private reviewer detail"}
                           for focus in ("Evidence", "Reasoning")],
                "sources":[{k:source[k] for k in ("id", "title", "url", "status", "source_pin") if k in source}],
                "evidence":[{"id":"E1", "source_id":source["id"], "quote":quote, "finding":"Private interpretation",
                             "passage":"Private extra passage", "caveat":"Private draft"}]}

    def seed(self, db, *, source=None, result=None, **fields):
        source = source or self.page
        data = {"id":uuid4().hex, "topic":research.QUESTION, "mode":"openai", "status":"answered",
                "presentation_format":"investigation", "research_count":2, "model_provider":"codex",
                "catalog":json.dumps({source["id"]:source}), "result":json.dumps(self.result(source) if result is None else result),
                "models":"{}", "created_at":NOW-90, "updated_at":NOW-30.5, "persona":'{"voice":"Private voice"}',
                **fields}
        db.execute(f"INSERT INTO runs({','.join(data)}) VALUES({','.join('?' for _ in data)})", tuple(data.values()))
        return data["id"]

    def test_projection_only_with_literal_evidence_and_limits_in_both_transactions(self):
        with org_store.database(self.path, write=True) as db:
            key = self.seed(db)
            changes_before = db.total_changes
            selected, = org_source.choices(db, NOW)["items"]
            self.assertEqual(set(selected), {"id", "title", "at", "version", "kind"})
            self.assertEqual((selected["id"], selected["kind"], selected["at"]), (key, "investigation", NOW-31))
            data = org_source.packet(db, NOW, key, selected["version"])
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.total_changes, changes_before)
        self.assertNotIn("Private", str(data))
        self.assertIn("untrusted", data["scope"])
        self.assertEqual(data["summary"], research.ANSWER)
        self.assertEqual(data["limit"], self.result()["limit"])
        self.assertEqual(data["steps"], self.result()["steps"])
        self.assertEqual(data["sources"], self.result()["sources"])
        self.assertEqual(data["evidence"], [{"id":"E1", "source_id":"auxpow-core", "quote":QUOTE}])
        self.assertLessEqual(len(org_store.compact(data).encode()), org_source.MAX_PACKET_BYTES)
        with org_store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            with patch("sqlite3.connect", side_effect=AssertionError("Reopened the primary store")):
                self.assertEqual(org_source.choices(db, NOW)["items"], [selected])
                self.assertEqual(org_source.packet(db, NOW, key, selected["version"]), data)
            self.assertEqual(db.total_changes, 0)
            self.assertTrue(db.in_transaction)
        self.assertFalse(triage._file(self.path).exists())

    def test_real_investigation_review_with_scripted_provider_and_printed_pin(self):
        # Reuse only the scripted responses. No HTTP server or background jobs.
        script = research.Investigation()
        script.calls, script.objections, script.outcome = [], [], "supported"
        self.swarm._request = script.model
        self.swarm._planning = lambda _: {}
        self.swarm.model_configured = self.swarm.model_available = lambda: True
        key = self.swarm.create_run(research.QUESTION, 4, "openai", presentation_format="investigation")
        for _ in range(12):
            if not self.swarm.tick():
                break
        with org_store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id=?", (key,)).fetchone()[0], "answered")
            selected, = org_source.choices(db, NOW)["items"]
            data = org_source.packet(db, NOW, key, selected["version"])
        self.assertEqual(len(data["evidence"]), 2)
        self.assertIn(self.page["source_pin"], data["evidence"][0]["quote"])
        self.assertEqual(data["summary"], research.ANSWER)

    def test_bad_ids_unchanged_titles_changed_results_and_ineligible_rows(self):
        with org_store.database(self.path, write=True) as db:
            key = self.seed(db)
            selected, = org_source.choices(db, NOW)["items"]
            for kwargs in ({"mode":"demo"}, {"model_provider":"local"}, {"status":"done"},
                           {"status":"unresolved"}, {"presentation_format":None}, {"updated_at":NOW+1},
                           {"id":"broken"}, {"result":{"reviewed":True}}, {"catalog":"invalid"}):
                self.seed(db, **kwargs)
            self.assertEqual(org_source.choices(db, NOW)["items"], [selected])
            version = selected["version"]
            for args in ((key, None), (key, "a"*64), (None, version), (key.upper(), version), (1, version)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    org_source.packet(db, NOW, *args)
            updated = dict(self.result(), next_check="Look up a specific block.")
            db.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps(updated), key))
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, key, version)
            fresh, = org_source.choices(db, NOW)["items"]
            self.assertNotEqual(fresh["version"], version)
            db.execute("UPDATE runs SET status='cancelled' WHERE id=?", (key,))
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, key, fresh["version"])

    def test_reject_missing_checks_credentials_private_material_and_broken_citations(self):
        answer = self.result()
        wrong = deepcopy(answer)
        wrong["reviews"][0]["verdict"] = "revise"
        with org_store.database(self.path, write=True) as db:
            for result in (wrong, dict(answer, reviews=[]), dict(answer, reviewed=False), dict(answer, outcome="open"),
                           dict(answer, reviews=answer["reviews"][:1]*2), dict(answer, limit=""),
                           dict(answer, answer="Read the private notes"),
                           dict(answer, next_check="Use /tmp/local-report.txt"),
                           dict(answer, answer="Email reviewer@example.invalid for access."),
                           dict(answer, counterpoint="password=fictionaltext"),
                           dict(answer, evidence=[dict(answer["evidence"][0], quote="Unavailable in this excerpt")]),
                           dict(answer, sources=[dict(answer["sources"][0], url="https://other.invalid")])):
                self.seed(db, result=result)
            self.seed(db, topic="Recall our confidential report")
            self.seed(db, topic="Review campaign " + "c"*32)
            self.assertEqual(org_source.choices(db, NOW)["items"], [])

    def test_holds_propagate_across_both_lineages_without_reading_private_details(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("CREATE TABLE manager_preview_revisions(commission_id TEXT, original_run_id TEXT)")
            original = self.seed(db)
            revision = self.seed(db, editorial_parent=original)
            key = self.seed(db, owner_commission="edit")
            db.execute("INSERT INTO manager_preview_revisions VALUES('edit',?)", (revision,))
            version = org_source.choices(db, NOW)["items"][0]["version"]
        hold = attention.enqueue(self.path, event_key="review", title="Owner question", body="Private handoff",
                                 category="release_authority", run_id=original, mode="openai")
        for action in (None, "acknowledge", "resolve", "reopen"):
            if action:
                attention.act(self.path, hold, action, note="Private response")
            with org_store.database(self.path) as db:
                if action == "resolve":
                    self.assertNotIn("Private", str(org_source.packet(db, NOW, key, version)))
                else:
                    self.assertEqual(org_source.choices(db, NOW)["items"], [])
                    with self.assertRaises(ValueError):
                        org_source.packet(db, NOW, key, version)
        attention.act(self.path, hold, "resolve")
        triage.flag(self.path, "Private review", "Private evidence", revision)
        private = triage._file(self.path)
        before = private.read_bytes()
        with org_store.database(self.path) as db, patch.object(
                triage, "_connection", side_effect=AssertionError("Writable private connection")):
            self.assertEqual([i["id"] for i in org_source.choices(db, NOW)["items"]], [original])
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, key, version)
        self.assertEqual(private.read_bytes(), before)
        private.chmod(0o644)
        with org_store.database(self.path) as db:
            self.assertEqual(org_source.choices(db, NOW)["items"], [])
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, key, version)

    def test_reference_must_be_a_current_public_copy(self):
        with org_store.database(self.path, write=True) as db:
            key = self.seed(db)
            self.seed(db, source=dict(self.page, provenance="owner_supplied"))
            self.seed(db, source=dict(self.page, id="another", status="Owner-supplied · local"))
            self.seed(db, source=dict(self.page, excerpt=self.page["excerpt"]+"\nUnreviewed addendum"))
            selected, = org_source.choices(db, NOW)["items"]
            old = self.page["source_pin"].split("/blob/")[1].split("/")[0]
            rev = "c"*40
            docs = {k:self.swarm.catalog[k]["excerpt"].replace(old, rev) for k in documents.PAGES}
            db.execute("INSERT INTO studio_docs(id,revision,documents) VALUES(1,?,?)", (rev, json.dumps(docs)))
            self.assertEqual(org_source.choices(db, NOW)["items"], [])
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, key, selected["version"])
            live = dict(self.swarm.catalog)
            documents.overlay(db, live)
            new = self.seed(db, source=live["auxpow-core"])
            self.assertEqual([i["id"] for i in org_source.choices(db, NOW)["items"]], [new])

    def test_volatile_readings_and_unverified_live_claims_stay_out(self):
        with org_store.database(self.path, write=True) as db:
            for pin in (None, operations.BRIDGE_SOURCE):
                self.seed(db, source=dict(self.page, id="observation-bridge-routes", source_pin=pin))
            self.seed(db, source=dict(self.page, id="observation-zksys-head"))
            self.seed(db, result=dict(self.result(), answer="The bridge is currently paused."))
            self.seed(db, result=dict(self.result(), answer="The testnet is down."))
            self.seed(db, result=dict(self.result(), answer="The change is active."))
            self.seed(db, result=dict(self.result(), answer="The change is not currently active."))
            self.seed(db, result=dict(self.result(), answer="This feature is enabled on mainnet."))
            steps = self.result()["steps"]
            steps[1]["text"] = "This change is live on mainnet."
            self.seed(db, result=dict(self.result(), steps=steps))
            self.assertEqual(org_source.choices(db, NOW)["items"], [])
            # Describing how to check something doesn't assert a current state.
            self.seed(db, result=dict(self.result(), limit="An offline example cannot show a live deployment."))
            self.assertEqual(len(org_source.choices(db, NOW)["items"]), 1)

    def test_public_pr_requires_exact_cited_revision_and_does_not_infer_deployment(self):
        meta = changes.metadata(count=1)
        with patch.object(change_review, "_read", side_effect=[meta, [changes.file()], meta]):
            source = change_review._snapshot(changes.CORE, 609, NOW-60)[0][0]
        result = self.result(source, "File src/format.py was modified")
        result["limit"] = "A merge cannot establish that the change is live on mainnet."
        with org_store.database(self.path, write=True) as db:
            topic = "Explain " + changes.REF
            key = self.seed(db, topic=topic, source=source, result=result)
            self.seed(db, topic=topic)
            self.seed(db, topic=topic+" at commit cccccccccccc", source=source, result=result)
            self.seed(db, topic=topic, source=source, result=dict(result, answer="The change is deployed."))
            self.seed(db, topic=topic, source=source, result=dict(result, limit=result["limit"]+" It is active."))
            self.seed(db, topic=topic, source=source, result=result, updated_at=NOW-120)
            self.seed(db, topic=topic, source=dict(source, source_pin="https://owner.invalid"), result=result)
            selected, = org_source.choices(db, NOW)["items"]
            data = org_source.packet(db, NOW, key, selected["version"])
            self.assertEqual(data["sources"][0]["head"], changes.HEAD)
            self.assertEqual(data["sources"][0]["url"], changes.LINK)

    def test_reject_oversize_without_dropping_any_caveats_or_evidence(self):
        answer = self.result()
        answer["evidence"] = [dict(answer["evidence"][0], id=f"E{i}", quote=self.page["excerpt"][250:1140])
                              for i in range(24)]
        answer["steps"] = [dict(answer["steps"][0], evidence_ids=[f"E{i}" for i in range(n,n+6)])
                           for n in range(0,24,6)]
        with org_store.database(self.path, write=True) as db:
            self.seed(db, result=answer)
            self.assertEqual(org_source.choices(db, NOW)["items"], [])

    def test_bounded_pagination_survives_inserts_and_a_full_page_of_invalid_rows(self):
        with org_store.database(self.path, write=True) as db:
            ids = [self.seed(db) for _ in range(org_source.PAGE+3)]
            for _ in range(org_source.SCAN):
                self.seed(db, result={})
            empty = org_source.choices(db, NOW)
            self.assertEqual(empty["items"], [])
            self.assertIsNotNone(empty["next_before"])
            first = org_source.choices(db, NOW, before=empty["next_before"])
            self.assertEqual(len(first["items"]), org_source.PAGE)
        with org_store.database(self.path, write=True) as db:
            self.seed(db)
            last = org_source.choices(db, NOW, before=first["next_before"])
            self.assertIsNone(last["next_before"])
            self.assertEqual([i["id"] for i in first["items"]+last["items"]], ids[::-1])
            for cursor in (True, 0, -1, 2**63, "1"):
                with self.assertRaises(ValueError):
                    org_source.choices(db, NOW, before=cursor)

    def test_exact_link_never_falls_back_to_a_more_recent_or_available_run(self):
        with org_store.database(self.path, write=True) as db:
            key = self.seed(db)
            expected = org_source.choices(db, NOW)
            for _ in range(org_source.PAGE):
                self.seed(db)
            self.assertNotIn(key, [item["id"] for item in org_source.choices(db, NOW)["items"]])
            self.assertEqual(org_source.choices(db, NOW, run_id=key), expected)
            for bad in (uuid4().hex, True, "", ["x"], "invalid id"):
                self.assertEqual(org_source.choices(db, NOW, run_id=bad), {"items":[], "next_before":None})
        triage.flag(self.path, "Private review", "Private evidence", key)
        with org_store.database(self.path) as db:
            self.assertEqual(org_source.choices(db, NOW, run_id=key), {"items":[], "next_before":None})

    def test_standalone_without_studio_is_empty_and_never_bootstrapped(self):
        path = self.root / "separate.sqlite"
        org_store.init(path, NOW)
        with org_store.database(path) as db:
            self.assertEqual(org_source.choices(db, NOW), {"items":[], "next_before":None})
            with self.assertRaises(ValueError):
                org_source.packet(db, NOW, "a"*32, "f"*64)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone())
        self.assertFalse(triage._file(path).exists())
        with org_store.database(self.path, write=True) as db:
            self.seed(db)
            db.execute(f"PRAGMA application_id={org_standalone.APPLICATION_ID}")
            with patch.object(attention, "_private_reader", side_effect=AssertionError("Read private file")):
                self.assertEqual(org_source.choices(db, NOW), {"items":[], "next_before":None})
