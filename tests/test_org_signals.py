"""Temporary Studio databases only. No live sampler, model or scheduler."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import (attention, editorial, manager, media, operations as ops, org_observations,
                    org_signals, org_standalone, outreach, personas, preview_review, research_feed,
                    swarm, triage)


NOW = 1_798_000_000
PRIVATE = "unshared-owner-content"


class StudioSignalsTests(TestCase):
    def setUp(self):
        offline = AssertionError("No provider, probe or sampling in a snapshot")
        self.enterContext(patch("socket.socket.connect", side_effect=offline))
        self.enterContext(patch.object(ops, "_operator", side_effect=offline))
        self.enterContext(patch.object(ops, "_request", side_effect=offline))
        self.enterContext(patch.dict(os.environ, {"STUDIO_MONITOR": "1"}))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.row_factory = sqlite3.Row

    def setup_studio(self):
        self.db.executescript(swarm.DB_SCHEMA + """
            ALTER TABLE runs ADD COLUMN editorial_parent TEXT;
            ALTER TABLE runs ADD COLUMN owner_commission TEXT;
            """ + manager.DDL + preview_review.REVISION_DDL + personas.DDL + editorial.DDL +
            outreach.DDL + ops.SCHEMA + research_feed.SCHEMA)
        media.init(self.path)

    def read(self, audience="owner", now=NOW):
        data = org_signals.snapshot(self.db, now, audience=audience)
        encoded = json.dumps(data, allow_nan=False)
        self.assertNotIn(PRIVATE, encoded)
        self.assertNotIn(str(self.path), encoded)
        self.assertLess(len(encoded), 4000)
        return data

    def run_row(self, key, status="done", mode="openai", fmt=None, parent=None, commission=None):
        self.db.execute("""INSERT INTO runs(id,topic,mode,status,research_count,catalog,models,created_at,
                updated_at,presentation_format,editorial_parent,owner_commission)
            VALUES(?,?,?,?,1,'{}','{}',1,1,?,?,?)""", (key, PRIVATE, mode, status, fmt, parent, commission))

    def drafts(self, key, *statuses):
        self.db.executemany("""INSERT INTO outreach_campaigns(id,run_id,version,packet,channels,provider,
                models,status,created_at,updated_at) VALUES(?,?,'1',?,'["x","reddit"]','codex','{}',?,1,1)""",
            [(f"{key}-{i}", key, PRIVATE, status) for i, status in enumerate(statuses)])

    def sample(self, key, status, detail=PRIVATE, *, at=NOW, observed=NOW):
        self.db.execute("""INSERT INTO operations_samples(check_id,at,observed_at,status,detail,head)
            VALUES(?,?,?,?,?,123)""", (ops.sample_id(key), at, observed, status, detail))

    def test_blank_and_standalone_do_not_consult_neighboring_stores(self):
        with patch.object(attention, "_private_reader", side_effect=AssertionError("private lookup")):
            self.assertEqual(self.read(), {})
            self.db.execute(f"PRAGMA application_id={org_standalone.APPLICATION_ID}")
            self.db.executescript(ops.SCHEMA)
            self.assertEqual(self.read(), {})
        self.assertFalse(triage._file(self.path).exists())

    def test_partial_store_read_inside_exclusive_transaction_writes_nothing(self):
        self.db.executescript(ops.SCHEMA + research_feed.SCHEMA)
        self.db.execute("BEGIN EXCLUSIVE")
        self.sample("zksys_rpc", "healthy")
        self.sample("zksys_head", "waiting")
        self.db.execute("PRAGMA query_only=ON")
        before = self.db.total_changes
        with patch("sqlite3.connect", side_effect=AssertionError("Reopened database")):
            data = self.read()
        self.assertEqual(self.db.total_changes, before)
        self.assertTrue(self.db.in_transaction)
        self.assertIsNone(data["desks"])
        self.assertIsNone(data["jobs"])
        self.assertIsNone(data["outreach"])
        self.assertEqual(data["testnet"]["observed_at"], NOW)
        self.assertIn("block 123", data["testnet"]["summary"])
        self.assertEqual(data["research"]["status"], "pending")
        self.assertEqual(self.db.execute("SELECT count(*) FROM research_activity").fetchone()[0], 0)
        self.assertFalse(triage._file(self.path).exists())
        self.db.rollback()
        self.assertEqual(self.read()["testnet"]["status"], "pending")

    def test_workflow_states_are_separate_from_demo_and_approval(self):
        self.setup_studio()
        self.db.executemany("""INSERT INTO personas(id,name,voice,beat,repo,hours,mode,enabled,standby_since)
            VALUES(?,?,'','','',12,?,?,?)""", [
                (str(i), PRIVATE, *row) for i, row in enumerate([
                    ("openai", 1, None), ("openai", 0, None), ("openai", 1, 9),
                    ("demo", 1, None), ("openai", 1, None)])])
        self.db.execute("""INSERT INTO persona_formations(persona_id,parent_id,decision_id,mode,
            created_at,name_key,beat_key) VALUES('4','3',1,'demo',1,'demo','demo')""")
        self.run_row("assigned", "queued", commission="starting")
        self.run_row("live", "running", fmt="investigation")
        self.run_row("past", "answered", fmt="investigation")
        self.run_row("demo", "queued", mode="demo", fmt="investigation")
        self.db.executemany("""INSERT INTO manager_commissions(id,request_id,desk_id,desk_name,topic,
            research_count,mode,status,created_at,updated_at) VALUES(?,?,'1','',?,1,?,?,1,1)""", [
                (key, key, PRIVATE, mode, stage) for key, mode, stage in [
                    ("waiting", "openai", "queued"), ("starting", "openai", "launching"), ("demo", "demo", "queued")]])
        self.db.executemany("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at)
            VALUES(?,'1',?,'delivery',?,1,1)""", [("past", "openai", PRIVATE), ("demo", "demo", PRIVATE)])
        self.drafts("past", "queued", "drafting", "checking", "review", "approved", "failed", "cancelled")
        self.drafts("demo", "review", "approved")
        self.drafts("orphan", "review")
        self.db.executemany("""INSERT INTO media_jobs(run_id,status,detail,delivery_issues,updated_at)
            VALUES(?,?,?,?,1)""", [
                ("assigned", "ready", PRIVATE, '["x","instagram"]'), ("live", "waiting", PRIVATE, None),
                ("past", "failed", "x needs attention: " + PRIVATE, None), ("demo", "ready", PRIVATE, '["x"]')])
        data = self.read()
        self.assertEqual(data["desks"], {"enabled": 1, "paused": 1, "standby": 1})
        self.assertEqual(data["jobs"], {"queued": 1, "running": 1, "investigations": 1,
                                       "commissions": 1, "editorial": 1})
        self.assertEqual(data["demo"], {"jobs": 1, "desks": 2})
        self.assertEqual(data["outreach"], {"active": 3, "review": 1, "approved": 1, "failed": 1})
        self.assertEqual(data["media"], {"active": 1, "failed": 1, "delivery_attention": 2})

    def test_owner_inbox_and_inherited_holds_never_reach_management(self):
        self.setup_studio()
        self.run_row("parent")
        self.run_row("child", parent="parent")
        self.run_row("preview", commission="revision")
        self.run_row("other")
        self.run_row("demo", mode="demo")
        self.db.execute("""INSERT INTO manager_preview_revisions(request_id,preview_request_id,feedback,
            commission_id,created_at,original_run_id) VALUES('a','b',?,'revision',1,'child')""", (PRIVATE,))
        self.drafts("preview", "review", "approved", "cancelled")
        self.drafts("demo", "review")
        private = triage._file(self.path)
        with closing(sqlite3.connect(private)) as db, db:
            private.chmod(0o600)
            db.executescript(triage.SCHEMA + attention.DDL)
            db.executemany("""INSERT INTO private_triage(title,evidence,origin,status,created_at,updated_at)
                VALUES(?,?,?,'reviewed',1,1)""", [(PRIVATE, PRIVATE, run) for run in ("parent", "demo")])
            db.execute("""INSERT INTO owner_attention(event_key,title,body,origin,speaker,source_ids,refs,
                run_id,mode,status,category,unread,created_at,updated_at)
                VALUES('owner',?,?,'owner',?,'[]','[]','other','openai','open','owner_question',1,1,1)""",
                (PRIVATE, PRIVATE, PRIVATE))
            # An old unread GitHub automation request is activity in the current owner view.
            db.execute("""INSERT INTO owner_attention(event_key,title,body,origin,speaker,speaker_role,
                source_ids,refs,mode,status,category,unread,created_at,updated_at)
                VALUES(?,?,?,'community:github','@sample','unverified','[]',?,
                'openai','open','owner_question',1,1,1)""", (
                    "community:github:syscoin/syscoin:comment:23:" + "f"*20,
                    "syscoin/syscoin discussion · @sample",
                    "Public contributor @sample · 2026-11-01T12:12:12Z\n\n@codex review",
                    json.dumps(["https://github.com/syscoin/syscoin/pull/42#issuecomment-23",
                                "https://github.com/sample"])))
        before = private.read_bytes()
        data = self.read()
        self.assertEqual(data["inbox"], {"open": 1, "unread": 1, "activity": 1})
        self.assertEqual(data["holds"], {"runs": 4, "outreach": 2})
        self.assertEqual(before, private.read_bytes())
        with patch.object(attention, "_private_reader", side_effect=AssertionError("private lookup")), \
                patch.object(org_signals, "_operator", side_effect=AssertionError("private coverage")):
            common = {"desks", "jobs"}
            self.assertEqual(set(self.read("coordinator")), common | {"outreach", "media", "research", "testnet"})
            self.assertEqual(set(self.read("engineering")), common | {"research", "testnet"})
            self.assertEqual(set(self.read("marketing")), common | {"outreach", "media"})
            self.assertEqual(self.read("reader"), {})
        private.chmod(0o644)
        self.assertIsNone(self.read()["inbox"])
        self.assertIsNone(self.read()["holds"])

    def test_research_counts_only_expected_routes_and_recent_successes(self):
        self.db.executescript(research_feed.SCHEMA)
        routes = [(repo, route, NOW) for repo in research_feed.PROJECTS for route in research_feed.ROUTES]
        self.db.executemany("INSERT INTO research_activity(repo,route,last_success) VALUES(?,?,?)",
                            routes + [("ignored", "pulls", NOW)])
        self.assertEqual(self.read()["research"], {"status": "ready", "fresh": len(routes), "total": len(routes)})
        self.db.execute("UPDATE research_activity SET problem=? WHERE rowid=1", (PRIVATE,))
        self.db.execute("UPDATE research_activity SET last_success=? WHERE rowid=2", (NOW + 1,))
        self.db.execute("UPDATE research_activity SET last_success=? WHERE rowid=3", (PRIVATE,))
        self.assertEqual(self.read()["research"], {"status": "partial", "fresh": len(routes)-3, "total": len(routes)})
        self.assertEqual(self.read(now=NOW + 2 * research_feed.INTERVAL + 1)["research"]["status"], "stale")

    def test_public_body_uses_only_current_testnet_facts_and_original_report_times(self):
        self.db.executescript(ops.SCHEMA)
        for key in org_observations.TESTNET_CHECKS:
            detail = ("USDC unpaused · tSYS unpaused · latest block 123 · finalized reading agrees at block 121"
                      if key in ops.BRIDGE_CHECKS else PRIVATE)
            self.sample(key, "waiting" if key == "zksys_head" else "healthy", detail)
        self.sample("sequencer", "healthy", ops.IDLE_REPORT, observed=NOW - ops.REPORT_TTL)
        self.sample("bridge", "warning", "Operator reports down.", observed=NOW - 2)
        self.sample("validators", "stale", observed=NOW - 600)
        self.sample("servers", "healthy", PRIVATE)
        data = self.read()
        self.assertEqual(data["operator"], {"reported": 2, "old": 1, "unknown": [], "missing": 1, "observed_at": {
            "sequencer": NOW - ops.REPORT_TTL, "bridge": NOW - 2, "validators": NOW - 600, "servers": None}})
        public = data["testnet"]
        self.assertEqual(public, self.read("engineering")["testnet"])
        self.assertEqual(public["status"], "observed")
        self.assertEqual(public["observed_at"], NOW)
        self.assertIn("on demand", public["summary"])
        self.assertIn("unpaused", public["summary"])
        self.assertNotIn("waiting for transactions", public["summary"])
        self.assertNotIn("reports down", json.dumps(data))
        self.assertEqual(self.read(now=NOW + 1)["operator"]["old"], 2)
        later = NOW + ops.STALE_AFTER + 1
        self.sample("servers", "healthy", "Operator reports healthy.", at=later, observed=later)
        self.sample("nevm_rpc", "healthy", at=later, observed=later)
        self.assertEqual(self.read(now=later)["testnet"], {"status": "stale", "summary": "", "observed_at": None})
        with patch.dict(os.environ, {"STUDIO_MONITOR": "0"}):
            disabled = self.read(now=later)
            self.assertEqual(disabled["testnet"]["status"], "off")
            self.assertIsNone(disabled["operator"])

    def test_bad_timestamps_and_old_deployments_do_not_establish_coverage(self):
        self.db.executescript(ops.SCHEMA)
        self.sample("bridge_routes@retired", "healthy")
        self.sample("sequencer", "healthy", ops.IDLE_REPORT, observed=NOW + 1)
        self.sample("servers", "healthy", "Operator reports healthy.", observed=NOW - 1, at=NOW + 1)
        self.assertEqual(self.read()["operator"]["missing"], len(ops.OPERATOR))
        self.assertEqual(self.read()["testnet"]["status"], "pending")
        self.sample("zksys_rpc", "healthy", at=PRIVATE)
        self.assertEqual(self.read()["testnet"], {"status": "unavailable", "summary": "", "observed_at": None})

    def test_connected_observer_can_explicitly_report_unknown(self):
        self.db.executescript(ops.SCHEMA)
        self.sample("sequencer","unavailable","Operator reports unknown.")
        op = self.read()["operator"]
        self.assertEqual((op["reported"],op["missing"],op["unknown"]),(0,3,["sequencer"]))
        self.assertEqual(op["observed_at"]["sequencer"],NOW)
        self.assertNotIn("operator",self.read("coordinator"))
        self.assertEqual(self.read(now=NOW+ops.REPORT_TTL+1)["operator"]["old"],1)

    def test_private_corruption_does_not_affect_what_a_lead_sees(self):
        self.db.executescript(ops.SCHEMA)
        self.sample("zksys_rpc", "healthy")
        self.sample("zksys_head", "waiting")
        baseline = self.read("coordinator")
        self.sample("sequencer", "healthy", ops.IDLE_REPORT, observed=PRIVATE)
        self.assertEqual(baseline, self.read("coordinator"))
        owner = self.read()
        self.assertEqual(owner["testnet"], baseline["testnet"])
        self.assertEqual(owner["operator"]["missing"], len(ops.OPERATOR))

    def test_attention_states_preserve_public_evidence_without_raw_diagnostics(self):
        self.db.executescript(ops.SCHEMA)
        self.sample("zksys_rpc", "healthy")
        self.sample("zksys_head", "waiting")
        self.sample("bridge_reverse", "unavailable")
        issue = self.read("engineering")["testnet"]
        self.assertEqual(issue["status"], "check_routes")
        self.assertIn("Tanenbaum → Sepolia — pause settings unavailable", issue["summary"])
        self.sample("testnet_node", "warning")
        self.assertEqual(self.read()["testnet"]["status"], "check_services")
        self.db.execute("UPDATE operations_samples SET status='warning' WHERE check_id='zksys_head'")
        self.assertEqual(self.read()["testnet"]["status"], "check_progress")
