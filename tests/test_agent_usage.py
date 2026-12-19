"""Private rolling guidance from synthetic receipts only."""
from contextlib import closing
import sqlite3
from unittest import TestCase

from studio import agent_inference as ai, agent_usage as usage
from tests import test_agent_operator_accounts as accounts


NOW = accounts.NOW


class Activity(TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        ai.install(self.db)

    def record(self, request, age=0, *, actor="self", payer="first", sends=1, state="completed",
               inputs=11, outputs=5, cost=1020000, kind="ordinary"):
        self.db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,kind,
            state,dispatches,inputs,outputs,cost,reserve,estimate,objective,text,route)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,875687,554523,'topic-marker','private-answer','route-marker')""",
            (actor, request, payer, NOW-age, NOW, kind, state, sends, inputs, outputs, cost))

    def read(self):
        return usage.snapshot(self.db, "self", NOW)

    def prompt(self):
        return usage.feedback(self.db, "self", NOW)[0]

    def test_windows_by_start_including_revoked_payers_but_no_other_agent(self):
        self.record("old", 86400)
        self.record("day", 86399, payer="retired")
        self.record("just-day", 3600, kind="sandbox", state="failed", inputs=0, outputs=0, cost=0)
        self.record("hour", 3599, sends=2, cost=7)
        self.record("current", cost=0, inputs=9)
        self.record("future", -1)
        self.record("other", actor="elsewhere", sends=2, inputs=9999, cost=9999)
        self.assertEqual(self.read(), dict(
            hour=dict(requests=2, dispatches=3, retries=1, pending=0, input_tokens=20, output_tokens=10,
                      missing_tokens=0, known_micros=7, missing_prices=0),
            day=dict(requests=4, dispatches=5, retries=1, pending=0, input_tokens=31, output_tokens=15,
                     missing_tokens=0, known_micros=1020007, missing_prices=0)))
        text = self.prompt()
        self.assertIn("2 requests (3 attempts)", text)
        self.assertIn("$0.000007", text)
        self.assertIn("$1.020007", text)
        for item in ("retired", "route-marker", "private-answer", "topic-marker", "self", "9999", "first"):
            self.assertNotIn(item, text)

    def test_unknown_incomplete_and_zero_are_distinct(self):
        self.assertIn("0 requests", self.prompt())
        self.record("unknown", state="unknown", inputs=None, outputs=None, cost=None)
        self.assertIsNone(self.read()["day"]["known_micros"])
        self.assertIn("cost unknown", self.prompt())
        self.assertNotIn("$", self.prompt())
        self.record("live", kind="live", inputs=None, outputs=None, cost=None)
        self.record("partial", cost=0, inputs=10, outputs=None)
        row = self.read()["hour"]
        self.assertEqual(row["missing_tokens"], 3)
        self.assertEqual(row["input_tokens"], 10)
        self.assertIsNone(row["output_tokens"])
        self.assertEqual((row["pending"], row["missing_prices"], row["known_micros"]), (1, 2, 0))
        text = self.prompt()
        self.assertIn("incomplete", text)
        self.assertIn("1 unresolved", text)
        self.assertIn("$0 known + 2 unpriced", text)
        self.assertNotIn("875687", text)
        self.assertNotIn("554523", text)

    def test_reconciliation_updates_original_window_without_creating_an_attempt(self):
        self.record("late", 7500, state="unknown", cost=None, inputs=None, outputs=None)
        self.db.execute("UPDATE agent_model_runs SET usage_ref='personal:one', tools='[]'")
        self.assertEqual(self.read()["day"]["pending"], 1)
        for _ in range(2):
            ai.reconcile(self.db, "self", "late", now=NOW, evidence="confirmed", spent_micros=41,
                         inputs=7, outputs=2)
            self.assertEqual(self.read()["hour"]["requests"], 0)
            day = self.read()["day"]
            self.assertEqual((day["requests"], day["pending"], day["known_micros"]), (1, 0, 41))
            self.assertEqual((day["input_tokens"], day["output_tokens"]), (7, 2))

    def test_exact_totals_above_sqlite_integer_limit(self):
        high = 2**53 - 1
        for i in range(1025):
            self.record(str(i), inputs=high, outputs=high-2, cost=high-3)
        row = self.read()["hour"]
        self.assertEqual(row["input_tokens"], 1025*high)
        self.assertEqual(row["output_tokens"], 1025*(high-2))
        self.assertEqual(row["known_micros"], 1025*(high-3))

    def test_seeks_only_recent_ranges_on_new_and_pre_account_images(self):
        self.db.executemany("""INSERT INTO agent_model_runs(actor,payer,request_id,started,state,cost)
                            VALUES('self',?,?,1,'completed',1)""",
                            ((str(i % 3), str(i)) for i in range(12000)))
        self.record("a", payer="second")
        self.record("b", payer="first")
        for old in (False, True):
            if old:
                self.db.execute("DROP INDEX agent_model_usage")
                self.db.execute("ALTER TABLE agent_model_runs DROP COLUMN dispatches")
                prior = self.db.serialize()
                self.assertEqual(self.read()["day"]["known_micros"], 2040000)
                self.assertEqual(self.db.serialize(), prior)
                self.assertIn("$2.04", self.prompt())
                self.assertIn("agent_model_usage", {r[1] for r in self.db.execute("PRAGMA index_list(agent_model_runs)")})
            self.db.execute("PRAGMA query_only=ON")
            self.db.set_progress_handler(lambda: 1, 5000)
            try:
                day = self.read()["day"]
                self.assertEqual((day["dispatches"], day["known_micros"]), (2, 2040000))
            finally:
                self.db.set_progress_handler(None, 0)
                self.db.execute("PRAGMA query_only=OFF")

    def test_confirmed_retry_replay_and_held_request(self):
        f = accounts.Accounts()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.f.grant(f.a, calls=2)
        f.client.getresponse.side_effect = [accounts.reply(accounts.BUSY, 503), accounts.success()]
        result = f.send()
        self.assertEqual(f.send(), result)
        self.assertEqual(f.send("other")["state"], "held")
        with f.a.store() as db:
            row = usage.snapshot(db, f.a.actor, NOW)["hour"]
            self.assertEqual((row["requests"], row["dispatches"], row["retries"]), (1, 2, 1))
            self.assertEqual((row["input_tokens"], row["output_tokens"], row["known_micros"]), (21, 5, 7))
            f.clean(usage.feedback(db, f.a.actor, NOW))
        self.assertEqual(f.client.request.call_count, 2)
