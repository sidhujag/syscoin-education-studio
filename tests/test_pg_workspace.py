"""Exercise the workspace on disposable loopback Postgres. No provider requests."""

import os
from pathlib import Path
from unittest import TestCase, skipUnless

from studio import org_store, pg_workspace
from tests import seeded_roster


SOURCES = Path(__file__).resolve().parents[1] / "sources"


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set STUDIO_TEST_PG_URL to a disposable Postgres database")
class PostgresWorkspaceTest(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool(shared=True))

    def workspace(self, *, separate=False):
        pool = self.pool
        if separate:
            from studio.pg_store import Pool
            with pool.connection() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
            pool = Pool(pool.fixture_dsn, schema=schema, shared=True)
            self.addCleanup(pool.close)
        return pg_workspace.Workspace(pool, SOURCES)

    def snapshot(self):
        with self.pool.connection() as pg:
            head = pg.execute("SELECT revision,nblocks,digest FROM studio_workspace WHERE id=1").fetchone()
            blocks = pg.execute("SELECT ordinal,revision,payload FROM studio_block ORDER BY ordinal").fetchall()
            return head, blocks

    @seeded_roster.workspace()
    def test_existing_member_starts_regular_work_without_relabelling_history(self):
        from studio import org_store
        actor="africa-workshops"
        with self.workspace().org_database(write=True) as db:
            for trigger in ("mark_simulated_event","mark_simulated_work"):
                db.execute("DROP TRIGGER "+trigger)
            for table in ("org_simulated_events","org_simulated_work","org_reading"):
                db.execute("DROP TABLE "+table)
            old=org_store.event(db,123,actor,"handoff","Prior reading","Keep this old sample.")
        with self.pool.connection() as pg:
            pg.execute("UPDATE studio_workspace SET format=2")
        with self.workspace(separate=True).org_database(write=True) as db:
            self.assertIsNone(org_store.member(db,actor)["reading_project"])
            new=org_store.event(db,456,actor,"handoff","New work","Return to the community.")
        prior=self.snapshot()
        with self.workspace(separate=True).org_database() as db:
            items=[tuple(r) for r in db.execute("""SELECT id,body,id IN (SELECT id FROM org_simulated_events)
                    FROM org_events WHERE member_id=? ORDER BY id""",(actor,))]
            self.assertEqual(items,[(old,"Keep this old sample.",1),(new,"Return to the community.",0)])
        self.assertEqual(prior,self.snapshot())
