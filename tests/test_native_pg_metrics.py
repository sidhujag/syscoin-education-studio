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
        "SELECT s.call FROM org_spoken s JOIN org_calls c ON c.id=s.call WHERE c.id=%s",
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
