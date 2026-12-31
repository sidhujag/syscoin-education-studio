import unittest
from unittest.mock import patch

from studio.pg_org import Database
from tests.native_pg_metrics import is_pure_read, measure_reads
from tests.native_signed_checks import measured


class NativeReadMetrics(unittest.TestCase):
    reads = (
        "SELECT * FROM org_events WHERE kind='update; delete' AND id=%s",
        "WITH anchors(task) AS (SELECT %s) SELECT task FROM anchors",
        "WITH RECURSIVE threads(id) AS (SELECT %s UNION ALL SELECT id+1 FROM threads WHERE id<3) SELECT id FROM threads",
        "WITH heads AS MATERIALIZED (SELECT %s) SELECT * FROM heads",
        "SELECT call FROM org_meet_chat WHERE id=%s",
        "SELECT s.call FROM org_voice_usage s JOIN org_calls c ON c.id=s.call WHERE c.id=%s",
    )
    commands = (
        "SELECT set_config('studio.watch','on',true)",
        "SELECT pg_catalog.\"set_config\"('studio.watch','off',true)",
        "SELECT pg_advisory_xact_lock(%s)",
        "SELECT pg_try_advisory_lock(%s)",
        "SELECT pg_notify('channel','value')",
        "SELECT nextval('sequence')",
        "SELECT setval('sequence',%s,true)",
        "SELECT * FROM org_events FOR UPDATE",
        "SELECT * FROM org_events FOR KEY SHARE",
        "SELECT * INTO another FROM org_events",
        "WITH changed AS (UPDATE org_events SET text='x' RETURNING id) SELECT * FROM changed",
        "WITH roots AS (SELECT %s) DELETE FROM org_events WHERE id IN (SELECT * FROM roots)",
        "CREATE TABLE example(id bigint)",
        "DROP TABLE example",
        "CALL refresh_studio(%s)",
        "SELECT %s; DELETE FROM org_events",
    )

    def test_both_observers_measure_pure_reads_and_never_repeat_commands(self):
        from unittest.mock import Mock
        plan={"Node Type":"Seq Scan","Actual Rows":3,"Actual Loops":1,"Shared Hit Blocks":7}
        original_result=object()
        class Explain:
            def fetchone(self):
                return ([{"Plan":plan}],)
        for row_metric in (False,True):
            calls=[]
            def execute(db,query,params=None):
                calls.append((query,params))
                return Explain() if query.startswith("EXPLAIN ") else original_result
            if row_metric:
                db=Mock()
                db.execute.side_effect=lambda q,p=None:execute(db,q,p)
                rows,statements=[],[]
                with measured(db,work=rows,sql=statements):
                    for query in self.reads+self.commands:
                        self.assertIs(db.execute(query,(17,)),original_result)
                self.assertEqual(statements,list(self.reads+self.commands))
                self.assertEqual(rows,[3]*len(self.reads))
                prefix="EXPLAIN (ANALYZE, FORMAT JSON) "
            else:
                db=object()
                with patch.object(Database,"execute",execute), measure_reads() as metric:
                    for query in self.reads+self.commands:
                        self.assertIs(Database.execute(db,query,(17,)),original_result)
                self.assertEqual(metric.statements,list(self.reads+self.commands))
                self.assertEqual(metric.plans,[plan]*len(self.reads))
                self.assertEqual(metric.blocks,7*len(self.reads))
                prefix="EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
            self.assertEqual(calls,[(q,(17,)) for read in self.reads for q in
                                    (prefix+read,read)]+[(q,(17,)) for q in self.commands])

    def test_literal_and_bind_names_are_not_mutation_tokens(self):
        self.assertTrue(is_pure_read(" SELECT 'set_config', 'group;', %(update)s"))
        self.assertTrue(is_pure_read('SELECT c."grant" FROM org_peer_task_claims c'))
        self.assertTrue(is_pure_read("WITH requested(id) AS (SELECT %s) SELECT id FROM requested"))
        self.assertFalse(is_pure_read("WITH x AS (SELECT nextval('s')) SELECT * FROM x"))
        self.assertFalse(is_pure_read("SELECT /* comment */ set_config('a','b',true)"))


class SignedBenchmarkMetrics(unittest.TestCase):
    def test_wait_categories_keep_authority_lock_attribution_separate(self):
        from scripts.bench_native_signed import wait_category
        cases=(
            (("Lock","tuple",True,False),"revision_row"),
            (("Lock","transactionid",False,True),"revision_row"),
            (("Lock","advisory",True,True),"advisory"),
            (("Lock","transactionid",False,False),"transactionid_other"),
            (("Lock","relation",False,False),"other_lock"),
            (("IO","DataFileRead"),"io_wait"),
            (("LWLock","BufferContent"),"lwlock_wait"),
            (("Client","ClientRead"),"client_wait"),
            (("IPC","ParallelFinish"),"ipc_wait"),
            ((None,None),"no_pg_wait"),
        )
        for arguments,expected in cases:
            with self.subTest(arguments=arguments):
                self.assertEqual(wait_category(*arguments),expected)

    def test_benchmark_tracks_pid_until_transaction_context_exits(self):
        from collections import defaultdict
        from contextlib import contextmanager
        from threading import local
        from types import SimpleNamespace
        from scripts.bench_native_signed import Metrics, Pool
        metric=Metrics()
        pool=object.__new__(Pool)
        pool.local=local()
        pg=SimpleNamespace(info=SimpleNamespace(backend_pid=42))
        observed=[]
        @contextmanager
        def checkout(instance):
            if getattr(instance.local,"connection",None) is not None:
                yield instance.local.connection
                return
            instance.local.connection=pg
            try:
                yield pg
            finally:
                observed.append(metric.active_pids[42])
                del instance.local.connection
        metric.local.record=defaultdict(list)
        with patch.object(Pool,"connection",checkout),metric.hooks():
            with pool.connection() as current:
                self.assertIs(current,pg)
                with pool.connection() as borrowed:
                    self.assertIs(borrowed,pg)
                    self.assertEqual(metric.active_pids[42],1)
            self.assertEqual(dict(metric.active_pids),{})
            with self.assertRaisesRegex(RuntimeError,"synthetic abort"):
                with pool.connection():
                    raise RuntimeError("synthetic abort")
            self.assertEqual(dict(metric.active_pids),{})
        self.assertEqual(observed,[1,1])

    def test_per_kind_latency_and_attempt_rates_include_every_attempt(self):
        from scripts.bench_native_signed import Metrics
        m=Metrics()
        m.results=[
            dict(actor=1,kind="message",success=True,total=.2,service=.1,queue_wait=.1),
            dict(actor=2,kind="message",success=False,policy_rejection="held",total=.3,service=.1,queue_wait=.2),
            dict(actor=1,kind="knowledge",success=False,error="failure",total=.5,service=.4,queue_wait=.1),
        ]
        m.wait_samples.update(("revision_row","io_wait","no_pg_wait","io_wait"))
        m.wait_events.update(("Lock:tuple","IO:DataFileRead","None:None","IO:DataFileRead"))
        m.backend_states.update(("active","active","idle in transaction","active"))
        report=m.result(0,2)
        sampling=report["pg_wait_sampling"]
        self.assertEqual(sampling["sampled_backend_observations"],4)
        self.assertEqual(sampling["fractions"],{"revision_row":.25,"io_wait":.5,"no_pg_wait":.25})
        self.assertEqual(sampling["events"]["IO:DataFileRead"],2)
        self.assertEqual(sampling["backend_states"]["idle in transaction"],1)
        self.assertEqual((report["attempts"],report["completed"],report["attempted_per_second"],
                          report["successful_per_second"]),(3,1,1.5,.5))
        messages=report["by_kind"]["message"]
        self.assertEqual((messages["attempts"],messages["completed"],messages["errors"],
                          messages["policy_rejections"]),(2,1,0,1))
        self.assertEqual((messages["latency"]["p95_ms"],messages["service"]["p95_ms"],
                          messages["queue_wait"]["p95_ms"]),(300,100,200))
        self.assertEqual(report["by_kind"]["knowledge"]["errors"],1)
