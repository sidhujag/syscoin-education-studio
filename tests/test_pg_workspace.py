"""Exercise the native workspace on disposable loopback Postgres. No provider requests."""

import os
from unittest import TestCase, skipUnless

from tests import historical_work_receipts
from studio import org_projects, org_store, pg_workspace
from tests import seeded_roster


NOW = 1_800_000_000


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
        return pg_workspace.Workspace(pool)

    def snapshot(self, actor):
        with self.pool.connection() as pg:
            revision, = pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()
            events = pg.execute("""SELECT id,body,id IN (SELECT id FROM org_simulated_events)
                    FROM org_events WHERE member_id=%s ORDER BY id""", (actor,)).fetchall()
            reading = pg.execute("SELECT project FROM org_reading WHERE member_id=%s", (actor,)).fetchone()
            return revision, events, reading

    @seeded_roster.workspace(now=NOW)
    def test_existing_member_starts_regular_work_without_relabelling_history(self):
        actor = "africa-workshops"
        manager = "community-africa"
        decision = dict(action="create", id=0, title="One reader exercise", body="Read one example.",
                        lead_id=actor, status="active")
        with self.workspace().org_database(write=True) as db:
            project = historical_work_receipts.seed_project_update(db, org_store.member(db, manager), NOW, decision)
            # Explicit retained reader assignment, not a new hosted workflow.
            db.execute("INSERT INTO org_reading(member_id,project) VALUES(%s,%s)", (actor,project))
            old = org_store.event(db, NOW+1, actor, "handoff", "Prior reading", "Keep this old sample.")
        with self.workspace(separate=True).org_database(write=True) as db:
            self.assertEqual(org_store.member(db,actor)["reading_project"], project)
            self.assertTrue(db.execute("SELECT 1 FROM org_simulated_events WHERE id=%s",(old,)).fetchone())
            # Current project lifecycle clears the assignment without changing
            # the immutable classification of the previous reader's history.
            historical_work_receipts.seed_project_update(db, org_store.member(db,manager), NOW+2,
                               dict(decision, action="update", id=project, status="paused"))
            self.assertIsNone(org_store.member(db,actor)["reading_project"])
            new = org_store.event(db, NOW+3, actor, "handoff", "New work", "Return to the community.")
        prior = self.snapshot(actor)
        with self.workspace(separate=True).org_database() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            self.assertIsNone(org_store.member(db,actor)["reading_project"])
            rows = [tuple(r) for r in db.execute("""SELECT id,body,id IN (SELECT id FROM org_simulated_events)
                    FROM org_events WHERE member_id=%s ORDER BY id""",(actor,))]
            self.assertEqual(rows, [(old,"Keep this old sample.",True),
                                    (new,"Return to the community.",False)])
        self.assertEqual(prior,self.snapshot(actor))
