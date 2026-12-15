"""Offline fixtures for the weekly owner review. No services, drafts or reader lookups."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import audience, org_signals, org_standalone, org_store, org_weekly


NOW = int(datetime(2026, 9, 14, tzinfo=timezone.utc).timestamp())
WEEK = org_weekly.WEEK
PRIVATE = "unshared-private-fixture"
ASSIGN = {"case_id": 1, "goal": "successful_quickstarts", "target": 6}
REVIEW = {"case_id": 1, "experiment_id": 1, "decision": "review"}

# Deliberately include tempting unrelated private and simulated tables.
TABLES = """
CREATE TABLE org_members(id TEXT PRIMARY KEY, active INTEGER, sector TEXT, rank TEXT);
INSERT INTO org_members VALUES('marketing',1,'marketing','manager');
CREATE TABLE org_cases(id INTEGER PRIMARY KEY, revision INTEGER, title TEXT, status TEXT, draft TEXT, lead_id TEXT);
CREATE TABLE org_case_threads(thread TEXT PRIMARY KEY, case_id INTEGER, status TEXT, created_at INTEGER,
                              answered_at INTEGER, reply_url TEXT);
CREATE TABLE org_case_sources(source TEXT PRIMARY KEY, thread TEXT, kind TEXT, created_at INTEGER);
CREATE TABLE owner_attention(body TEXT);
CREATE TABLE org_reactions(outcome TEXT);
CREATE TABLE outreach_contributors(name TEXT);
CREATE TABLE runs(id TEXT,mode TEXT);
CREATE TABLE media_jobs(run_id TEXT,status TEXT,detail TEXT,delivery_issues TEXT);
"""


class WeeklyTests(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "studio.sqlite"
        self.db = self.connect()
        self.db.executescript(TABLES + org_weekly.SCHEMA + audience.WEEKLY)
        self.db.executemany("INSERT INTO org_cases VALUES (?,1,?,?,?,'marketing')",
                            [(1, PRIVATE+" SDK installation", "drafted", PRIVATE),
                             (2, PRIVATE+" bridge", "uncertain", PRIVATE),
                             (3, PRIVATE, "answered", PRIVATE)])
        self.db.execute("INSERT INTO owner_attention VALUES(?)", (PRIVATE,))
        self.db.execute("INSERT INTO org_reactions VALUES(?)", (PRIVATE,))
        self.db.execute("INSERT INTO outreach_contributors VALUES(?)", (PRIVATE,))
        self.db.commit()

    def connect(self):
        db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def account(self, n, end, source="Owner import", platform="x", **counts):
        audience._store(self.db, source, platform, n, end, counts)

    def weekly(self, now=NOW, role="marketing"):
        data = org_signals.snapshot(self.db, now, audience=role)["weekly"]
        self.assertNotIn(PRIVATE, json.dumps(data, allow_nan=False))
        return data

    def test_dated_comparisons_use_the_same_account_source_and_adjacent_week_only(self):
        self.account(1, "2026-09-06", returning_readers={"total": 12}, unique_readers={"total": 0})
        self.account(1, "2026-09-13", returning_readers={"total": 6}, unique_readers={"total": 5},
                     followers={"total": 7, "previous": 4})
        self.account(1, "2026-09-13", "Postmill", returning_readers={"total": 31})
        self.account(2, "2026-09-05", returning_readers={"total": 53})
        self.account(2, "2026-09-13", returning_readers={"total": 7})
        self.account(3, "2026-09-13", views={"total": 20000})
        self.account(1, "2026-09-14", returning_readers={"total": 777})
        data = self.weekly()
        metrics = {(r["source"],r["account"]): r["metrics"] for r in data["accounts"]}
        self.assertEqual(metrics["Owner import",1]["returning_readers"], {"total": 6, "delta": -6})
        self.assertEqual(metrics["Owner import",1]["unique_readers"]["delta"], 5)
        self.assertEqual(metrics["Owner import",1]["followers"]["delta"], 3)
        self.assertIsNone(metrics["Postmill",1]["returning_readers"]["delta"])
        self.assertIsNone(metrics["Owner import",2]["returning_readers"]["delta"])
        self.assertEqual(metrics["Owner import",3], {})
        self.assertEqual(data["accounts"][0]["from"], "2026-09-07")
        self.assertIn("cannot be attributed", data["note"])
        self.assertIn("net", data["note"])
        self.assertNotIn("20000", json.dumps(data))

    def test_limits_and_untrusted_metrics_never_expose_labels(self):
        for n in range(1, 40):
            self.account(n, "2026-09-13", returning_readers={"total": n})
        self.account(1, "2026-09-13", returning_readers={"total": PRIVATE}, readers={"total": False},
                     followers={"total": -1}, custom={"total": 250})
        self.account(2, "2026-09-13", returning_readers={"total": 3, "previous": PRIVATE})
        self.account(3, "2026-09-13", PRIVATE, readers={"total": 3100})
        self.account(4, "2026-09-13", platform=PRIVATE, readers={"total": 3101})
        self.db.execute("UPDATE audience_weeks SET metrics=? WHERE account=5", (PRIVATE,))
        result = self.weekly()
        self.assertEqual(len(result["accounts"]), org_weekly.MAX_ACCOUNTS)
        self.assertTrue(result["more_accounts"])
        for i in (0, 1, 4):
            self.assertEqual(result["accounts"][i]["metrics"], {})
        self.assertLess(len(json.dumps(result)), 4000)

    def test_only_public_threads_drive_unanswered_repeats_and_response_time(self):
        self.db.executemany("INSERT INTO org_case_threads VALUES(?,?,?,?,?,?)", [
            ("a", 1, "unanswered", NOW-WEEK-10, None, ""),
            ("b", 1, "reopened", NOW-5, NOW-3, PRIVATE),
            ("c", 2, "uncertain", NOW-30, None, ""),
            ("d", 3, "answered", NOW-40, NOW-20, PRIVATE),
            ("e", 3, "answered", NOW-120, NOW-10, PRIVATE),
            ("f", 3, "answered", NOW-WEEK-4, NOW-WEEK, PRIVATE),
            ("g", 3, "answered", NOW-10, NOW+4, PRIVATE),
            ("h", 3, "answered", NOW-10, NOW-3, ""),
            ("i", 3, "answered", NOW-10, NOW-11, PRIVATE)])
        self.db.executemany("INSERT INTO org_case_sources VALUES(?,?,?,?)", [
            ("1", "a", "question", NOW-WEEK-10), ("2", "a", "question", NOW-20),
            ("3", "b", "question", NOW-5), ("4", "b", "reply", NOW-4),
            ("5", "c", "question", NOW-30), ("6", "c", "question", NOW+1)])
        self.db.executemany("INSERT INTO runs VALUES(?,?)", [("live", "openai"), ("demo", "demo")])
        self.db.executemany("INSERT INTO media_jobs VALUES(?,'ready',?,'[\"x\"]')",
                            [("live", PRIVATE), ("demo", PRIVATE)])
        result = self.weekly()
        self.assertEqual(result["topics"], [{"topic": "quickstart", "count": 2}, {"topic": "bridging", "count": 1}])
        self.assertEqual(result["unanswered"], 3)
        self.assertEqual(result["repeat_questions"], 2)
        self.assertEqual((result["responses"], result["response_seconds"]), (2, 65))
        self.assertEqual((result["unresolved_deliveries"], result["uncertain_replies"], result["flagged_media"]),
                         (2, 1, 1))

    def test_read_inside_exclusive_transaction_has_no_side_effects(self):
        self.db.execute("BEGIN EXCLUSIVE")
        self.account(1, "2026-09-13", readers={"total": 415})
        self.db.execute("PRAGMA query_only=ON")
        before = self.db.total_changes
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected connection")):
            data = self.weekly()
            self.assertEqual(self.weekly(role="coordinator"), data)
            self.assertEqual(self.weekly(role="owner"), data)
            self.assertNotIn("weekly", org_signals.snapshot(self.db, NOW, audience="engineering"))
            self.assertEqual({}, org_signals.snapshot(self.db, NOW, audience="reader"))
            self.assertEqual(self.db.total_changes, before)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(data["accounts"][0]["metrics"]["readers"]["total"], 415)
        self.db.rollback()
        self.assertEqual(self.weekly()["accounts"], [])
        self.assertIsNone(self.weekly()["response_seconds"])

    def test_experiment_survives_restart_and_review_freezes_its_window(self):
        assigned = org_weekly.assign(self.db, NOW, ASSIGN)
        self.assertEqual(assigned, {"case_id": 1, "experiment_id": 1, "status": "running"})
        self.assertEqual(self.weekly()["experiment"]["end"], NOW + WEEK)
        self.db.commit()
        self.db = self.connect()
        with self.assertRaises(org_store.Conflict):
            org_weekly.assign(self.db, NOW + WEEK, {**ASSIGN, "case_id": 2})
        with self.assertRaises(org_store.Conflict):
            org_weekly.review(self.db, NOW + WEEK - 1, REVIEW)
        self.assertEqual(self.weekly(NOW + WEEK)["experiment"]["status"], "due")
        self.account(1, "2026-09-20", returning_readers={"total": 10})
        self.account(1, "2026-09-27", returning_readers={"total": 40})
        self.account(2, "2026-09-06", returning_readers={"total": 22})
        self.db.execute("INSERT INTO org_case_threads VALUES('a',1,'answered',?,?,?)",
                        (NOW + 10, NOW + 40, PRIVATE))
        self.db.execute("UPDATE org_cases SET status='answered' WHERE id=1")
        later = NOW + 3 * WEEK
        receipt = org_weekly.review(self.db, later, {**REVIEW, "successful_quickstarts": 0})
        self.assertEqual(receipt["status"], "reviewed")
        result = self.weekly(later)["experiment"]
        self.assertEqual(result["successful_quickstarts"], 0)
        self.assertEqual(result["response_seconds"], 30)
        self.assertEqual([a["returning_readers"] for a in result["accounts"]], [10])
        self.db.execute("UPDATE org_case_threads SET status='reopened'")
        self.account(1, "2026-09-20", returning_readers={"total": 45})
        org_weekly.assign(self.db, later, {**ASSIGN, "case_id": 2})
        self.assertEqual(org_weekly.latest(self.db, later, 1), result)
        with self.assertRaises(org_store.Conflict):
            org_weekly.review(self.db, later, REVIEW)
        self.assertEqual(self.weekly(later)["experiment"]["case_id"], 2)

    def test_only_the_seventh_account_reported_returning_readers(self):
        org_weekly.assign(self.db, NOW, {**ASSIGN, "goal": "returning_readers"})
        for n in range(1, 7):
            self.account(n, "2026-09-20", followers={"total": 2})
        self.account(7, "2026-09-20", returning_readers={"total": 29})
        org_weekly.review(self.db, NOW + WEEK + 4 * org_store.DAY, REVIEW)
        self.db.commit()
        self.db = self.connect()
        result = self.weekly(NOW + 2 * WEEK)
        self.assertTrue(result["more_accounts"])
        review = result["experiment"]
        self.assertFalse(review["more_accounts"])
        self.assertEqual(review["account_count"], 1)
        self.assertEqual(review["accounts"], [{"source": "Owner import", "platform": "x", "account": 7,
                                                "ends_on": "2026-09-20", "returning_readers": 29}])

    def test_all_eligible_accounts_are_saved_once_regardless_of_order(self):
        for reverse in (0, 1):
            with self.subTest(reverse=reverse):
                self.db.execute(f"PRAGMA reverse_unordered_selects={reverse}")
                org_weekly.assign(self.db, NOW, ASSIGN)
                accounts = range(1, 81)
                for n in reversed(accounts) if reverse else accounts:
                    self.account(n, "2026-09-18", returning_readers={"total": n})
                    self.account(n, "2026-09-17", returning_readers={"total": 9999})
                    self.account(n, "2026-09-19", followers={"total": n})
                self.account(1, "2026-09-18", "Postmill", returning_readers={"total": 0})
                self.account(1, "2026-09-18", platform="reddit", returning_readers={"total": 700})
                self.account(81, "2026-09-21", returning_readers={"total": 30})
                self.account(82, "2026-09-13", returning_readers={"total": 30})
                self.account(83, "2026-09-18", returning_readers={"total": False})
                org_weekly.review(self.db, NOW + WEEK, REVIEW)
                rows = self.db.execute("""SELECT source,platform,account,returning_readers
                                          FROM org_experiment_readers""")
                saved = {(s,p,n): v for s,p,n,v in rows}
                expected = {("Owner import","x",n): n for n in accounts}
                expected.update({("Postmill","x",1): 0, ("Owner import","reddit",1): 700})
                self.assertEqual(saved, expected)
                result = self.weekly(NOW + WEEK)
                review = result["experiment"]
                self.assertTrue(review["more_accounts"])
                self.assertEqual(review["account_count"], len(expected))
                self.assertEqual(len(review["accounts"]), org_weekly.MAX_ACCOUNTS)
                self.assertIn("6 of 82", result["note"])
                self.db.rollback()

    def test_owner_decisions_reject_invalid_cross_case_and_stale_writes(self):
        for invalid in ({"target": False}, {"goal": PRIVATE}, {"case_id": 999}, {"case_id": 3},
                        {"revision": 2}, {"target": 2**53}, {"target": -1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                org_weekly.assign(self.db, NOW, {**ASSIGN, **invalid})
        self.assertIsNone(self.weekly()["experiment"])
        org_weekly.assign(self.db, NOW, ASSIGN)
        for invalid in ({"case_id": 2}, {"decision": "cancel", "successful_quickstarts": 5},
                        {"experiment_id": 2}, {"decision": PRIVATE}, {"successful_quickstarts": True}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                org_weekly.review(self.db, NOW + WEEK, {**REVIEW, **invalid})
        cancelled = org_weekly.review(self.db, NOW, {**REVIEW, "decision": "cancel"})
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(self.weekly()["experiment"]["successful_quickstarts"])
        self.db.rollback()
        self.assertIsNone(self.weekly()["experiment"])

    def test_an_inactive_case_lead_cannot_receive_a_new_experiment_or_block_a_review(self):
        self.db.execute("UPDATE org_members SET active=0")
        with self.assertRaises(org_store.Conflict):
            org_weekly.assign(self.db, NOW, ASSIGN)
        self.db.execute("UPDATE org_members SET active=1")
        org_weekly.assign(self.db, NOW, ASSIGN)
        self.db.execute("UPDATE org_members SET active=0")
        self.assertEqual(org_weekly.review(self.db, NOW+WEEK, REVIEW)["status"], "reviewed")

    def test_no_standalone_signal_or_implicit_setup(self):
        self.db.execute(f"PRAGMA application_id={org_standalone.APPLICATION_ID}")
        self.assertEqual(org_signals.snapshot(self.db, NOW), {})
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            self.assertIsNone(org_weekly.snapshot(db, NOW))
            with self.assertRaises(ValueError):
                org_weekly.assign(db, NOW, ASSIGN)
            self.assertEqual(list(db.execute("SELECT * FROM sqlite_master")), [])


class PublicCaseJourney(TestCase):
    def test_owner_verified_replies_and_reopened_cases_feed_the_actual_lead_context(self):
        from studio import org_cases, org_coordination, swarm
        with TemporaryDirectory() as folder, patch("socket.socket.connect", side_effect=AssertionError("offline")):
            path = Path(folder) / "studio.sqlite"
            with closing(sqlite3.connect(path)) as db:
                db.executescript(swarm.DB_SCHEMA)
            org_store.init(path, NOW)
            with closing(sqlite3.connect(path)) as db:
                db.executescript(org_cases.SCHEMA + org_weekly.SCHEMA)
            with org_store.database(path, write=True) as db:
                link = "https://github.com/syscoin/syscoin/issues/987654321"
                case = dict(action="case_create", url=link, approved=True, title="SDK "+PRIVATE, lead_id="marketing",
                            due_at=NOW+WEEK, criteria=PRIVATE, next_action=PRIVATE, call_budget=3)
                receipt = org_cases.act(db, NOW, case)
                org_weekly.assign(db, NOW, {**ASSIGN, **receipt})
                self.assertEqual(org_cases.act(db, NOW+1, case), receipt)
                receipt = org_cases.act(db, NOW+2, dict(action="case_update", **receipt, operation="link",
                                        url=link+"#issuecomment-123", approved=True))
                receipt = org_cases.act(db, NOW+3, dict(action="case_update", **receipt, operation="draft",
                                        draft=PRIVATE, evidence="https://docs.syscoin.org/"))
                def read(role, now):
                    context = {}
                    org_coordination.attach(db, org_store.member(db, role), now, context)
                    return context.get("studio", {}).get("signals", {}).get("weekly")
                current = read("marketing", NOW+4)
                self.assertNotIn(PRIVATE, json.dumps(current))
                self.assertEqual((current["unanswered"], current["repeat_questions"]), (1, 1))
                self.assertIsNone(current["response_seconds"])
                self.assertEqual(current, read("coordinator", NOW+4))
                self.assertIsNone(read("engineering", NOW+4))
                self.assertIsNone(read("auxpow", NOW+4))
                verify = dict(action="case_update", operation="verify", url=link,
                              reply_url=link+"#issuecomment-456", approved=True)
                receipt = org_cases.act(db, NOW+5, {**verify, **receipt, "observed": "different"})
                self.assertEqual(read("marketing", NOW+6)["uncertain_replies"], 1)
                receipt = org_cases.act(db, NOW+40, {**verify, **receipt, "observed": PRIVATE})
                checked = read("marketing", NOW+41)
                self.assertEqual((checked["unanswered"], checked["responses"], checked["response_seconds"]), (0, 1, 40))
                org_cases.act(db, NOW+42, dict(action="case_update", operation="reopen", note=PRIVATE, **receipt))
                opened = read("marketing", NOW+43)
                self.assertEqual((opened["unanswered"], opened["responses"]), (1, 0))
                self.assertEqual(db.execute("SELECT enabled FROM org_control").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)

    def test_owner_receipts_replay_after_restart_and_parallel_assignment(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from studio import organization, swarm
        with TemporaryDirectory() as folder, patch("socket.socket.connect", side_effect=AssertionError("offline")):
            path = Path(folder) / "studio.sqlite"
            with closing(sqlite3.connect(path)) as db:
                db.executescript(swarm.DB_SCHEMA)
            org_store.init(path, NOW)
            app = SimpleNamespace(db_path=path, model_provider="codex")
            created = organization.act(app, dict(action="case_create", request_id="setup", version=1,
                url="https://github.com/syscoin/syscoin/issues/987654321", approved=True,
                title="SDK", lead_id="marketing", due_at=NOW+WEEK, criteria=PRIVATE,
                next_action=PRIVATE, call_budget=0), now=NOW)
            command = dict(action="assign_experiment", request_id="start-week", version=created["version"],
                           revision=created["revision"], **ASSIGN)
            with ThreadPoolExecutor(max_workers=4) as workers:
                commits = list(workers.map(lambda _: organization.act(app, command, now=NOW), range(8)))
            self.assertEqual(commits, [commits[0]] * 8)
            self.assertEqual(commits[0]["experiment_id"], 1)
            with self.assertRaises(org_store.Conflict):
                organization.act(app, {**command, "request_id": "other"}, now=NOW)
            org_store.init(path, NOW + WEEK)
            page = organization.read(app, "studio", now=NOW + WEEK)
            self.assertEqual(page["signals"]["weekly"]["experiment"]["status"], "due")
            self.assertEqual(page["cases"]["counts"]["open"], 1)
            finish = dict(action="review_experiment", request_id="end-week", version=commits[0]["version"], **REVIEW)
            result = organization.act(app, finish, now=NOW+WEEK)
            self.assertEqual(organization.act(app, finish, now=NOW+WEEK+1), result)
            with self.assertRaises(org_store.Conflict):
                organization.act(app, {**finish, "successful_quickstarts": 1}, now=NOW+WEEK+1)
            with org_store.database(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_experiments").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT enabled FROM org_control").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
                saved = org_weekly.latest(db, NOW+WEEK+1)
                self.assertEqual(saved["status"], "reviewed")
                self.assertIsNone(saved["successful_quickstarts"])
