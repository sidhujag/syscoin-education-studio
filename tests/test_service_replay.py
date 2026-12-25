"""An owner-visible service answer must not become fresh authority for a model."""
from tests import historical_delivery_fixture as historical_delivery
from unittest import TestCase

from studio import cloud_voice, org_chat, org_coordination, org_delivery, org_requests
from studio import org_dialogue, org_spoken, org_store as store
from tests import test_org_requests as fixture
from tests import seeded_roster


class ServiceReplay(TestCase):
    def setUp(self):
        self.f=f=fixture.Requests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.permit()
        q=f.ask()
        self.assertIn("queued",f.submit(f.offer(messages=[q]),question=q["id"]))
        # Explicitly settle a prior persisted receipt; never revive the old
        # hosted queue or perform a provider call to reconstruct it.
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_service_requests SET state='dispatch',deadline=?",(f.now+300,))
            row=db.execute("SELECT * FROM org_service_requests").fetchone()
            org_requests.report(db,row,f.now,"succeeded",spent=25,receipt="a"*64,
                response=store.compact({"state":"private-result"}))
            db.execute("UPDATE org_control SET enabled=0")
        self.report=f.rows("SELECT report FROM org_service_requests")[0][0]
        self.actor=fixture.ACTOR
        self.thread="dm:"+self.actor
        f.now+=3
        seeded_roster.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            # A matching title does not make another event a service result.
            ordinary=store.event(db,f.now,self.actor,"owner","Service request #1","Blue orchid.")
            self.normal=store.event(db,f.now,"owner","message","Question","How tall is it?",
                                    peer=self.actor,notify=True,reply_to=ordinary)
            self.follow=store.event(db,f.now,"owner","message","Question","Can I read it?",
                                    peer=self.actor,notify=True,reply_to=self.report)

    def test_chat_keeps_original_and_quote_while_worker_replays_only_ordinary_events(self):
        f=self.f
        f.revoke()
        with store.database(f.path) as db:
            page=org_chat.history(db,f.now,self.thread,owner=True)
            items={m["id"]:m for m in page["items"]}
            self.assertIn("private-result",items[self.report]["body"])
            self.assertIn("private-result",items[self.follow]["reply"]["body"])
            messages,_,_=historical_delivery.packet(db,self.actor,now=f.now)
            incoming={m["id"]:m for m in messages}
            self.assertEqual(incoming[self.normal]["answers"]["body"],"Blue orchid.")
            self.assertEqual(incoming[self.follow]["body"],"Can I read it?")
            self.assertNotIn("answers",incoming[self.follow])
            context=dict(messages=messages,contacts=[])
            org_chat.prepare(db,store.member(db,self.actor),context,now=f.now)
            for field in (context,org_coordination.recent(db,self.actor),
                          org_coordination.recent(db,self.actor,standup=True),
                          org_dialogue.rows(db,self.actor,f.now,direct=True)):
                self.assertNotIn("private-result",str(field))
                self.assertIn("Blue orchid.",str(field))
        self.assertEqual(f.calls,0)

    def test_private_voice_and_historical_read_do_not_rebroadcast_service_results(self):
        f=self.f
        # Even with the original grant, voice and general history are not result channels.
        call=dict(id=1,actor=self.actor,room="",dm_cursor=self.report-1)
        with store.database(f.path) as db:
            updates,through=org_spoken.incoming(db,call,f.now)
            self.assertEqual(through,self.follow)
            self.assertNotIn("private-result",str(updates))
            self.assertIn("Blue orchid.",str(updates))
            self.assertIn("Can I read it?",str(updates))
        f.revoke()
        f.update("UPDATE org_control SET enabled=0")
        with store.database(f.path) as db:
            who=store.member(db,self.actor)
            live=cloud_voice.setup(db,who,f.now,cloud_voice.MODEL)
            # A new private call may receive explicitly addressed updates via
            # its own current channel, not a central transcript reconstruction.
            for text in ("private-result","Blue orchid.","Can I read it?"):
                self.assertNotIn(text,str(live))
            lookup=cloud_voice._shared_search(db,who,"private-result",f.now,None)
            self.assertNotIn("private-result",str(lookup))
        self.assertEqual(f.calls,0)
