"""An exact signed task read streams its own progress in existing index order."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_store as store
from tests import test_peer_tasks
from tests.native_pg_metrics import measure_reads, index_exists, advance_fixture_identity
from tests.test_peer_records import need


class Scenario:
    def setUp(self):
        f=self.fixture=test_peer_tasks.Tasks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team=f.p

    def measure(self, call):
        with measure_reads() as work:
            page=call()
        return page,work.blocks

    def progress(self, source, count):
        # Extend the actual current commitment's ordinary update receipts on
        # this same public task, not unrelated branches or a retired workflow.
        p=self.team
        with p.db() as db:
            row=dict(db.execute('SELECT * FROM org_peer_task_events WHERE id=%s',(source,)).fetchone())
            first=db.execute('SELECT max(id) FROM org_peer_task_events').fetchone()[0]+1
            keys=list(range(first,first+count))
            db.executemany('INSERT INTO org_peer_task_events('+','.join(row)+') VALUES('+','.join('%s' for _ in row)+')',
                (tuple(dict(row,id=k,at=p.now+k-first,body=f'Progress {k}.')[field] for field in row) for k in keys))
            advance_fixture_identity(db,'org_peer_task_events')
        p.now+=count+1
        return keys

    def test_exact_selected_task_history_keeps_index_order_and_current_projection(self):
        f,p=self.fixture,self.team
        f.act(f.dan,'volunteer')
        update=f.act(f.dan,'update',body='Initial progress.')
        target=f.key
        grant=f.dan.sync()['grant']
        read=lambda before=0:f.dan.task_history(target,grant=grant,before=before)
        first,small=self.measure(read)
        self.assertEqual([event['step'] for event in first['events']],['update','volunteer'])
        keys=self.progress(update['id'],12000)
        with p.db() as db:
            db.execute('ANALYZE org_peer_entries, org_peer_task_events')
        page,work=self.measure(read)
        self.assertEqual([e['id'] for e in page['events']],keys[-16:][::-1])
        self.assertEqual(page['before'],keys[-16])
        self.assertEqual(page['task']['last']['id'],keys[-1])
        next_page,next_work=self.measure(lambda:read(page['before']))
        self.assertEqual([e['id'] for e in next_page['events']],keys[-32:-16][::-1])
        self.assertEqual(next_page['before'],keys[-32])
        self.assertEqual(next_page['task'],page['task'])
        self.assertEqual(next_page['people'],page['people'])
        self.assertLessEqual(abs(next_work-work),small)
        # A neighboring team-only root must not enter the chosen task's
        # history or let this other team read it. Multi-root sync stays exact.
        private=f.post(f.ada,need(audience='team'))
        self.assertRaises(ValueError,f.dan.task_history,private,grant=grant)
        owner_grant=f.ada.sync()['grant']
        author=f.ada.task_history(target,grant=owner_grant)
        board=f.ada.sync()
        self.assertEqual(read(),page)
        with p.db() as db:
            db.execute('DROP INDEX org_peer_task')
        legacy,legacy_work=self.measure(read)
        self.assertEqual(legacy,page)
        self.assertEqual(read(page['before']),next_page)
        self.assertEqual(f.ada.task_history(target,grant=owner_grant),author)
        self.assertEqual(f.ada.sync(),board)
        self.assertRaises(ValueError,f.dan.task_history,private,grant=grant)
        self.assertLess(work,legacy_work*0.8)
        with p.db() as db:
            self.assertFalse(index_exists(db,"org_peer_task"))


class TaskHistoryOrder(Scenario,TestCase):
    pass
