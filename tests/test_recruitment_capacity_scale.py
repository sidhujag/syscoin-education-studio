"""Current founder recruitment capacity seeks pending rows, not terminal history."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_arrivals, org_recruitment as recruitment
from tests.peer_workspace import peer_workspace


class Capacity:
    def test_signed_options_and_writer_migration(self):
        with peer_workspace(postgres=self.postgres) as w:
            grant = w.founder.work.placements()["grant"]
            original = recruitment._capacity
            work = []

            def measured(db, *args):
                ticks, changes = [], []
                db.set_trace_callback(lambda sql: changes.append(sql) if sql.startswith("CREATE") else None)
                db.set_progress_handler(lambda: ticks.append(1), 100)
                try:
                    answer = original(db, *args)
                finally:
                    db.set_trace_callback(None)
                    db.set_progress_handler(None, 0)
                self.assertFalse(changes)
                work.append(len(ticks))
                return answer

            def options():
                with patch.object(recruitment, "_capacity", measured):
                    return w.founder.exchange("recruit", dict(action="options", grant=grant))

            def installed(db):
                return bool(db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
                    AND name='org_arrival_pending'""").fetchone())

            def install(db):
                changes = []
                db.set_trace_callback(lambda q: changes.append(q) if q.startswith("CREATE INDEX org_arrival_pending") else None)
                try:
                    org_arrivals.install(db)
                finally:
                    db.set_trace_callback(None)
                return len(changes)

            first = options()
            self.assertEqual(first["pending"], 0)
            with w.db(write=True) as db:
                self.assertTrue(installed(db))
                self.assertEqual(install(db), 0)
                # These are synthetic retained rows only; no invitation is issued.
                db.executemany("""INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires)
                    VALUES(?,?,?,?,?)""", ((w.batch, "left" if i%2 else "declined",
                                            f"closed-{i}", "old", 1) for i in range(12_000)))
                db.executemany("""INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires)
                    VALUES(?,?,?,?,?)""", ((w.batch, "invited", f"expired-{i}", "old", w.now-1) for i in range(11_000)))
            self.assertEqual(options(), first)
            self.assertLessEqual(work[-1], work[0]+5)

            with w.db(write=True) as db:
                recruitment._install(db)
                founder = db.execute("SELECT id FROM org_arrivals WHERE member='coordinator'").fetchone()[0]
                # The exact current and older grants are only opaque fixture
                # values. Submitted applications count even after expiry.
                rows = [(w.batch, "invited", f"current-{i}", "old", w.now+100) for i in range(80)]
                rows += [(w.batch, "submitted", f"submit-{i}", "old", w.now-1) for i in range(10)]
                rows += [(w.batch, "invited", "boundary", "old", w.now),
                         ("other-batch", "invited", "other", "old", w.now+100)]
                db.executemany("INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires) VALUES(?,?,?,?,?)", rows)
                refs = [(f"current-{i}", "old" if i%4==0 else grant) for i in range(0,80,2)]
                refs += [("submit-0", "old")]
                db.executemany("INSERT INTO org_recruitment VALUES(?,?,?,?,?,?,?,?)",
                    ((founder, f"fixture-{i}", "digest", pin, ref, "private", "", w.now)
                     for i,(ref,pin) in enumerate(refs)))
            dense = options()
            self.assertEqual(dense["pending"], 70)  # 60 current invites + 10 submitted.
            self.assertLess(work[-1], 50)
            indexed_work = work[-1]
            with w.db(write=True) as db:
                db.execute("DROP INDEX org_arrival_pending")
            self.assertEqual(options(), dense)
            self.assertGreater(work[-1], indexed_work*20)
            with w.db() as db:
                db.execute("PRAGMA query_only=ON")
                self.assertFalse(installed(db))
                self.assertEqual(original(db,w.now,w.batch,grant,dense["active"])["pending"],dense["pending"])
            class Rollback(Exception):
                pass
            with self.assertRaises(Rollback):
                with w.db(write=True) as db:
                    self.assertEqual(install(db), 1)
                    self.assertTrue(installed(db))
                    raise Rollback()
            with w.db() as db:
                self.assertFalse(installed(db))
            with w.db(write=True) as db:
                self.assertEqual(install(db), 1)
            with w.db(write=True) as db:
                self.assertEqual(install(db), 0)
            self.assertEqual(options(), dense)
            w.now += 100
            expired = options()
            self.assertEqual(expired["pending"], 10)
            with w.db(write=True) as db:
                db.execute("DROP INDEX org_arrival_pending")
            self.assertEqual(options(), expired)
            # Read-only options and index migration do not create invitations,
            # usage, or work. The fixture provider is never contacted.
            with w.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_recruitment").fetchone()[0], 41)
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            w.service.swarm.org_api_request.assert_not_called()


class SQLiteCapacity(Capacity, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL")
class PostgresCapacity(Capacity, TestCase):
    postgres = True
