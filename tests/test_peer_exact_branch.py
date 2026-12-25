"""Exact signed contribution reads must remain scoped to their own task."""
from contextlib import contextmanager
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peers, org_store as store
from studio.agent_store import digest
from tests.test_peer_records import evidence, recipe, records
from tests.test_agent_peer_tools import echo


class ExactBranch(TestCase):
    def fixture(self,postgres=False):
        from tests.test_peer_tasks import Tasks
        t=Tasks()
        self.addCleanup(t.doCleanups)
        t.setUp()
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=t.p.path.read_bytes()):
                t.p.path=t.p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        return t

    def check(self,postgres=False):
        t=self.fixture(postgres)
        ref=t.post(t.dan,recipe(t.key))
        t.post(t.bob,evidence(ref,"fail","Synthetic contrary evidence"))
        pending=t.post(t.dan,dict(recipe(t.key),format="tool",artifact=echo()))
        bob_page=t.bob.sync()
        bob=bob_page["grant"]
        cam=t.cam.sync()
        card=records(cam)[pending]
        def fetch():
            return t.bob.fetch(ref,grant=bob)
        def inspect():
            return t.cam.review_source(card,grant=cam["grant"])
        self.assertTrue(fetch()["record"]["contested"])
        self.assertEqual(inspect()["artifact"],echo())

        def measured(read):
            work=[]
            database=store.database
            @contextmanager
            def count_work(path,write=False):
                with database(path,write=write) as db:
                    db.set_progress_handler(lambda:work.append(1) or 0,100)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
            with patch.object(store,"database",count_work):
                value=read()
            return value,len(work)
        reads=(fetch,inspect)
        before=[measured(read) for read in reads]
        t.archive_tasks()
        for (expected,small),read in zip(before,reads):
            actual,large=measured(read)
            self.assertEqual(actual,expected)
            self.assertLessEqual(large,small+40)
        with t.p.db() as db:
            db.execute("DROP INDEX org_peer_references")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        # Pure historical read on a legacy image preserves the same output
        # without creating an optional index. The signed receiver has its
        # own ordinary existing writer/installation contract.
        with store.database(t.p.path) as db:
            first=org_peers._current(db,bob_page["actor"],t.p.now)
            reviewer=org_peers._current(db,cam["actor"],t.p.now)
            self.assertEqual(org_peers._contribution_board(first,ref).fetch(ref),before[0][0])
            self.assertEqual(org_peers.methods.inspect(org_peers._contribution_board(reviewer,pending),
                                                      pending,digest(card["review"])),before[1][0])
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)

    def test_exact_fetch_and_review_do_not_project_unrelated_goal_archive(self):
        self.check()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_exact_fetch_and_review_do_not_project_unrelated_goal_archive_postgres(self):
        self.check(postgres=True)
