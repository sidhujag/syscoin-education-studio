"""A worker's durable delivery cursor is separate from Studio read/reply state."""
from unittest import TestCase

from studio import organization, org_store, sdk
from tests import test_sdk


class Events(TestCase):
    def setUp(self):
        self.fixture = fixture = test_sdk.Independent()
        self.addCleanup(fixture.doCleanups)
        self.client = fixture.connect()
        self.team, self.lead = fixture.team, fixture.coordinator
        self.member = self.client.status()["member"]
        self.team.service.swarm.model_provider = "local"

    def act(self, action, **fields):
        self.team.now += 1
        with self.team.db() as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.team.service.swarm,
            dict(action=action,version=version,request_id=sdk.request_id(),**fields),now=self.team.now)

    def dm(self,text,actor=None):
        return self.act("message",member_id=actor or self.member,body=text)["event_id"]

    def room(self, members):
        return self.act("create_group",title="Workshop",members=members)["group_id"]

    def post(self, room, text, revision=1):
        return self.act("group_message",group_id=room,revision=revision,body=text)["event_id"]

    def reopen(self, transport=None):
        return sdk.Client(self.fixture.path, transport or self.team.exchange)

    def test_pages_lost_reply_restart_contiguous_ack_and_no_semantic_read(self):
        room = self.room(["coordinator",self.member])
        ids = []
        for i in range(17):
            ids.append(self.dm(f"Question number {i}?"))
            if i%4==0:
                ids.append(self.post(room,f"Shared update number {i}."))
        self.dm("Other seat private message","coordinator")
        def lost(request):
            self.team.exchange(request)
            raise TimeoutError("Response lost")
        with self.assertRaises(TimeoutError):
            self.reopen(lost).events(limit=7)
        fresh = self.reopen()
        pages = list(fresh.event_pages(limit=7))
        self.assertGreater(len(pages),2)
        self.assertEqual([e["id"] for p in pages for e in p["events"]],ids)
        self.assertTrue(all(p["more"] for p in pages[:-1]))
        self.assertFalse(pages[-1]["more"])
        self.assertEqual(fresh.events(limit=7)["events"],pages[0]["events"])
        with self.assertRaises(ValueError):
            fresh.acknowledge_events(pages[1]["cursor"])
        for p in pages:
            last=p["events"][-1]["id"]
            self.assertEqual(self.reopen().acknowledge_events(p["cursor"]),last)
            self.assertEqual(self.reopen().acknowledge_events(p["cursor"]),last)
        self.assertEqual(self.reopen().events()["events"],[])
        self.assertEqual([e["id"] for e in self.reopen().events(after=0)["events"]],ids[:20])
        with self.team.db() as db:
            # Delivery ACK is private, and does not change pending owner questions.
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=? AND kind='message' AND unread=1",
                                        (self.member,)).fetchone()[0],17)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_receipts WHERE action='events'").fetchone()[0],0)
        with fresh.store() as db:
            self.assertEqual(db.execute("SELECT through FROM arrival_event_cursor").fetchone()[0],ids[-1])
            # Only the position is stored, not the messages themselves.
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone())
        new=self.dm("New question after restart?")
        self.assertEqual([e["id"] for e in fresh.events()["events"]],[new])
        self.assertEqual(len(fresh.inbox()["result"]["messages"]),12)

    def test_current_membership_and_cursor_are_not_transferable(self):
        room=self.room(["coordinator"])
        before=self.post(room,"Before the member joined.")
        self.act("add_group",group_id=room,revision=1,members=[self.member])
        included=self.post(room,"After the member joined.",revision=2)
        owner=self.dm("Private owner question?")
        other=self.dm("Private message for coordinator?","coordinator")
        page=self.client.events(limit=1)
        self.assertEqual([e["id"] for e in page["events"]],[included])
        self.assertTrue(page["more"])
        with self.assertRaises(ValueError):
            self.lead.events(cursor=page["cursor"])
        with self.assertRaises(ValueError):
            self.lead.acknowledge_events(page["cursor"])
        tampered=page["cursor"][:-3]+"AAA"
        with self.assertRaises(ValueError):
            self.client.events(cursor=tampered)
        with self.assertRaises(ValueError):
            self.client.acknowledge_events(tampered)
        # No cached prior page may disclose the room after membership changes.
        self.act("remove_group",group_id=room,revision=2,members=[self.member])
        self.assertEqual([e["id"] for e in self.client.events(after=0)["events"]],[owner])
        self.act("add_group",group_id=room,revision=3,members=[self.member])
        newest=self.post(room,"New stay only.",revision=4)
        current=[e["id"] for e in self.client.events(after=0)["events"]]
        self.assertEqual(current,[owner,newest])
        self.assertNotIn(before,current)
        self.assertNotIn(included,current)
        self.assertNotIn(other,current)

    def test_scope_revoked_denies_replay_and_does_not_cache_body(self):
        self.dm("Original visible question?")
        page=self.client.events()
        self.team.share(False)
        with self.assertRaises(ValueError):
            self.client.events(after=0)
        with self.assertRaises(ValueError):
            self.client.events(cursor=page["cursor"])
        self.team.share(True)
        self.assertEqual(self.client.events(after=0)["events"],page["events"])

    def test_delivered_private_question_can_ack_original_page_after_reply(self):
        key=self.dm("Private owner question?")
        page=self.client.events()
        self.assertEqual([e["id"] for e in page["events"]],[key])
        msg,=self.client.inbox()["result"]["messages"]
        self.assertEqual(msg["id"],key)
        self.client.reply(key,"Checked.",source=msg["source"])
        # The stricter historical privacy policy remains unchanged.
        self.assertNotIn(key,[e["id"] for e in self.client.history()["items"]])
        # The original signed page stays acknowledgeable locally, without
        # reopening its now-hidden content or sending a second response.
        self.assertEqual(self.reopen().acknowledge_events(page["cursor"]),key)
        self.assertNotIn(key,[e["id"] for e in self.client.events()["events"]])
