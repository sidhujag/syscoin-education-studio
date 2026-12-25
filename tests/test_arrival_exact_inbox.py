"""Exact signed read/reply of a selected owner message with a retained backlog."""
from contextlib import contextmanager
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from studio import organization, org_store as store, sdk
from studio.client_dialogue import MAIL_PAGE
from tests import test_agent_chat


class Scenario:
    def setUp(self):
        self.fixture=f=self.fixture_type()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team=f.team
        self.target=f.bob
        self.actor=f.ids['Bob']

    def owner(self, body):
        with self.team.db() as db:
            version=store.settings(db)['version']
        return organization.act(self.team.service.swarm,dict(action='message',version=version,
            request_id=uuid4().hex,member_id=self.actor,body=body),now=self.team.now)['event_id']

    def retained(self, source, unread):
        # Extend a genuine owner message's persisted delivery format without
        # thousands of SDK exchanges. All rows address this same live seat.
        with self.team.db() as db:
            event=dict(db.execute('SELECT * FROM org_events WHERE id=?',(source,)).fetchone())
            log=dict(db.execute('SELECT * FROM org_chat_log WHERE event_id=?',(source,)).fetchone())
            start=db.execute('SELECT max(id) FROM org_events').fetchone()[0]+1
            keys=range(start,start+12000)
            db.executemany('INSERT INTO org_events('+','.join(event)+') VALUES('+','.join('?' for _ in event)+')',
                (tuple(dict(event,id=i,unread=unread)[k] for k in event) for i in keys))
            db.executemany('INSERT INTO org_chat_log('+','.join(log)+') VALUES('+','.join('?' for _ in log)+')',
                (tuple(dict(log,event_id=i)[k] for k in log) for i in keys))
        return start

    def measured(self, request):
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
            result=self.target.exchange('poll',request)
        return result,len(work)

    def test_selected_current_message_is_bounded_and_keeps_exact_authority(self):
        f,p=self.fixture,self.team
        selected=self.owner('Which shared resources are available to you?')
        later=self.owner('A separate request.')
        messages=self.target.inbox()['result']['messages']
        self.assertEqual([m['id'] for m in messages],[selected,later])
        request=dict(event=selected,source=messages[0]['source'],lookup=dict(action='resources'))
        page,small=self.measured(request)
        self.assertEqual(page['page']['member'],self.actor)
        self.retained(later,0)
        self.assertEqual(self.measured(request)[0],page)
        start=self.retained(later,1)
        with p.db() as db:
            db.execute('ANALYZE')
        result,large=self.measured(request)
        self.assertEqual(result,page)
        self.assertLess(large,small*2)
        # The generic inbox and exact replay cursor retain their original
        # priority and exclusive boundaries despite the selected fast path.
        expected=[selected,later,*range(start,start+MAIL_PAGE-2)]
        generic=self.target.inbox()
        self.assertEqual([m['id'] for m in generic['result']['messages']],expected)
        self.assertTrue(generic['groups_after'])
        first=self.target.events(after=selected-1,limit=1)
        self.assertEqual([m['id'] for m in first['events']],[selected])
        second=self.target.events(cursor=first['cursor'],limit=1)
        self.assertEqual([m['id'] for m in second['events']],[later])

        # A legacy image with no recipient/unread index still needs only the
        # same selected event. Reading it must not reinstall an index.
        with p.db() as db:
            db.execute('DROP INDEX org_incoming')
        result,legacy=self.measured(request)
        self.assertEqual(result,page)
        self.assertLess(legacy,small*2)
        with p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_events') WHERE name='org_incoming'").fetchone())
        self.assertRaises(ValueError,f.dan.exchange,'poll',request)
        self.assertRaises(ValueError,self.target.exchange,'poll',dict(request,source='0'*64))
        p.share(False)
        self.assertRaises(ValueError,self.target.exchange,'poll',request)
        p.share(True)
        self.assertRaises(ValueError,self.target.exchange,'poll',request)
        current=self.target.inbox()['result']['messages'][0]
        request['source']=current['source']
        self.assertEqual(self.measured(request)[0]['page']['member'],self.actor)

        # A real reply can lose its HTTP response; it still consumes just the
        # exact selected message, and a cold retry returns the original receipt.
        def lose(packet):
            p.exchange(packet)
            raise TimeoutError
        lost=sdk.Client(self.target.path,lose)
        body='I reviewed the current shared resources.'
        with self.assertRaises(TimeoutError):
            lost.reply(selected,body,source=current['source'])
        cold=sdk.Client(self.target.path,p.exchange)
        receipt=cold.reply(selected,body,source=current['source'])['result']
        self.assertEqual(cold.reply(selected,body,source=current['source'])['result'],receipt)
        self.assertRaises(ValueError,cold.exchange,'poll',request)
        with p.db() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT report FROM org_chat_answers WHERE message=?',(selected,))],
                             [receipt['event']])
            self.assertEqual(db.execute('SELECT count(*) FROM org_events WHERE peer_id=? AND unread=1 AND kind=\'message\'',(self.actor,)).fetchone()[0],12001)
        self.assertEqual(cold.inbox()['result']['messages'][0]['id'],later)


class ExactInbox(Scenario,TestCase):
    fixture_type=test_agent_chat.Channels


@skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated loopback PostgreSQL.')
class PostgresExactInbox(Scenario,TestCase):
    fixture_type=test_agent_chat.PostgresChannels

    def setUp(self):
        super().setUp()
        from studio import pg_workspace
        self.assertIsInstance(self.team.path,pg_workspace.Workspace)
