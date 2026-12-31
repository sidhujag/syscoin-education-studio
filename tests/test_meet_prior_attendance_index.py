"""Current owner Meet reads use the existing lifecycle's sparse prior exit evidence."""
from contextlib import contextmanager
from dataclasses import replace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_attendance, org_store as store
from tests import meet_fixtures, test_app_meet_pages, test_independent_voice
from tests.native_signed_checks import measured, schema, relations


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
            from tests.native_pg_fixture import reopen_workspace
            p.path=p.service.swarm.db_path=reopen_workspace(self,p.path)
            p.service.pool=p.path.pool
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
            row=dict(db.execute('SELECT * FROM org_attendance WHERE actor=%s AND room=%s',(self.actor,'room')).fetchone())
            fields=list(row)
            # The ordinary sync keeps expired occurrences. Retain their real
            # shape with cleared bot receipts, distinct rooms and old bounds.
            db.executemany('INSERT INTO org_attendance('+','.join(fields)+') VALUES('+','.join('%s' for _ in fields)+')',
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
        def counted(path,write=False,**options):
            with original(path,write=write,**options) as db:
                with measured(db,work=work):
                    yield db
        with patch.object(store,'database',counted):
            result=call()
        return result,sum(work)

    def installed(self):
        with self.team.db() as db:
            return "org_attendance_prior_bot" in relations(db,"i")

    def test_repeated_sync_and_actor_action_skip_existing_index_ddl(self):
        p=self.team
        invite=self.register()
        with store.database(p.path) as db:
            visit=org_attendance.view(db,self.actor,p.now)
        self.assertTrue(self.installed())
        with store.database(p.path,write=True) as db:
            statements=[]
            with measured(db,sql=statements):
                self.assertNotIn(self.actor,org_attendance.sync(db,{self.actor:invite},p.now))
                result=org_attendance.request(db,self.actor,p.now,visit['reference'],'leave')
        self.assertTrue(result['accepted'])
        with store.database(p.path) as db:
            self.assertEqual(org_attendance.view(db,self.actor,p.now)['state'],'staying out')
        self.assertFalse(any("pg_indexes" in sql or sql.startswith(('CREATE','ALTER','INSERT INTO org_attendance'))
                             for sql in statements),statements)

    def test_roster_and_exact_view_ignore_same_actor_expired_occurrences(self):
        p=self.team
        self.register()
        p.now+=1000
        with p.db() as db:
            org_attendance.sync(db,{},p.now)
        self.register('near')
        roster,roster_work=self.measured(lambda:self.page())
        exact,exact_work=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(roster['data']['items'],exact['data']['items'])
        self.assertEqual(exact['data']['items'][0]['state'],'offered')
        self.archive()
        with p.db() as db:
            db.execute('ANALYZE org_attendance')
            self.assertEqual(db.execute('SELECT count(*) FROM org_attendance WHERE actor=%s',(self.actor,)).fetchone()[0],12002)
        grown_roster,grown_roster_work=self.measured(lambda:self.page())
        grown_exact,grown_exact_work=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(grown_roster,roster)
        self.assertEqual(grown_exact,exact)
        self.assertLess(grown_roster_work,roster_work+100)
        self.assertLess(grown_exact_work,exact_work+100)

    def test_prior_departure_uses_the_index_created_at_setup(self):
        f,p=self.fixture,self.team
        self.register()
        p.now+=1000
        with p.db() as db:
            org_attendance.sync(db,{},p.now)
        self.archive()
        invite=self.register('near')
        with p.db() as db:
            # Isolate the synthetic retained archive's heap layout from
            # pre-existing HOT chains. An older snapshot can otherwise defer
            # use of the later rebuilt index despite identical visible rows.
            db.execute('CLUSTER org_attendance USING org_attendance_pkey')
            db.execute('ANALYZE')
        page=self.page()
        current,work=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(current['data']['items'][0]['state'],'offered')
        f.owner(action='preferences',**f.app,subscribed=True)
        follow,follow_work=self.measured(lambda:f.owner(action='changes'))
        self.assertEqual(follow['items'],[])
        with p.db() as db:
            db.execute('DROP INDEX IF EXISTS org_attendance_prior_bot')
        unindexed,unindexed_work=self.measured(lambda:self.page(member=self.actor))
        unindexed_follow,unindexed_follow_work=self.measured(lambda:f.owner(action='changes'))
        self.assertEqual(unindexed,current)
        self.assertEqual(unindexed_follow,follow)
        self.assertEqual(self.page(),page)
        self.assertFalse(self.installed())
        self.assertLess(work,unindexed_work//2)
        self.assertLess(follow_work,unindexed_follow_work*0.7)

        # An ordinary poll must not repair a deliberately removed benchmark
        # index, including when the polling transaction is rolled back.
        with self.assertRaisesRegex(RuntimeError,'rollback'):
            with store.database(p.path,write=True) as db:
                org_attendance.sync(db,{self.actor:invite},p.now)
                self.assertNotIn("org_attendance_prior_bot",relations(db,"i"))
                raise RuntimeError('rollback')
        self.assertFalse(self.installed())
        self.assertEqual(self.page(member=self.actor),current)
        with store.database(p.path,write=True) as db:
            org_attendance.sync(db,{self.actor:invite},p.now)
            self.assertNotIn("org_attendance_prior_bot",relations(db,"i"))
        # Restore the indexed fixture explicitly for the remaining comparisons.
        with store.database(p.path,write=True) as db:
            org_attendance.install(db)
            self.assertIn("org_attendance_prior_bot",relations(db,"i"))
            version=schema(db)
        fresh,unanalysed=self.measured(lambda:self.page(member=self.actor))
        self.assertEqual(fresh,current)
        self.assertLess(unanalysed,unindexed_work//2)
        with store.database(p.path,write=True) as db:
            org_attendance.sync(db,{self.actor:invite},p.now)
            self.assertEqual(schema(db),version)
            self.assertEqual(db.execute('SELECT count(*) FROM org_attendance WHERE actor=%s',(self.actor,)).fetchone()[0],12002)

        # The exact old binding can still hold entry despite expiry. A shorter
        # old Calendar window can likewise leave an unconfirmed physical exit
        # inside its originally authorized cleanup bound. Neither is age-only.
        def blocked():
            item=self.page(member=self.actor)['data']['items'][0]
            self.assertEqual(item['state'],'prior departure unconfirmed')
            self.assertNotIn('actions',item)
            with p.db() as db:
                self.assertEqual(org_attendance.view(db,self.actor,p.now)['actions'],['leave'])
            change,=f.owner(action='changes')['items']
            f.owner(action='acknowledge',**f.app,stamp=change['stamp'])
        def confirmed(ticket):
            with p.db() as db:
                org_attendance.cleared(db,ticket,p.now)
            self.assertEqual(self.page(member=self.actor),current)
            change,=f.owner(action='changes')['items']
            f.owner(action='acknowledge',**f.app,stamp=change['stamp'])
        with p.db() as db:
            row=db.execute('SELECT binding,physical,begins FROM org_attendance WHERE actor=%s AND room=%s',(self.actor,'near')).fetchone()
            self.assertTrue(row['physical'])
            db.execute("UPDATE org_attendance SET bot='?',binding=%s WHERE actor=%s AND room='past-11999'",(row['binding'],self.actor))
        blocked()
        confirmed('past-ticket-11999')
        with p.db() as db:
            db.execute("""UPDATE org_attendance SET bot='?',physical=%s,begins=%s,expires=%s,cleanup_until=%s
                WHERE actor=%s AND room='past-11998'""",(row['physical'],row['begins']-100,row['begins']-1,
                row['begins']+org_attendance.FRESH+10,self.actor))
        blocked()
        confirmed('past-ticket-11998')

        # Even dense unresolved records on unrelated, older occurrences do
        # not imply that this fresh invitation is blocked.
        with p.db() as db:
            db.execute("UPDATE org_attendance SET bot='?' WHERE actor=%s AND room LIKE 'past-%%' AND room NOT IN ('past-11999','past-11998')",(self.actor,))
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
