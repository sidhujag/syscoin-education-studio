"""An exact signed task read streams its own progress in existing index order."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_tasks
from tests.native_pg_metrics import measure_reads, index_exists, advance_fixture_identity, is_pure_read
from tests.test_peer_records import need


class Scenario:
    def setUp(self):
        f=self.fixture=setup_fixture(self,test_peer_tasks.Tasks())
        self.team=f.p

    def measure(self, call):
        with measure_reads() as work:
            page=call()
        measured=[q for q in work.statements if is_pure_read(q)]
        self.assertEqual(len(measured),len(work.plans))
        plans=[plan for q,plan in zip(measured,work.plans) if " ".join(q.split())==
               "SELECT * FROM org_peer_task_events WHERE target=%s ORDER BY id"]
        self.assertEqual(len(plans),1)
        def nodes(plan):
            yield plan
            for child in plan.get("Plans",()):
                yield from nodes(child)
        scans=[n for n in nodes(plans[0]) if n.get("Relation Name")=="org_peer_task_events"]
        self.assertTrue(scans)
        self.history_scan=dict(
            rows=sum(n["Actual Rows"]*n["Actual Loops"] for n in scans),
            rejected=sum(n["Actual Loops"]*(n.get("Rows Removed by Filter",0)
                +n.get("Rows Removed by Index Recheck",0)) for n in scans),
            indexes=[n["Index Name"] for n in nodes(plans[0]) if "Index Name" in n])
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

    def exercise(self, count, *, archive=False):
        f,p=self.fixture,self.team
        f.act(f.dan,'volunteer')
        update=f.act(f.dan,'update',body='Initial progress.')
        target=f.key
        grant=f.dan.sync()['grant']
        read=lambda before=0:f.dan.task_history(target,grant=grant,before=before)
        first,small=self.measure(read)
        self.assertEqual([event['step'] for event in first['events']],['update','volunteer'])
        keys=self.progress(update['id'],count)
        if archive:
            # A genuine neighboring signed closed task and retained archive.
            # The selected task is still dense enough for both exact pages.
            f.archive_tasks()
        with p.db() as db:
            db.execute('ANALYZE org_peer_entries, org_peer_task_events')
        page,work=self.measure(read)
        indexed_scan=self.history_scan
        self.assertEqual(indexed_scan['rows'],len(keys)+2)
        self.assertEqual([e['id'] for e in page['events']],keys[-16:][::-1])
        self.assertEqual(page['before'],keys[-16])
        self.assertEqual(page['task']['last']['id'],keys[-1])
        next_page,next_work=self.measure(lambda:read(page['before']))
        self.assertEqual([e['id'] for e in next_page['events']],keys[-32:-16][::-1])
        self.assertEqual(next_page['before'],keys[-32])
        self.assertEqual(next_page['task'],page['task'])
        self.assertEqual(next_page['people'],page['people'])
        self.assertEqual(self.history_scan,indexed_scan)
        self.assertEqual(indexed_scan['rejected'],0)
        # On the dense fixture even a later scan of the just-inserted heap
        # can do extra buffer work. Establish visibility before comparing
        # pages. Leave the cold reads and selective index comparison alone.
        if not archive:
            with p.path.pool.listener() as pg:
                pg.execute('VACUUM (FREEZE) org_peer_task_events')
        repeat,repeat_work=self.measure(read)
        self.assertEqual(repeat,page)
        self.assertEqual(self.history_scan,indexed_scan)
        repeat_next,repeat_next_work=self.measure(lambda:read(page['before']))
        self.assertEqual(repeat_next,next_page)
        self.assertEqual(self.history_scan,indexed_scan)
        print(f'Task history work: {small=}, cold first={work}, cold next={next_work}; '
              f'matched first={repeat_work}, matched next={repeat_next_work}',flush=True)
        self.assertLessEqual(abs(repeat_next_work-repeat_work),small)
        # A neighboring team-only root must not enter the chosen task's
        # history or let this other team read it. Multi-root sync stays exact.
        private=f.post(f.ada,need(audience='team'))
        self.assertRaises(ValueError,f.dan.task_history,private,grant=grant)
        owner_grant=f.ada.sync()['grant']
        author=f.ada.task_history(target,grant=owner_grant)
        board=f.ada.sync()
        self.assertEqual(read(),page)
        with p.db() as db:
            definition,=db.execute("""SELECT indexdef FROM pg_indexes
                WHERE schemaname=current_schema() AND tablename='org_peer_task_events'
                  AND indexname='org_peer_task'""").fetchone()
            self.assertIn('USING btree (target, id)',definition)
            db.execute('DROP INDEX org_peer_task')
        legacy,legacy_work=self.measure(read)
        legacy_scan=self.history_scan
        self.assertEqual(legacy_scan['rows'],len(keys)+2)
        print(f'Task history plans: {indexed_scan}; indexless: {legacy_scan}',flush=True)
        self.assertEqual(legacy,page)
        self.assertEqual(read(page['before']),next_page)
        self.assertEqual(f.ada.task_history(target,grant=owner_grant),author)
        self.assertEqual(f.ada.sync(),board)
        self.assertRaises(ValueError,f.dan.task_history,private,grant=grant)
        # When every row belongs to the selected task, either ordered index
        # can legitimately read the entire relation. Keep index-loss parity
        # above; require the original ratio when the target is selective.
        if archive:
            self.assertIn('org_peer_task',indexed_scan['indexes'])
            self.assertEqual(indexed_scan['rejected'],0)
            self.assertGreaterEqual(legacy_scan['rejected'],12002)
            self.assertLess(work,legacy_work*0.8)
        with p.db() as db:
            self.assertFalse(index_exists(db,"org_peer_task"))

    def test_exact_selected_task_history_keeps_index_order_and_current_projection(self):
        self.exercise(12000)

    def test_task_history_index_seeks_selected_root_amid_unrelated_archive(self):
        self.exercise(40,archive=True)


class TaskHistoryOrder(Scenario,TestCase):
    pass
