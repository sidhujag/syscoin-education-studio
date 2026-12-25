"""Owner Work order uses an optional writer-installed index without changing visibility."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_coordination, org_projects, org_store as store, org_work
from tests import historical_hosted_receipts as archived, independent_fixtures, test_org_project_visibility
from tests.test_event_replay_scale import instruction_count


INDEX = "org_project_owner_order"


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (INDEX,)).fetchone())


class OwnerProjectOrder(TestCase):
    def legacy(self):
        case = test_org_project_visibility.ProjectVisibility()
        self.addCleanup(case.doCleanups)
        case.setUp()
        f = case.f
        with store.database(f.path, write=True) as db:
            for i in range(1, 123):
                case.assign(db, i)
            private = archived.brief(db, f.now, dict(track="engineering",
                title="Unpublished instructions", body="Private input."))["project_id"]
            db.execute("INSERT INTO org_brief_links(family,ref,project_id) VALUES('update',122,?)", (private,))
            org_coordination.owner_review(db, f.now + 1, dict(project_id=private,
                revision=org_coordination.brief(db, private)["revision"], decision="archive"))
            manager = store.member(db, case.manager)
            completed = case.assign(db, 200)
            work = org_work.save(db, f.now, manager, org_work.prepare(dict(kind="brief",
                title="Finished work", body="Synthetic finished evidence.", revision_of=0,
                fixture="", code=""), {}), [])
            org_projects.apply(db, manager, f.now + 1, dict(action="update", id=completed, title="",
                body="Approved completed work.", status="done", lead_id=""), work)
            # The existing rows represent retained ordinary assignments, not newly
            # created model work. Keep enough to expose a full historical sort.
            db.executemany("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,
                status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)""",
                ((case.manager, case.manager, case.lead, f"Earlier work {i}", "Retained assignment.",
                  "done" if i % 2 else "paused", f.now - 86400 - i, f.now - 86400 - i)
                 for i in range(12000)))
            db.execute(f"DROP INDEX IF EXISTS {INDEX}")
        return f, case.manager, completed, private

    def exercise(self, path, cold, snapshot, f, manager, completed, private):
        now = f.now + 10

        def pages(source):
            return [cloud_briefing.read(SimpleNamespace(db_path=source), now, project_page=page)
                    for page in (1, 2, 3)]

        def cost(source, expected_index):
            with store.database(source) as db:
                self.assertEqual(installed(db), expected_index)
                return instruction_count(db, lambda: cloud_briefing._projects(db, now, 1))

        def records(source):
            with store.database(source) as db:
                return [list(map(tuple, db.execute("SELECT * FROM " + table + " ORDER BY id")))
                        for table in ("org_projects", "org_project_updates", "org_events", "org_work")]

        prior = snapshot()
        baseline = pages(cold())
        expected, old = cost(path, False)
        retained = records(path)
        self.assertEqual(snapshot(), prior)
        self.assertTrue(all(private not in {r["id"] for r in page["items"] if r["category"] == "Project"}
                            for page in baseline))
        self.assertTrue(all(page["more_projects"] for page in baseline))

        # The schema edit belongs to the same transaction as the ordinary
        # writer: a failed operation must not publish the index or its work.
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with store.database(path, write=True) as db:
                self.assertTrue(installed(db))
                org_projects.apply(db, store.member(db, manager), now, dict(action="update", id=completed,
                    title="", body="Reopen after failure.", status="blocked", lead_id=""))
                raise RuntimeError("abort")
        self.assertEqual(snapshot(), prior)
        self.assertEqual(cost(cold(), False)[0], expected)

        with store.database(path, write=True) as db:
            self.assertTrue(installed(db))
        current = snapshot()
        actual, new = cost(cold(), True)
        self.assertEqual(actual, expected)
        self.assertEqual(records(cold()), retained)
        self.assertEqual(pages(cold()), baseline)
        # Instruction work, rather than wall time, catches restoration of the
        # unbounded historical sort. Leave a wide margin for SQLite versions.
        self.assertLess(new * 2, old)
        with store.database(path, write=True) as db:
            self.assertTrue(installed(db))
        self.assertEqual(snapshot(), current)

        with store.database(path, write=True) as db:
            org_projects.apply(db, store.member(db, manager), now, dict(action="update", id=completed,
                title="", body="Reopen the original completed work.", status="blocked", lead_id=""))
        updated = pages(cold())
        first = [r for r in updated[0]["items"] if r["category"] == "Project"][0]
        self.assertEqual((first["id"], first["status"]), (completed, "blocked"))
        with store.database(path, write=True) as db:
            db.execute(f"DROP INDEX {INDEX}")
        self.assertEqual(pages(cold()), updated)
        self.assertEqual(cost(cold(), False)[0][0][0]["id"], completed)
        # Read fallback can still run after an intentional downgrade.
        with store.database(path, write=True) as db:
            self.assertTrue(installed(db))
        self.assertEqual(pages(cold()), updated)

    def test_fresh_workspace_has_the_owner_order_index(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(store.init(":memory:"))
            self.assertTrue(installed(db))

    def test_legacy_file_reads_and_writer_migration(self):
        f, manager, completed, private = self.legacy()
        self.exercise(f.path, lambda: f.path, f.path.read_bytes, f, manager, completed, private)

    def test_legacy_block_reads_and_writer_migration(self):
        f, manager, completed, private = self.legacy()
        with store.database(f.path) as db:
            pool = independent_fixtures._Pool(db.serialize())
        self.addCleanup(pool.db.close)
        path = independent_fixtures._Workspace(pool)
        cold = lambda: independent_fixtures._Workspace(pool)
        # The block adapter exercises production workspace persistence;
        # PostgreSQL notification transport itself is not under test.
        self.enterContext(patch("studio.cloud_updates.publish", return_value=None))

        def snapshot():
            return (tuple(pool.db.execute("SELECT revision,nblocks,digest FROM studio_workspace").fetchone()),
                    tuple(pool.db.execute("SELECT ordinal,revision,payload FROM studio_block ORDER BY ordinal")))

        self.exercise(path, cold, snapshot, f, manager, completed, private)
