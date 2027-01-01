"""A worker's durable delivery cursor is separate from Studio read/reply state."""
from unittest import TestCase

from studio import organization, org_store, sdk
from tests import test_sdk
from tests.borrowed_fixture import borrow_fixture


class Events(TestCase):
    def setUp(self):
        self.fixture = fixture = borrow_fixture(self,test_sdk.Independent())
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

    def test_exact_stamps_only_need_inbox_fallback_for_incomplete_history(self):
        from unittest.mock import patch
        from studio import org_arrival_mail

        room=self.room(["coordinator",self.member])
        direct=self.dm("Which version is ready?")
        shared=self.post(room,"The release is ready.")
        hidden=self.dm("Another member's private request.",actor="coordinator")
        # An addressed, unread message without an authoring receipt can
        # qualify for delivery even when it cannot be reopened as history.
        with self.team.db() as db:
            pending=org_store.event(db,self.team.now,"owner","message","Question",
                                    "Review the token.",peer=self.member,notify=True)
        self.assertNotIn(pending,[m["id"] for m in self.client.history()["items"]])
        with patch.object(org_arrival_mail,"_incoming",wraps=org_arrival_mail._incoming) as inbox:
            page=self.client.events(after=0)
            self.assertEqual([e["id"] for e in page["events"]],[direct,shared,pending])
            inbox.assert_called_once()
            inbox.reset_mock()
            stamps=self.client.event_stamps([shared,direct])
            self.assertEqual(set(stamps),{direct,shared})
            inbox.assert_not_called()
            mixed=self.client.event_stamps([direct,shared,pending,hidden])
            self.assertEqual(set(mixed),{direct,shared,pending})
            self.assertEqual({key:mixed[key] for key in stamps},stamps)
            inbox.assert_called_once()

        self.act("remove_group",group_id=room,revision=1,members=[self.member])
        self.assertEqual(self.client.event_stamps([direct,shared]),{direct:stamps[direct]})
        self.act("add_group",group_id=room,revision=2,members=[self.member])
        latest=self.post(room,"New membership.",revision=3)
        self.assertEqual(set(self.client.event_stamps([shared,latest])),{latest})

    def test_ordinary_replay_poll_use_current_actor_and_selected_contacts(self):
        from unittest.mock import patch
        from studio import org_peer_access
        peer=self.lead.post(self.member,"Ordinary colleague update.",operation="scope-peer",
                            needs_reply=False)["result"]["event"]
        def full(db,now,actor,actors=(),*,read_only=False):
            return org_peer_access.Scope(db,now,actor,read_only=read_only)
        for paused in (False,True):
            if paused:
                self.team.share(False)
            with patch.object(org_peer_access.Scope,"current_actors",side_effect=full):
                expected=self.client.events(after=0),self.client.inbox()["result"]
                empty=self.client.events(after=peer)
            with patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as wide:
                actual=self.client.events(after=0),self.client.inbox()["result"]
                self.assertEqual(self.client.events(after=peer),empty)
            self.assertEqual(actual,expected)
            self.assertIn(peer,[x["id"] for x in actual[0]["events"]])
            self.assertIn(peer,[x["id"] for x in actual[1]["messages"]])
            self.assertTrue(actual[1]["contacts"])
            wide.assert_not_called()

    def test_signed_replay_seeks_unmarked_owner_mail_before_page_budget(self):
        from unittest.mock import patch
        from studio import org_arrival_mail, org_arrival_media, org_shared_work

        ids=[self.dm(f"Current plain caption {i}.") for i in range(32)]
        marked_ids=set(ids[::3])
        expected=[key for key in ids if key not in marked_ids]
        safe_page=self.client.events(after=0,limit=20)
        safe_stamps=self.client.event_stamps(ids)
        first=self.client.inbox()["result"]
        ordinary=first["messages"]
        following=self.client.inbox(mail_after=first["mail_after"])["result"]["messages"]
        with self.team.db() as db:
            for key in marked_ids:
                # Retained marker without a current attachment: the incoming
                # text-only guard still holds, but ordinary safe history is
                # a distinct projection and must not lose its caption.
                org_arrival_media.mark(db,key)
        with org_store.database(self.team.path) as db:
            who=org_store.member(db,self.member)
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                 (self.member,)).fetchone()
            ctl=org_shared_work.access(db)
            def replay(limit, candidates=None):
                return list(org_arrival_mail._incoming(db,self.team.now,who,applicant,ctl,
                    replay_after=0,replay_limit=limit,candidates=candidates))
            with patch.object(org_arrival_media,"_marked",wraps=org_arrival_media._marked) as marks:
                exact=replay(len(ids),ids)
            self.assertEqual([m["id"] for m in exact],expected)
            self.assertEqual([call.args[1] for call in marks.call_args_list if call.args[1]],[expected])
            with patch.object(org_arrival_media,"_marked",wraps=org_arrival_media._marked) as marks:
                page=replay(5)
            self.assertEqual(page,exact[:5])
            self.assertEqual([call.args[1] for call in marks.call_args_list if call.args[1]],[expected[:5]])
            self.assertTrue(all("media" not in item and "source" not in item for item in exact))
            text_only=list(org_arrival_mail._incoming(db,self.team.now,who,applicant,ctl))
            # Check the complete original messages, including the next eligible
            # captions that now fill the slots vacated by retained markers.
            eligible=[m for m in ordinary+following if m["id"] not in marked_ids]
            self.assertEqual(text_only,eligible[:len(ordinary)])
            self.assertEqual([m["id"] for m in text_only],expected[:12])
        # A preview-aware inbox has no current files for these retained
        # markers. Its ordinary caption and signed history stay unchanged.
        self.assertEqual(self.client.inbox()["result"]["messages"],ordinary)
        self.assertEqual(self.client.events(after=0,limit=20),safe_page)
        self.assertEqual(self.client.event_stamps(ids),safe_stamps)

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
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=%s AND kind='message' AND unread=1",
                                        (self.member,)).fetchone()[0],17)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_receipts WHERE action='events'").fetchone()[0],0)
        with fresh.store() as db:
            self.assertEqual(db.execute("SELECT through FROM arrival_event_cursor").fetchone()[0],ids[-1])
            # Only the position is stored, not the messages themselves.
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone())
        new=self.dm("New question after restart?")
        self.assertEqual([e["id"] for e in fresh.events()["events"]],[new])
        self.assertEqual(len(fresh.inbox()["result"]["messages"]),12)

    def test_replay_decorates_combined_page_without_inbox_reply_metadata(self):
        from unittest.mock import patch
        from studio import org_chat_sources, org_meet_chat, org_role_briefs

        room = self.room(["coordinator",self.member])
        first = self.dm("First statement.")
        amended = self.act("message",member_id=self.member,body="New statement.",
                           supersedes=first)["event_id"]
        group = self.act("group_message",group_id=room,revision=1,body="Please check.",
                         mentions=[self.member])["event_id"]
        contact = next(c for c in self.client.chat.contacts()["items"] if c["id"]=="coordinator")
        self.client.chat.preference(contact,"muted",operation="quiet")
        peer = self.lead.post(self.member,"Quiet question.",operation="quiet-peer",
                              needs_reply=True)["result"]["event"]
        inbox = self.client.inbox()["result"]
        owner = next(m for m in inbox["messages"] if m["id"]==amended)
        self.assertTrue(owner["source"])
        for limit in (1,3,20):
            with patch.object(org_meet_chat,"destination",wraps=org_meet_chat.destination) as meet, \
                 patch.object(org_role_briefs,"current",wraps=org_role_briefs.current) as brief, \
                 patch.object(org_chat_sources,"annotate",wraps=org_chat_sources.annotate) as annotate:
                page = self.client.events(after=0,limit=limit)
                meet.assert_not_called()
                brief.assert_not_called()
                annotate.assert_called_once()
            self.assertEqual(self.client.events(after=0,limit=limit),page)
        events = {e["id"]:e for e in self.client.events(after=0)["events"]}
        self.assertEqual(events[first]["superseded_by"],amended)
        self.assertEqual(events[amended]["supersedes"],first)
        self.assertIn(group,events)
        self.assertTrue(events[peer]["quiet"])
        self.assertEqual(self.client.inbox()["result"],inbox)
        self.client.reply(amended,"Checked.",source=owner["source"])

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

    def test_small_signed_page_continues_past_prior_stay_across_threads(self):
        room=self.room(["coordinator"])
        hidden=[self.post(room,f"Private pre-join post {i}.") for i in range(5)]
        self.act("add_group",group_id=room,revision=1,members=[self.member])
        direct=self.dm("Visible owner question?")
        shared=self.post(room,"Visible update in the same room.",revision=2)
        last=self.dm("Next visible owner question?")
        self.assertFalse(set(hidden)&set(self.client.event_stamps(hidden)))
        fresh=self.reopen()
        pages=list(fresh.event_pages(limit=1))
        self.assertEqual([item["id"] for page in pages for item in page["events"]],
                         [direct,shared,last])
        self.assertEqual([page["more"] for page in pages],[True,True,False])
        self.assertEqual(fresh.events(limit=1),pages[0])
        self.assertEqual(fresh.events(cursor=pages[0]["cursor"],limit=1),pages[1])
        for expected,page in zip((direct,shared,last),pages):
            self.assertEqual(self.reopen().acknowledge_events(page["cursor"]),expected)
        self.assertEqual(fresh.events(limit=20)["events"],[])
        self.assertEqual([item["id"] for item in fresh.events(after=0,limit=20)["events"]],
                         [direct,shared,last])

    def test_exact_inbox_stamps_batch_current_direct_directions(self):
        from unittest.mock import patch
        from studio import org_arrival_mail, org_replies, org_shared_work

        ids=[self.dm(f"Current owner question {i}.") for i in range(32)]
        direction=self.dm("Original source for a delegated question.",actor="coordinator")
        delegated=self.lead.post(self.member,"Check the current source.",operation="direct-replay-source",
                                 needs_reply=True)["result"]["event"]
        with self.team.db() as db:
            # Same private direction link as a delegated question. The
            # retained origin is not part of the recipient's message page.
            db.execute("UPDATE org_chat_routes SET question=%s WHERE event=%s AND member=%s",
                       (direction,delegated,self.member))
            self.assertEqual(org_replies.authority(db,delegated),{delegated,direction})
        ids.append(delegated)
        other=self.dm("Another member's private question.",actor="coordinator")
        ids.append(other)

        def scalar(db,now,rows):
            return {r["id"] for r in rows if org_arrival_mail._current(db,now,r["id"],r["reply_to"])}
        def sample():
            with org_store.database(self.team.path) as db:
                who=org_store.member(db,self.member)
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                     (self.member,)).fetchone()
                ctl=org_shared_work.access(db)
                def replay(candidates):
                    return list(org_arrival_mail._incoming(db,self.team.now,who,applicant,ctl,
                        replay_after=0,replay_limit=len(ids),candidates=candidates))
                with patch.object(org_arrival_mail,"_current_direct",side_effect=scalar):
                    expected=replay(ids)
                with patch.object(org_replies,"authorities",wraps=org_replies.authorities) as directions:
                    actual=replay(ids)
                self.assertEqual(actual,expected)
                self.assertEqual(len([call for call in directions.call_args_list
                                     if len(list(call.args[1]))>1]),1)
                with patch.object(org_arrival_mail,"_current_direct",side_effect=AssertionError(
                        "Normal cursor replay must keep scalar admission.")):
                    self.assertEqual(replay(None),actual)
                return [m["id"] for m in actual]

        self.assertEqual(sample(),ids[:-1])
        with patch.object(org_arrival_mail,"_current_direct",side_effect=scalar):
            expected=self.client.event_stamps(ids)
        self.assertEqual(self.client.event_stamps(ids),expected)
        # An explicit owner correction retires the old reply direction,
        # including a colleague's delegated question from that exact source.
        self.act("message",member_id="coordinator",body="Correct the original delegated direction.",
                 supersedes=direction)
        replacement=self.act("message",member_id=self.member,body="Current revised owner question?",
                             supersedes=ids[0])["event_id"]
        remaining=ids[1:-2]+[replacement]
        ids.append(replacement)
        self.assertEqual(sample(),remaining)
        with patch.object(org_arrival_mail,"_current_direct",side_effect=scalar):
            expected=self.client.event_stamps(ids)
        self.assertEqual(self.client.event_stamps(ids),expected)

    def test_paused_work_keeps_authorized_replay_and_conversation(self):
        key=self.dm("Original visible question?")
        page=self.client.events()
        self.team.share(False)
        next_key=self.dm("An update while paused.")
        self.dm("The coordinator alone sees this.",actor="coordinator")
        self.assertEqual([e["id"] for e in self.client.events(after=0)["events"]],[key,next_key])
        self.assertEqual([e["id"] for e in self.client.events(cursor=page["cursor"])["events"]],[next_key])
        result=self.client.post("coordinator","Still a conversation while paused.",operation=sdk.request_id())
        self.assertGreater(result["result"]["event"],next_key)
        # A passive SDK read still caches no message body.
        with self.client.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone())
        self.team.share(True)
        self.assertEqual(self.client.events(after=0)["events"][:1],page["events"])
        self.assertEqual(self.client.leave()["state"],"left")
        # An actual placement withdrawal (not pausing work) denies both reads.
        with self.assertRaises(ValueError):
            self.client.events(after=0)
        with self.assertRaises(ValueError):
            self.client.events(cursor=page["cursor"])

    def test_delivered_private_question_can_ack_original_page_after_reply(self):
        key=self.dm("Private owner question?")
        page=self.client.events()
        self.assertEqual([e["id"] for e in page["events"]],[key])
        msg,=self.client.inbox()["result"]["messages"]
        self.assertEqual(msg["id"],key)
        self.client.reply(key,"Checked.",source=msg["source"])
        # Authored, still-authorized conversation stays auditable after a reply.
        history=self.client.history()["items"]
        [original]=[row for row in history if row["id"]==key]
        self.assertEqual(original["text"],"Private owner question?")
        # The original signed page stays acknowledgeable locally without
        # sending a second response or changing the historical conversation.
        self.assertEqual(self.reopen().acknowledge_events(page["cursor"]),key)
        self.assertNotIn(key,[e["id"] for e in self.client.events()["events"]])
