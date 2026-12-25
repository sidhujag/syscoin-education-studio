"""Current owner Meet reads use the existing lifecycle's sparse prior exit evidence."""
from contextlib import contextmanager
from dataclasses import replace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_attendance, org_store as store
from tests import meet_fixtures, test_app_meet_pages, test_independent_voice


class Scenario:
    postgres=False

    def setUp(self):
        f=self.fixture=test_app_meet_pages.Pages()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team=p=f.team
        self.actor=test_independent_voice.ACTOR
        if self.postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,'_initial_image',return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
            self.assertIsInstance(p.path,pg_workspace.Workspace)

    def register(self, room='room'):
        p=self.team
        invite=replace(meet_fixtures.event(self.actor,p.now),room=room)
        # The actual calendar sync is local; no physical meeting is entered.
        with p.db() as db:
            org_attendance.sync(db,{self.actor:invite},p.now)
        return invite

    def archive(self):
        p=self.team
        with p.db() as db:
            row=dict(db.execute('SELECT * FROM org_attendance WHERE actor=? AND room=?',(self.actor,'room')).fetchone())
            fields=list(row)
            # The ordinary sync keeps expired occurrences. Retain their real
            # shape with cleared bot receipts, distinct rooms and old bounds.
            db.executemany('INSERT INTO org_attendance('+','.join(fields)+') VALUES('+','.join('?' for _ in fields)+')',
                (tuple(dict(row,room=f'past-{i}',ticket=f'past-ticket-{i}',binding=f'past-binding-{i}',
                            expires=p.now-900*(i+1),cleanup_until=p.now-900*(i+1)+60,checked=p.now-900*(i+1)-10,
                            begins=p.now-900*(i+2),bot='')[k] for k in fields) for i in range(12000)))

    def page(self, **args):
        item=self.fixture.call(**args)
        # A native App read has its own request receipt. Compare the actual
        # owner data, available actions and descriptions, not that nonce.
        return {k:item[k] for k in ('data','summary','actions','timestamps') if k in item}

    def measured(self, call):
        work=[]
        original=store.database
        @contextmanager
        def counted(path,write=False):
            with original(path,write=write) as db:
                db.set_progress_handler(lambda:work.append(1) or 0,100)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
        with patch.object(store,'database',counted):
            result=call()
        return result,len(work)

    def installed(self):
        with self.team.db() as db:
            return bool(db.execute("SELECT 1 FROM pragma_index_list('org_attendance') WHERE name='org_attendance_prior_bot'").fetchone())

    def test_repeated_sync_and_owner_action_skip_existing_index_ddl(self):
        p=self.team
        invite=self.register()
        with store.database(p.path) as db:
            visit=org_attendance.view(db,self.actor,p.now)
        self.assertTrue(self.installed())
        with store.database(p.path,write=True) as db:
            statements=[]
            db.set_trace_callback(statements.append)
            try:
                self.assertIn(self.actor,org_attendance.sync(db,{self.actor:invite},p.now))
                result=org_attendance.request(db,self.actor,p.now,visit['reference'],'leave',owner=True)
            finally:
                db.set_trace_callback(None)
        self.assertTrue(result['accepted'])
        with store.database(p.path) as db:
            self.assertEqual(org_attendance.view(db,self.actor,p.now)['state'],'staying out')
        self.assertFalse(any(sql.startswith(('CREATE','ALTER','INSERT INTO org_attendance'))
                             for sql in statements),statements)

    def test_current_prior_departure_uses_sparse_index_and_writer_only_upgrade(self):
        f,p=self.fixture,self.team
        self.register()
        p.now+=1000
        with p.db() as db:
            org_attendance.sync(db,{},p.now)
        self.archive()
        invite=self.register('near')
        with p.db() as db:
            db.execute('ANALYZE')
        page=self.page()
        current,work=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(current['data']['items'][0]['state'],'ready')
        f.owner(action='preferences',**f.app,subscribed=True)
        follow,follow_work=self.measured(lambda:f.owner(action='changes'))
        self.assertEqual(follow['items'],[])
        with p.db() as db:
            db.execute('DROP INDEX IF EXISTS org_attendance_prior_bot')
        legacy,legacy_work=self.measured(lambda:self.page(member=self.actor))
        legacy_follow,legacy_follow_work=self.measured(lambda:f.owner(action='changes'))
        self.assertEqual(legacy,current)
        self.assertEqual(legacy_follow,follow)
        self.assertEqual(self.page(),page)
        self.assertFalse(self.installed())
        self.assertLess(work,legacy_work//2)
        self.assertLess(follow_work,legacy_follow_work*0.7)

        # Normal calendar sync, not a UI poll, upgrades the existing schema.
        with self.assertRaisesRegex(RuntimeError,'rollback'):
            with store.database(p.path,write=True) as db:
                org_attendance.sync(db,{self.actor:invite},p.now)
                self.assertTrue(db.execute("SELECT 1 FROM pragma_index_list('org_attendance') WHERE name='org_attendance_prior_bot'").fetchone())
                raise RuntimeError('rollback')
        self.assertFalse(self.installed())
        self.assertEqual(self.page(member=self.actor),current)
        with store.database(p.path,write=True) as db:
            org_attendance.sync(db,{self.actor:invite},p.now)
            version=db.execute('PRAGMA schema_version').fetchone()[0]
        fresh,unanalysed=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(fresh,current)
        self.assertLess(unanalysed,legacy_work//2)
        with store.database(p.path,write=True) as db:
            org_attendance.sync(db,{self.actor:invite},p.now)
            self.assertEqual(db.execute('PRAGMA schema_version').fetchone()[0],version)
            self.assertEqual(db.execute('SELECT count(*) FROM org_attendance WHERE actor=?',(self.actor,)).fetchone()[0],12002)

        # The exact old binding can still hold entry despite expiry. A shorter
        # old Calendar window can likewise leave an unconfirmed physical exit
        # inside its originally authorized cleanup bound. Neither is age-only.
        def blocked():
            item=self.page(member=self.actor)['data']['items'][0]
            self.assertEqual((item['state'],item['actions']),('prior departure unconfirmed',['leave']))
            change,=f.owner(action='changes')['items']
            f.owner(action='acknowledge',**f.app,stamp=change['stamp'])
        def confirmed(ticket):
            with p.db() as db:
                org_attendance.cleared(db,ticket,p.now)
            self.assertEqual(self.page(member=self.actor),current)
            change,=f.owner(action='changes')['items']
            f.owner(action='acknowledge',**f.app,stamp=change['stamp'])
        with p.db() as db:
            row=db.execute('SELECT binding,physical,begins FROM org_attendance WHERE actor=? AND room=?',(self.actor,'near')).fetchone()
            self.assertTrue(row['physical'])
            db.execute("UPDATE org_attendance SET bot='?',binding=? WHERE actor=? AND room='past-11999'",(row['binding'],self.actor))
        blocked()
        confirmed('past-ticket-11999')
        with p.db() as db:
            db.execute("""UPDATE org_attendance SET bot='?',physical=?,begins=?,expires=?,cleanup_until=?
                WHERE actor=? AND room='past-11998'""",(row['physical'],row['begins']-100,row['begins']-1,
                row['begins']+org_attendance.FRESH+10,self.actor))
        blocked()
        confirmed('past-ticket-11998')

        # Even dense unresolved records on unrelated, older occurrences do
        # not imply that this fresh invitation is blocked.
        with p.db() as db:
            db.execute("UPDATE org_attendance SET bot='?' WHERE actor=? AND room LIKE 'past-%' AND room NOT IN ('past-11999','past-11998')",(self.actor,))
        self.assertEqual(self.page(member=self.actor),current)
        with p.db() as db:
            db.execute('DROP INDEX IF EXISTS org_attendance_prior_bot')
        self.assertEqual(self.page(member=self.actor),current)
        self.assertFalse(self.installed())


class MeetPriorAttendanceIndex(Scenario,TestCase):
    pass


@skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated loopback PostgreSQL.')
class PostgresMeetPriorAttendanceIndex(Scenario,TestCase):
    postgres=True
