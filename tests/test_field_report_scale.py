"""Signed chronological lessons should seek active reports, not withdrawn history."""
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import org_field_reports as reports, org_store as store
from studio.agent_resources import Client
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_tasks as fixture
from tests.test_agent_lessons import PURPOSE, TEXT, TITLE
from tests.native_pg_metrics import measure_reads,index_exists,advance_fixture_identity
from studio.org_agent_library import title_key


class FieldReportChronology(TestCase):
    def exercise(self):
        f=setup_fixture(self,fixture.Tasks())
        p=f.p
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
            with measure_reads() as work:
                result=viewer.resource(dict(action="guide_check",reference=receipt["reference"]))
            self.assertEqual(result,dict(cards=receipt["cards"]))
            def indexes(plan):
                return {plan["Index Name"]} if "Index Name" in plan else set().union(
                    *(indexes(child) for child in plan.get("Plans",[])))
            if seek:
                self.assertTrue(any("org_report_active" in indexes(plan) for plan in work.plans))
            return work.blocks

        def indexed(db):
            return index_exists(db,"org_report_active")

        self.assertEqual(page("empty")["cards"],[])
        with store.database(p.path) as db:
            self.assertTrue(indexed(db))
        retained=[publish(f"report-{i}",f"{TEXT} Run {i}.")["id"] for i in range(16)]
        sparse=publish("sparse-report","An independent quasar measurement.")["id"]
        sparse2=publish("sparse-second","An independent telescope measurement.")["id"]
        retired=publish("old-report",TEXT+" Earlier attempt.")["id"]
        author.withdraw(retired,grant=approved["grant"],operation="old-withdrawal")
        with p.db() as db:
            db.execute("DROP INDEX org_report_active")  # Deliberate native plan comparison, not migration.
            # A mixed mature ledger: older active reports and a newer withdrawn
            # suffix. Preserve row/term shapes of the genuine signed reports.
            for source,withdrawn in ((retained[0],False),(retired,True)):
                entry=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(source,)).fetchone())
                report=dict(db.execute("SELECT * FROM org_field_reports WHERE id=%s",(source,)).fetchone())
                ec,rc=list(entry),list(report)
                base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
                keys=range(base+1,base+12001)
                db.executemany(f"INSERT INTO org_peer_entries({','.join(ec)}) VALUES({','.join('%s' for _ in ec)})",
                    (tuple(dict(entry,id=key,state="withdrawn" if withdrawn else "active")[c] for c in ec) for key in keys))
                db.executemany(f"INSERT INTO org_field_reports({','.join(rc)}) VALUES({','.join('%s' for _ in rc)})",
                    (tuple(dict(report,id=key,title=f"Compiler check {key}",title_key=title_key(f"Compiler check {key}"),
                                body=f"{TEXT} Run {key}.",body_hash=sha256(f"{TEXT} Run {key}.".encode()).digest(),
                                withdrawn=p.now if withdrawn else None)[c] for c in rc) for key in keys))
                for key in keys:
                    reports._index(db,key,report["topic"],f"Compiler check {key}",f"{TEXT} Run {key}.")
            advance_fixture_identity(db,"org_peer_entries")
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
        self.assertGreater(before,0)
        legacy_lexical=check(lexical)
        sparse_work=check(sparse_page)
        self.assertGreater(legacy_lexical,0)
        self.assertGreater(sparse_work,0)
        with store.database(p.path) as db:
            self.assertFalse(indexed(db))
            count=db.execute("SELECT count(*) FROM org_field_reports").fetchone()[0]

        # Recreate the exact current native partial index as a controlled
        # query-plan comparison, not lazy migration on a signed write.
        with p.db() as db:
            db.execute("CREATE INDEX org_report_active ON org_field_reports(id DESC) WHERE withdrawn IS NULL")
            db.execute("ANALYZE org_field_reports")
        with patch.object(reports,"_index",side_effect=RuntimeError("Rollback report")), \
                self.assertRaisesRegex(RuntimeError,"Rollback report"):
            publish("publication",TEXT+" New verified run.")
        with store.database(p.path) as db:
            self.assertTrue(indexed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_field_reports").fetchone()[0],count)
        fresh=publish("publication",TEXT+" New verified run.")
        self.assertEqual(fresh["state"],"active")
        self.assertGreaterEqual(fresh["id"],boundary)
        self.assertLess(check(exact,seek=True),before//2)
        with p.db() as db:
            db.execute("ANALYZE")
        self.assertLess(check(exact,seek=True),before//2)
        with store.database(p.path) as db:
            self.assertTrue(indexed(db))
        self.assertLessEqual(check(lexical),legacy_lexical+100)
        self.assertLessEqual(check(sparse_page),sparse_work+100)
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=latest_lexical["reference"])),{"current":False})
        mixed=page("mixed-current","quasar verified")
        self.assertEqual([c["id"] for c in mixed["cards"]],[fresh["id"],sparse])
        self.assertLess(check(mixed),300)
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=current["reference"])),{"current":False})
        self.assertEqual(page("after-publication")["cards"][0]["id"],fresh["id"])
        with self.assertRaises(ValueError):
            viewer.withdraw(fresh["id"],grant=viewer.catalog()["grant"],operation="not-author")
        author.withdraw(fresh["id"],grant=approved["grant"],operation="retire-fresh")
        self.assertEqual(viewer.resource(dict(action="guide_check",reference=mixed["reference"])),{"current":False})
        self.assertEqual([c["id"] for c in page("mixed-after","quasar verified")["cards"]],[sparse])
        self.assertEqual(page("after-withdrawal")["cards"],current["cards"])

    def test_signed_chronology_seeks_active_reports(self):
        self.exercise()
