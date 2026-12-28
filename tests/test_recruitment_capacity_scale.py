"""Current founder recruitment capacity seeks pending rows, not terminal history."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_arrivals, org_recruitment as recruitment
from tests.peer_workspace import peer_workspace
from tests.native_pg_metrics import measure_reads,index_exists


class Capacity(TestCase):
    def test_signed_options_no_read_ddl(self):
        with peer_workspace() as w:
            grant = w.founder.work.placements()["grant"]
            original = recruitment._capacity
            work = []

            def measured(db, *args):
                with measure_reads() as measured_work:
                    answer=original(db,*args)
                self.assertFalse(any(q.lstrip().upper().startswith("CREATE ") for q in measured_work.statements))
                work.append(measured_work.blocks)
                return answer

            def options():
                with patch.object(recruitment, "_capacity", measured):
                    return w.founder.exchange("recruit", dict(action="options", grant=grant))

            def installed(db):
                return index_exists(db,"org_arrival_pending")
            def install(db):
                db.execute("CREATE INDEX org_arrival_pending ON org_arrivals(batch,state,expires) WHERE state IN ('invited','submitted')")

            first = options()
            self.assertEqual(first["pending"], 0)
            with w.db(write=True) as db:
                self.assertTrue(installed(db))
                # These are synthetic retained rows only; no invitation is issued.
                db.executemany("""INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires)
                    VALUES(%s,%s,%s,%s,%s)""", ((w.batch, "left" if i%2 else "declined",
                                            f"closed-{i}", "old", 1) for i in range(12_000)))
                db.executemany("""INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires)
                    VALUES(%s,%s,%s,%s,%s)""", ((w.batch, "invited", f"expired-{i}", "old", w.now-1) for i in range(11_000)))
            with w.db(write=True) as db:
                db.execute("ANALYZE org_arrivals")
            self.assertEqual(options(), first)
            self.assertLessEqual(work[-1], work[0]+20)

            with w.db(write=True) as db:
                founder = db.execute("SELECT id FROM org_arrivals WHERE member='coordinator'").fetchone()[0]
                # The exact current and older grants are only opaque fixture
                # values. Submitted applications count even after expiry.
                rows = [(w.batch, "invited", f"current-{i}", "old", w.now+100) for i in range(80)]
                rows += [(w.batch, "submitted", f"submit-{i}", "old", w.now-1) for i in range(10)]
                rows += [(w.batch, "invited", "boundary", "old", w.now),
                         ("other-batch", "invited", "other", "old", w.now+100)]
                db.executemany("INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires) VALUES(%s,%s,%s,%s,%s)", rows)
                refs = [(f"current-{i}", "old" if i%4==0 else grant) for i in range(0,80,2)]
                refs += [("submit-0", "old")]
                db.executemany("INSERT INTO org_recruitment VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                    ((founder, f"fixture-{i}", "digest", pin, ref, "private", "", w.now)
                     for i,(ref,pin) in enumerate(refs)))
            dense = options()
            self.assertEqual(dense["pending"], 70)  # 60 current invites + 10 submitted.
            self.assertGreater(work[-1],0)
            indexed_work = work[-1]
            with w.db(write=True) as db:
                db.execute("DROP INDEX org_arrival_pending")
            self.assertEqual(options(), dense)
            self.assertGreater(work[-1], indexed_work)
            with w.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertFalse(installed(db))
                self.assertEqual(original(db,w.now,w.batch,grant,dense["active"])["pending"],dense["pending"])
            class Rollback(Exception):
                pass
            with self.assertRaises(Rollback):
                with w.db(write=True) as db:
                    install(db)
                    self.assertTrue(installed(db))
                    raise Rollback()
            with w.db() as db:
                self.assertFalse(installed(db))
            with w.db(write=True) as db:
                install(db)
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
