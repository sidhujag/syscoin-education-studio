"""Read only the task logs already authorized by the current signed Work board."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peers, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_tasks as fixture
from tests.native_pg_metrics import measure_reads, index_exists, advance_fixture_identity
from tests.test_peer_records import need, recipe, records


class TaskLogScale(TestCase):
    def exercise(self):
        f=setup_fixture(self,fixture.Tasks())
        public=f.key
        f.act(f.dan,"volunteer")
        f.act(f.dan,"update",body="Public progress.")
        f.post(f.dan,recipe(public))
        f.act(f.cam,"changes",f.dan,body="Public correction.")
        f.act(f.dan,"update",body="Rechecked the public result.")
        hidden=f.key=f.post(f.bob,need(audience="team"))
        f.act(f.ada,"offer",f.bob,body="Private branch details.")
        f.act(f.bob,"accept")
        update=f.act(f.bob,"update",body="Prior private progress.")["id"]
        f.key=public

        def measured(call):
            with measure_reads() as work:
                result=call()
            return result,work.blocks

        outsider,small=measured(f.dan.sync)
        self.assertNotIn(hidden,records(outsider))
        grant=outsider["grant"]
        def denied():
            with self.assertRaises(ValueError):
                f.dan.task_history(hidden,grant=grant)
        _,denied_small=measured(denied)
        public_history=f.dan.task_history(public,grant=grant)
        self.assertIn("changes",[row["step"] for row in public_history["events"]])
        self.assertEqual(public_history["task"],records(outsider)[public]["task"])

        with f.p.db() as db:
            # Retain the exact shape of genuinely signed private progress;
            # this is not a new opportunity or a new recipient permission.
            sample=dict(db.execute("SELECT * FROM org_peer_task_events WHERE id=%s",(update,)).fetchone())
            fields=list(sample)
            tail=db.execute("SELECT max(id) FROM org_peer_task_events").fetchone()[0]
            db.executemany(f"INSERT INTO org_peer_task_events({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           (tuple(tail+i+1 if key=="id" else sample[key] for key in fields) for i in range(12000)))
            advance_fixture_identity(db,"org_peer_task_events")
            db.execute("ANALYZE org_peer_entries, org_peer_task_events")
        current,large=measured(f.dan.sync)
        self.assertEqual(current,outsider)
        self.assertLessEqual(large,small+40)
        _,denied_large=measured(denied)
        self.assertLessEqual(denied_large,denied_small+40)
        self.assertEqual(f.dan.task_history(public,grant=grant),public_history)
        bob=f.bob.sync()
        private=f.bob.task_history(hidden,grant=bob["grant"])
        self.assertEqual(private["events"][0]["id"],tail+12000)
        self.assertEqual(private["task"],records(bob)[hidden]["task"])
        self.assertTrue(records(f.aster.sync())[hidden]["oversight"])

        # More roots than a positional SQL IN list can portably bind, without
        # granting the outsider access to any of the other team's updates.
        with f.p.db() as db:
            sample=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(public,)).fetchone())
            fields=list(sample)
            base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            db.executemany(f"INSERT INTO org_peer_entries({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           (tuple(dict(sample,id=base+i+1,state="closed")[key] for key in fields) for i in range(1201)))
            advance_fixture_identity(db,"org_peer_entries")

        def snapshots():
            page=f.dan.sync()
            with store.database(f.p.path) as db:
                owner=org_peers.owner(db,f.p.now)
            return (page,f.dan.sync(before=page["before"]),owner,f.bob.sync(),f.aster.sync(),
                    f.dan.task_history(public,grant=grant),f.bob.task_history(hidden,grant=bob["grant"]))
        expected=snapshots()
        self.assertGreater(expected[0]["before"],0)
        with f.p.db() as db:
            db.execute("DROP INDEX org_peer_task")
        self.assertEqual(snapshots(),expected)
        with store.database(f.p.path) as db:
            self.assertFalse(index_exists(db,"org_peer_task"))

    def test_signed_board_seeks_visible_task_logs(self):
        self.exercise()
