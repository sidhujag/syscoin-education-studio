"""Exact already committed guest receipt, independent of later withdrawn source display."""
import os
from unittest import TestCase,skipUnless
from studio import org_people_chat,org_people_view,org_store as store
from tests import test_org_people_view as channels,historical_workspace_fixture as history
from tests.native_signed_checks import schema, stored_text

class ReplyReceipt(TestCase):
    def exercise(self,postgres):
        case=history.History();self.addCleanup(case.doCleanups);case.setUp()
        if postgres:
            case.restart()
        path=case.path;now=case.now+5
        with store.database(path,write=True) as db:
            room=channels.create(db,'Review discussion')
            actor=channels.add(db,room)
            other=channels.create(db,'Second room')
            self.assertEqual(channels.add(db,other),actor)
            parent=channels.post(db,room,"Current observation.",now=now)
        def send(data,who=actor):
            with store.database(path,write=True) as db:return org_people_chat.post(db,now,who,data)
        request=dict(group_id=room,revision=2,body='Synthetic acknowledgement.',request_id='same-request',reply_to=parent)
        def state():
            with store.database(path) as db:
                self.assertTrue(db.table_exists("org_people_posts"))
                self.assertEqual(db.execute("SELECT count(*) FROM org_people_posts").fetchone()[0],0)
                return schema(db),sorted(stored_text(db).splitlines())
        original=(path.revision(),state())
        with self.assertRaises(store.Conflict):send(dict(request,reply_to=parent+10000))
        self.assertEqual((path.revision(),state()),original)
        first=send(request)
        self.assertEqual(first['responders'],[])
        with store.database(path) as db:
            page=org_people_view.conversation(db,now,actor,room,root=first['event_id'])
            self.assertEqual(page['root']['id'],parent)
            self.assertEqual(page['items'][0]['id'],first['event_id'])
        case.now=now+1
        with store.database(path,write=True) as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(parent,))
        now=case.now+1
        with store.database(path) as db:
            self.assertEqual(org_people_view.conversation(db,now,actor,room)['items'],[])
            self.assertRaises(store.Conflict,org_people_view.verify_reply,db,now,actor,room,parent)
            self.assertRaises(store.Conflict,org_people_view.verify_reply,db,now,actor,room,first['event_id'])
        def rows():
            with store.database(path) as db:
                return tuple(db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('org_events','org_people_posts','org_chat_log'))
        snapshot=rows()
        with self.assertRaises(store.Conflict):send(dict(request,request_id='fresh-reply'))
        self.assertEqual(rows(),snapshot)
        self.assertEqual(send(request),first)
        with store.database(path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(org_people_chat.post(db,now,actor,request),first)
            self.assertEqual(org_people_view.conversation(db,now,actor,room)['items'],[])
        self.assertEqual(rows(),snapshot)
        with self.assertRaises(store.Conflict):send(dict(request,body='Different acknowledgement.'))
        self.assertEqual(rows(),snapshot)
        self.assertRaises(store.Conflict,send,dict(request,group_id=other))
        self.assertEqual(rows(),snapshot)
        with store.database(path,write=True) as db:
            new_parent=channels.post(db,room,'Independent current observation.',now=now)
        with self.assertRaises(store.Conflict):send(dict(request,reply_to=new_parent))
        self.assertNotEqual(send(dict(request,request_id='new-current',reply_to=new_parent))['event_id'],first['event_id'])
        # Another current room preserves the public identity but not the stay.
        with store.database(path,write=True) as db:
            channels.remove(db,room,actor)
        with self.assertRaises(store.Conflict):send(request)
        with store.database(path,write=True) as db:
            self.assertEqual(channels.add(db,room),actor)
        with self.assertRaises(store.Conflict):send(request)

    def test_current_stay_recovers_committed_reply_after_parent_becomes_simulated(self):self.exercise(False)
    @skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated loopback PG')
    def test_current_stay_recovers_committed_reply_after_parent_becomes_simulated_postgres(self):self.exercise(True)
