"""Bounded latest project/case snapshot reads, with exact visibility and order."""
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_view, org_store
from tests.native_pg_fixture import native_workspace
from tests.native_pg_metrics import measure_reads, is_pure_read, plan_blocks


class LatestSnapshotIndexes(TestCase):
    now = 1800000000
    indexes = ("org_project_latest", "org_case_latest")

    def setUp(self):
        self.path = self.enterContext(native_workspace("demo", now=self.now))

    def seed(self, *, sparse=False):
        with org_store.database(self.path, write=True) as db:
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                SELECT 'coordinator','coordinator','engineering','Private project','Fictional','active',%s,
                    CASE WHEN i<=10000 THEN %s-i ELSE %s END
                FROM generate_series(1,10060) i""", (self.now-20000,self.now-1000,self.now))
            db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                call_budget,remaining_calls,status,created_at,updated_at)
                SELECT 1,'engineering','Private case','Fictional','Review',%s,1,1,
                    'unanswered',%s,CASE WHEN i<=10000 THEN %s-i ELSE %s END
                FROM generate_series(1,%s) i""",
                (self.now+60,self.now-20000,self.now-1000,self.now,11000 if sparse else 10060))
            if sparse:
                db.execute("""INSERT INTO org_case_threads(thread,case_id,url,status,created_at)
                    SELECT 'fiction-'||id,id,'https://example.invalid/fiction','unanswered',%s
                    FROM org_cases WHERE id<=12""", (self.now,))
            else:
                db.execute("""INSERT INTO org_case_threads(thread,case_id,url,status,created_at)
                    SELECT 'fiction-'||id,id,'https://example.invalid/fiction','unanswered',%s
                    FROM org_cases WHERE id<=10000 OR mod(id,2)=0""", (self.now,))
            db.execute("ANALYZE")

    def read(self):
        swarm = SimpleNamespace(db_path=self.path)
        with measure_reads() as work:
            result = cloud_view.snapshot(swarm,self.now,owner=False)
        measured = dict()
        for statement,plan in zip((q for q in work.statements if is_pure_read(q)),work.plans):
            for key in ("projects","cases"):
                if "FROM org_"+key+" " in statement:
                    self.assertNotIn(key,measured)
                    measured[key]=plan_blocks(plan)
        self.assertEqual(set(measured),{"projects","cases"})
        return (result["projects"],result["cases"]),measured

    def compare(self,*,sparse=False):
        self.seed(sparse=sparse)
        indexed,index_work=self.read()
        with org_store.database(self.path,write=True) as db:
            for index in self.indexes:
                db.execute("DROP INDEX "+index)
            db.execute("ANALYZE")
        baseline,baseline_work=self.read()
        self.assertEqual(indexed,baseline)
        self.assertEqual([row["id"] for row in indexed[0]],list(range(10060,10030,-1)))
        self.assertTrue(all(row["title"]=="Project #"+str(row["id"]) for row in indexed[0]))
        expected=(list(range(1,13)) if sparse else list(range(10060,10000,-2)))
        self.assertEqual([row["id"] for row in indexed[1]],expected)
        self.assertTrue(all(row["title"]=="Case #"+str(row["id"]) for row in indexed[1]))
        print("Latest snapshot native blocks",dict(sparse=sparse,baseline=baseline_work,indexed=index_work),flush=True)
        self.assertLess(index_work["projects"],baseline_work["projects"])
        if not sparse:
            self.assertLess(index_work["cases"],baseline_work["cases"])

    def test_dense_latest_views_use_bounded_ordering_indexes(self):
        self.compare()

    def test_sparse_public_cases_keep_exact_visibility_and_order(self):
        self.compare(sparse=True)
