"""The exact signed service receipt is private; ordinary conversation is separate."""
from unittest import TestCase

from tests import historical_delivery_fixture
from studio import agent_messages, cloud_learning, cloud_voice, org_chat
from studio import org_dialogue, org_spoken, org_store as store
from tests import test_peer_services


class ServiceReplay(TestCase):
    def setUp(self):
        self.f=f=test_peer_services.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.prepare()
        self.request=f.call(f.request)
        self.assertTrue(f.tick())
        self.result=f.call(f.lookup)
        self.assertEqual(self.result["response"],{"state":"worker-only"})
        f.transport.assert_called_once()
        self.actor=f.actor
        self.thread="dm:"+self.actor
        f.w.now+=3
        with f.w.db(write=True) as db:
            # An independent ordinary answer can have a similar title without
            # becoming the private service's result.
            ordinary=store.event(db,f.w.now,self.actor,"owner","Service request","Blue orchid.")
            self.normal=store.event(db,f.w.now,"owner","message","Question","How tall is it?",
                                    peer=self.actor,notify=True,reply_to=ordinary)

    def test_exact_receipt_is_private_to_current_actor_not_chat_replay(self):
        f=self.f
        f.denied(f.lookup,index=1)
        self.assertEqual(f.call(f.request),self.result)
        with f.w.db() as db:
            page=org_chat.history(db,f.w.now,self.thread,owner=True)
            items={m["id"]:m for m in page["items"]}
            self.assertEqual(items[self.normal]["reply"]["body"],"Blue orchid.")
            owner=cloud_learning.view(db,f.w.now,deployment=f.deployment)
            for value in (page,owner,historical_delivery_fixture.recent(db,self.actor),
                          historical_delivery_fixture.recent(db,self.actor,standup=True),
                          org_dialogue.rows(db,self.actor,f.w.now,direct=True)):
                self.assertNotIn("worker-only",str(value))
                self.assertNotIn("private-input",str(value))
        messages=agent_messages.poll(f.w.reopen(0),f.w.transport)["result"]["messages"]
        self.assertIn("How tall is it?",str(messages))
        self.assertNotIn("worker-only",str(messages))
        page=agent_messages.events(f.w.reopen(0),f.w.transport,after=self.normal-1)
        self.assertIn("How tall is it?",str(page))
        self.assertNotIn("worker-only",str(page))
        f.revoke()
        self.assertNotIn("response",f.call(f.lookup))
        self.assertEqual(f.usage(),(25,0,1))
        f.transport.assert_called_once()

    def test_private_voice_and_shared_search_do_not_rebroadcast_service_results(self):
        f=self.f
        # Even with the original grant, voice and general history are not result channels.
        call=dict(id=1,actor=self.actor,room="",dm_cursor=self.normal-1)
        with f.w.db() as db:
            updates,through=org_spoken.incoming(db,call,f.w.now)
            self.assertEqual(through,self.normal)
            self.assertNotIn("worker-only",str(updates))
            self.assertIn("Blue orchid.",str(updates))
            self.assertIn("How tall is it?",str(updates))
        f.revoke()
        f.share(False)
        with f.w.db() as db:
            who=store.member(db,self.actor)
            live=cloud_voice.setup(db,who,f.w.now,cloud_voice.MODEL)
            for text in ("worker-only","Blue orchid.","How tall is it?"):
                self.assertNotIn(text,str(live))
            lookup=cloud_voice._shared_search(db,who,"worker-only",f.w.now,None)
            self.assertNotIn("worker-only",str(lookup))
        f.transport.assert_called_once()
