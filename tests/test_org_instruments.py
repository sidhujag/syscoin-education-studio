"""Replays use only temporary snapshots and the bounded local lab."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import codex_runner, operations as ops, org_lab, org_observations, organization
from studio import org_store as store, org_work as work
from studio.org_instruments import replay


NOW = 1_798_000_000
TURNS = "return sum(row['turns'] for row in data['items'])"
CHART = """rows = data['items']
return {'labels': [r['name'] for r in rows], 'values': [r['turns'] for r in rows], 'unit': 'turns'}"""
HEADS = """rows = [r for r in data['items'] if r['id']=='zksys_rpc']
return [r['head'] for r in rows[0]['history']]"""


class EngineeringReplay(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_MONITOR": "1"}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline test")))
        for obj, name in ((codex_runner, "request"), (ops, "_request"), (ops, "_operator"),
                          (org_observations, "testnet")):
            self.enterContext(patch.object(obj, name, side_effect=AssertionError("No external or operator read")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "replay #1.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path)
        store.init(self.path, NOW - 3600)
        ops.init(self.path)

    def save(self, code=TURNS, *, kind="program", reader="activity", author="rpc", previous=0, ok=True):
        spec = dict(kind=kind, code=code, title="Excluded old title", body="Excluded old claim",
                    fixture="", revision_of=previous)
        historic = {"items": [{"id": "zksys_rpc", "history": [{"head": 9876}], "name": "Excluded",
                               "turns": 9876}], "observed_at": NOW-3600}
        tested = work.prepare(spec, historic)
        self.assertIs(tested["ok"], ok, tested)
        with store.database(self.path, write=True) as db:
            return work.save(db, NOW-3500, store.member(db, author), tested,
                             [{"title": "Excluded", "url": "https://excluded.invalid/"}], reader)

    def sample(self, key, at, head=123, status="healthy"):
        with store.database(self.path, write=True) as db:
            db.execute("""INSERT INTO operations_samples(check_id, at, observed_at, status, detail, head)
                       VALUES (?, ?, ?, ?, 'Excluded raw detail', ?)""", (key, at, at, status, head))

    def check(self, key, when=NOW):
        before = self.path.read_bytes()
        result = replay(self.swarm, key, when)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(set(result), {"work_id", "version", "observed_at", "reading_at", "title", "body",
                                       "sources", "ok", "output", "chart"})
        self.assertEqual((result["work_id"], result["observed_at"]), (key, when))
        self.assertIs(type(result["ok"]), bool)
        self.assertIsInstance(result["output"], str)
        self.assertLessEqual(len(result["output"]), 3000)
        for old in ("Excluded", "excluded.invalid", "9876"):
            self.assertNotIn(old, json.dumps(result))
        return result

    def test_staff_activity_uses_current_own_work_without_saving_or_marking_mail_read(self):
        key = self.save()
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_minds SET turns=50")
            db.execute("UPDATE org_minds SET turns=7 WHERE id='rpc'")
            store.event(db, NOW-1, "owner", "message", "Excluded message", peer="rpc", notify=True)
        result = self.check(key)
        self.assertEqual((result["ok"], result["version"], result["reading_at"]), (True, 1, NOW))
        self.assertEqual(json.loads(result["output"]), 7)
        self.assertIsNone(result["chart"])
        self.assertEqual(result["sources"], [])
        self.assertIn("Agent work only", result["body"])
        self.assertIn("Author only · completed turns 7 · unread items 1", result["body"])
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_minds SET turns=9 WHERE id='rpc'")
        self.assertEqual(self.check(key, NOW+10)["output"], "9")

    def test_manager_chart_uses_active_direct_team_only_and_validates_shape(self):
        key = self.save(CHART, kind="chart", author="engineering-team")
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_minds SET turns=5 WHERE id='rpc'")
            db.execute("UPDATE org_members SET active=0, retired_at=? WHERE id='operations'", (NOW-2,))
            rows = db.execute("""SELECT m.name, b.turns FROM org_members m JOIN org_minds b ON b.id=m.id
                              WHERE active AND (m.id='engineering-team' OR parent_id='engineering-team')
                              ORDER BY m.name""").fetchall()
        result = self.check(key)
        self.assertTrue(result["ok"], result)
        self.assertIn("Author and active direct reports", result["body"])
        self.assertEqual(result["chart"], {"labels": [r[0] for r in rows], "values": [r[1] for r in rows],
                                            "type": "bars", "unit": "turns"})

    def test_rpc_preserves_partial_sample_times_and_history_without_operator_data(self):
        key = self.save(HEADS, reader="rpc")
        self.sample("zksys_rpc", NOW-500, 101)
        self.sample("zksys_rpc", NOW-63, 102)
        self.sample("tanenbaum_rpc", NOW-15, 203)
        self.sample("sequencer", NOW, 9876, "warning")
        with patch.object(org_lab, "run", wraps=org_lab.run) as run:
            result = self.check(key)
        self.assertTrue(result["ok"], result)
        self.assertEqual(json.loads(result["output"]), [101, 102])
        self.assertEqual(result["reading_at"], NOW-63)
        self.assertIn("2 of ", result["body"])
        for at in (NOW-63, NOW-15):
            self.assertIn(datetime.fromtimestamp(at, timezone.utc).strftime("%H:%M:%S UTC"), result["body"])
        self.assertTrue(result["sources"])
        payload = run.call_args.args[1]
        self.assertFalse(set(ops.OPERATOR) & {item["id"] for item in payload["items"]})
        self.assertNotIn("Excluded", json.dumps(payload))
        self.assertEqual(payload["observed_at"], NOW)

    def test_empty_disabled_stale_future_and_mixed_age_reads_skip_calculation(self):
        key = self.save(HEADS, reader="rpc")
        self.sample("validators", NOW)
        with patch.object(org_lab, "run", side_effect=AssertionError("Undated inputs cannot run")):
            self.assertIsNone(self.check(key)["reading_at"])
            old = NOW-ops.STALE_AFTER-1
            self.sample("zksys_rpc", old)
            expired = self.check(key)
            self.assertEqual((expired["reading_at"], expired["ok"], expired["chart"]), (old, False, None))
            self.sample("tanenbaum_rpc", NOW)
            mixed = self.check(key)
            self.assertEqual(mixed["reading_at"], old)
            self.assertIn("out of date", mixed["output"])
            self.sample("zksys_rpc", NOW+1)
            future = self.check(key)
            self.assertFalse(future["ok"])
            self.assertEqual(future["reading_at"], NOW)  # The valid Tanenbaum sample survives.
            self.assertIn("no valid time", future["output"])
            with patch.dict(os.environ, {"STUDIO_MONITOR": "0"}):
                self.assertIsNone(self.check(key)["reading_at"])

    def test_full_history_via_owner_read_uses_actual_check_time_and_reports_unavailable_readings(self):
        key = self.save(HEADS, reader="rpc")
        with store.database(self.path, write=True) as db:
            for step in range(ops.HISTORY):
                at = NOW - (ops.HISTORY - step - 1) * ops.INTERVAL
                db.executemany("""INSERT INTO operations_samples(check_id, at, observed_at, status, detail, head)
                               VALUES (?, ?, ?, ?, 'Excluded', ?)""",
                               [(name, at, at-7, "healthy" if name == "zksys_rpc" else "unavailable",
                                 100+step if name == "zksys_rpc" else None) for name in ops.CHECKS])
        result = organization.read(self.swarm, "replay", {"work_id": str(key)}, now=NOW)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reading_at"], NOW-7)
        self.assertIn("unavailable", result["body"])
        self.assertEqual(json.loads(result["output"]), list(range(100, 100+ops.HISTORY)))
        for invalid in ({}, {"work_id": " 1"}, {"work_id": "0"}, {"work_id": "1.0"}):
            with self.assertRaises(ValueError):
                organization.read(self.swarm, "replay", invalid, now=NOW)

    def test_failed_calculation_or_invalid_chart_does_not_restore_previous_output(self):
        for kind, code in (("program", "return 100 / data['items'][0]['turns']"),
                           ("chart", "return {'labels':['x'], 'values':[1] if data['items'][0]['turns'] else []}")):
            with self.subTest(kind=kind):
                result = self.check(self.save(code, kind=kind))
                self.assertFalse(result["ok"])
                self.assertIsNone(result["chart"])
                self.assertTrue(result["output"])

    def test_reject_other_readers_nonengineering_simulated_failed_retired_and_bad_ids_before_reading(self):
        with store.database(self.path) as db:
            simulated = db.execute("SELECT id FROM org_members WHERE sector='community' AND rank='staff' LIMIT 1").fetchone()[0]
        keys = [self.save(reader=reader) for reader in ("", "zksys", "tanenbaum", "library", "upstream")]
        keys += [self.save(author=simulated), self.save(author="marketing"), self.save(kind="brief", ok=None),
                 self.save("return 1/0", ok=False), self.save(author="operations"),
                 0, -1, True, 1.0, "2", 2**63, 1000]
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_members SET active=0, retired_at=? WHERE id='operations'", (NOW,))
        with patch.object(work, "observe", side_effect=AssertionError("Unexpected reader")):
            for key in keys:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    replay(self.swarm, key, NOW)

    def test_revision_pins_exact_work_id_even_when_newest_test_failed(self):
        first = self.save()
        second = self.save("return 42", previous=first)
        with self.assertRaises(store.Conflict):
            replay(self.swarm, first, NOW)
        current = self.check(second)
        self.assertEqual((current["version"], current["output"]), (2, "42"))
        third = self.save("return 1/0", previous=second, ok=False)
        with self.assertRaises(store.Conflict):
            replay(self.swarm, second, NOW)
        with self.assertRaises(ValueError):
            replay(self.swarm, third, NOW)

    def test_concurrent_replay_refused(self):
        key = self.save()
        entered, release = Event(), Event()
        run = org_lab.run

        def wait(source, data):
            entered.set()
            self.assertTrue(release.wait(5))
            return run(source, data)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch.object(org_lab, "run", side_effect=wait) as child:
                future = pool.submit(replay, self.swarm, key, NOW)
                try:
                    self.assertTrue(entered.wait(5))
                    with self.assertRaises(store.Conflict):
                        replay(self.swarm, key, NOW)
                    child.assert_called_once()
                finally:
                    release.set()
            self.assertTrue(future.result(timeout=5)["ok"])

    def test_late_result_discarded_after_revision(self):
        key = self.save()
        original = work.prepare

        def revise(spec, observation):
            tested = original(spec, observation)
            with store.database(self.path, write=True) as db:
                work.save(db, NOW, store.member(db, "rpc"), {**tested, "revision_of": key}, [], "activity")
            return tested

        with patch.object(work, "prepare", side_effect=revise), self.assertRaises(store.Conflict):
            replay(self.swarm, key, NOW)

    def test_concurrent_sample_change_cannot_mix_monitor_cycles_or_return_old_data(self):
        key = self.save(HEADS, reader="rpc")
        self.sample("zksys_rpc", NOW-90, 321)
        observe, run = work.observe, org_lab.run

        def sample_during_read(*args):
            result = observe(*args)
            self.sample("zksys_rpc", NOW-60, 322)
            return result

        def sample_during_calculation(*args):
            self.sample("zksys_rpc", NOW-30, 323)
            return run(*args)

        def unrelated_update(*args):
            with store.database(self.path, write=True) as db:
                db.execute("UPDATE org_minds SET turns=turns+1 WHERE id='marketing'")
            return run(*args)

        with patch.object(work, "observe", side_effect=sample_during_read), \
                patch.object(org_lab, "run", side_effect=AssertionError("Inconsistent data")), \
                self.assertRaises(store.Conflict):
            replay(self.swarm, key, NOW)
        with patch.object(org_lab, "run", side_effect=sample_during_calculation), self.assertRaises(store.Conflict):
            replay(self.swarm, key, NOW)
        with patch.object(org_lab, "run", side_effect=unrelated_update):
            latest = replay(self.swarm, key, NOW)
        self.assertEqual(json.loads(latest["output"]), [321, 322, 323])

    def test_missing_database_is_never_created(self):
        missing = self.path.parent / "missing.db"
        with self.assertRaisesRegex(ValueError, "unavailable"):
            replay(SimpleNamespace(db_path=missing), 1, NOW)
        self.assertFalse(missing.exists())
