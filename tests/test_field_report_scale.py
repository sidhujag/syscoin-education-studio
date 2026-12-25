"""Signed chronological lessons should seek active reports, not withdrawn history."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_field_reports as reports, org_store as store
from studio.agent_resources import Client
from tests import test_peer_tasks as fixture
from tests.test_agent_lessons import PURPOSE, TEXT, TITLE


class FieldReportChronology(TestCase):
    def exercise(self, postgres=False):
        f=fixture.Tasks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        author=Client(f.bob.agent,p.exchange)
        viewer=Client(f.dan.agent,p.exchange)
        approved=author.catalog()
        grant=viewer.catalog()["resources"]["knowledge"]

        def publish(operation, body):
            return author.lesson(TITLE,body,operation=operation,grant=approved["grant"],
                                 knowledge=approved["resources"]["knowledge"])

        def page(operation, query="", before=0):
            return viewer.lessons(query,grant=grant,purpose=PURPOSE,operation=operation,before=before)

        def check(receipt,*,seek=False):
            work=[]
            queries=[]
            database=store.database
            @contextmanager
            def counted(path,write=False):
                with database(path,write=write) as db:
                    db.set_progress_handler(lambda:work.append(1) or 0,100)
                    db.set_trace_callback(queries.append)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
                        db.set_trace_callback(None)
            with patch.object(store,"database",counted):
                result=viewer.resource(dict(action="guide_check",reference=receipt["reference"]))
            self.assertEqual(result,dict(cards=receipt["cards"]))
            self.assertEqual(any("INDEXED BY org_report_active" in query for query in queries),seek)
            return len(work)

        def indexed(db):
            return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_report_active'").fetchone())

        self.assertEqual(page("empty")["cards"],[])
        with store.database(p.path) as db:
            self.assertFalse(indexed(db))
        retained=[publish(f"report-{i}",f"{TEXT} Run {i}.")["id"] for i in range(16)]
        sparse=publish("sparse-report","An independent quasar measurement.")["id"]
        sparse2=publish("sparse-second","An independent telescope measurement.")["id"]
        retired=publish("old-report",TEXT+" Earlier attempt.")["id"]
        author.withdraw(retired,grant=approved["grant"],operation="old-withdrawal")
        with p.db() as db:
            db.execute("DROP INDEX IF EXISTS org_report_active")  # A restored older workspace.
            # A mixed mature ledger: older active reports and a newer withdrawn
            # suffix. Preserve row/term shapes of the genuine signed reports.
            for source,withdrawn in ((retained[0],False),(retired,True)):
                entry=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(source,)).fetchone())
                report=dict(db.execute("SELECT * FROM org_field_reports WHERE id=?",(source,)).fetchone())
                ec,rc=list(entry),list(report)
                base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
                keys=range(base+1,base+12001)
                db.executemany(f"INSERT INTO org_peer_entries({','.join(ec)}) VALUES({','.join('?' for _ in ec)})",
                    (tuple(dict(entry,id=key,state="withdrawn" if withdrawn else "active")[c] for c in ec) for key in keys))
                db.executemany(f"INSERT INTO org_field_reports({','.join(rc)}) VALUES({','.join('?' for _ in rc)})",
                    (tuple(dict(report,id=key,title=f"Compiler check {key}",body=f"{TEXT} Run {key}.",
                                withdrawn=p.now if withdrawn else None)[c] for c in rc) for key in keys))
                for key in keys:
                    reports._index(db,key,report["topic"],f"Compiler check {key}",f"{TEXT} Run {key}.")
            db.execute("ANALYZE")
            boundary=db.execute("SELECT max(id)+1 FROM org_field_reports").fetchone()[0]

        current=page("current")
        exact=page("older-fixed",before=boundary)
        lexical=page("older-lexical","Compiler Graphviz",before=boundary)
        sparse_page=page("sparse-lexical","quasar telescope",before=boundary)
        self.assertEqual([c["id"] for c in sparse_page["cards"]],[sparse2,sparse])
        latest_lexical=page("latest-lexical","Compiler Graphviz")
        self.assertEqual(latest_lexical["cards"],lexical["cards"])
        self.assertEqual(current["cards"],exact["cards"])
        self.assertEqual(len(exact["cards"]),12)
        before=check(exact)
        self.assertGreater(before,300)
        legacy_lexical=check(lexical)
        self.assertLess(legacy_lexical,2000)
        self.assertLess(check(sparse_page),300)
        with store.database(p.path) as db:
            self.assertFalse(indexed(db))
            count=db.execute("SELECT count(*) FROM org_field_reports").fetchone()[0]

        with patch.object(reports,"_index",side_effect=RuntimeError("Rollback report")), \
                self.assertRaisesRegex(RuntimeError,"Rollback report"):
            publish("migration",TEXT+" New verified run.")
        with store.database(p.path) as db:
            self.assertFalse(indexed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_field_reports").fetchone()[0],count)
        fresh=publish("migration",TEXT+" New verified run.")
        self.assertEqual(fresh["state"],"active")
        self.assertGreaterEqual(fresh["id"],boundary)
        self.assertLess(check(exact,seek=True),before//2)
        with p.db() as db:
            db.execute("ANALYZE")
        self.assertLess(check(exact,seek=True),before//2)
        with store.database(p.path) as db:
            self.assertTrue(indexed(db))
        self.assertLess(check(lexical,seek=True),300)
        self.assertLess(check(sparse_page,seek=True),300)
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=latest_lexical["reference"])),{"current":False})
        mixed=page("mixed-current","quasar verified")
        self.assertEqual([c["id"] for c in mixed["cards"]],[fresh["id"],sparse])
        self.assertLess(check(mixed,seek=True),300)
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=current["reference"])),{"current":False})
        self.assertEqual(page("after-migration")["cards"][0]["id"],fresh["id"])
        with self.assertRaises(ValueError):
            viewer.withdraw(fresh["id"],grant=viewer.catalog()["grant"],operation="not-author")
        author.withdraw(fresh["id"],grant=approved["grant"],operation="retire-fresh")
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=mixed["reference"])),{"current":False})
        self.assertEqual([c["id"] for c in page("mixed-after","quasar verified")["cards"]],[sparse])
        self.assertEqual(page("after-withdrawal")["cards"],current["cards"])

    def test_signed_chronology_seeks_active_reports(self):
        self.exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_signed_chronology_seeks_active_reports_postgres(self):
        self.exercise(postgres=True)
