"""Apps against real channel, discussion, owner DM and independent mailbox writers."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail, org_app_chat as chat, org_chat, org_meet_chat, org_people_view
from studio import org_arrival_media, org_channel_media
from studio import org_people, org_replies, org_spoken, org_store as store, org_updates
from studio.client_dialogue import MAIL_PAGE
from tests.borrowed_fixture import setup_fixture
from tests import test_org_people_chat as setup
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import unvalidated_fks


_SOURCE = "private_result_001"
_SUMMARY = "@Leo Grey publish the result? @owner"
_LABELS = ["Monday", "Thursday"]


class Hub:
    """Only the installation and completed provider receipt are synthetic."""
    def __init__(self, actors):
        self.enabled = set(actors)
        self.invoke = set(actors)
        self.present = set(actors)
        self.follow = {}
        self.data = dict(count=0, options=_LABELS)
        self.summary = _SUMMARY

    def read(self):
        # History now resolves the directory lazily, only for visible cards.
        return self

    def card_source(self, db, now, actor, app, revision, source, *, published=False):
        if (app == "desk" and revision == "rev" and source == _SOURCE and actor in self.present
                and (published or actor in self.enabled)):
            return dict(name="Bookings", provider="Lab", summary=self.summary, data=self.data,
                        tool="openings", updated=123)

    def access(self, db, now, actor, app):
        return SimpleNamespace(install=SimpleNamespace(profile={"revision": "rev"}),
            enabled=actor in self.enabled, authority=(actor, app),
            permits=lambda kind, tool: tool == "openings" and actor in
                (self.invoke if kind == "invoke" else self.present))

    def subscriptions(self, db, now, actor):
        return {"desk": self.follow[actor]} if actor in self.follow and actor in self.enabled else {}

    def card_revisions(self, db):
        return {"desk": "rev"}

    def policy(self, db, now, actor):
        return actor in self.enabled, actor in self.invoke, sorted(self.present)


class AppChat(TestCase):
    def setUp(self):
        self.room = room = setup_fixture(self,setup.HumanChat())
        self.p, self.guest, self.agent = room.p, room.actor, room.t.member
        self.hub = Hub(["owner", self.guest, self.agent])
        self.main = dict(thread=room.thread, root=0)
        self.dm = dict(thread="owner:" + self.agent, root=0)

    def call(self, actor, action, **fields):
        with store.database(self.p.path, write=action in ("share", "vote")) as db:
            return chat.dispatch(db, self.p.now, self.hub, actor, dict(action=action, **fields))

    def prepare(self, actor, dest, *, mode="live", request="share_result_0001"):
        fields = dict(app="desk", revision="rev", source=_SOURCE, destination=dest)
        preview = self.call(actor, "preview", **fields)
        self.assertEqual(preview["title"], self.hub.summary)
        return dict(**fields, stamp=preview["stamp"], mode=mode, request_id=request)

    def post(self, actor, dest, **kwargs):
        return self.call(actor, "share", **self.prepare(actor, dest, **kwargs))["item"]

    def shared(self, actor, destination, **fields):
        return self.call(actor, "shared", destination=destination, **fields)["items"]

    def vote(self, actor, card, choice, request="vote_request_001"):
        return self.call(actor, "vote", event=card["event"], stamp=card["stamp"], choice=choice,
                         request_id=request)["item"]

    def hint(self, actor):
        with store.database(self.p.path) as db:
            return chat.stamp(db, self.p.now, self.hub, actor, self.room.room if actor != "owner" else None)

    def test_owner_shares_are_passive_and_private_by_default(self):
        share = self.prepare("owner", self.main)
        self.assertEqual(self.shared(self.agent, self.main), [])
        self.assertFalse(self.room.poll())
        with store.database(self.p.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards").fetchone()[0],0)
        card = self.call("owner", "share", **share)["item"]
        self.p.path = self.p.service.swarm.db_path = reopen_workspace(self,self.p.path)
        self.assertEqual(self.call("owner", "share", **share)["item"], card)
        self.assertRaises(store.Conflict, self.call, "owner", "share", **dict(share, mode="snapshot"))
        first = self.hint(self.guest)
        private = self.post("owner", self.dm, request="share_result_0002", mode="snapshot")
        self.assertEqual(self.hint(self.guest), first)
        self.assertEqual(self.shared(self.agent, self.dm)[0]["event"], private["event"])
        self.assertRaises(store.Conflict, self.shared, self.guest, self.dm)
        self.assertRaises(store.Conflict, self.vote, "owner", private, 0)
        self.assertEqual(self.room.poll(), [])
        with self.p.db() as db:
            self.assertFalse(org_replies.pending(db, self.p.now))
            self.assertFalse(list(db.execute("SELECT * FROM org_turns")))
            rows = list(db.execute("SELECT body,unread FROM org_events WHERE id>=%s", (card["event"],)))
            self.assertEqual([tuple(r) for r in rows], [(chat._BODY, 0)] * 2)
            self.assertFalse(unvalidated_fks(db))

    def test_human_listeners_refresh_without_automatic_worker_wakes(self):
        for actor, dest, listeners in [("owner", self.main, {self.guest: "chat"}),
                                       (self.guest, self.main, {self.guest: "chat"}),
                                       ("owner", self.dm, {})]:
            share = self.prepare(actor, dest, request="share_message_00"+str(len(listeners)))
            with self.p.db() as db:
                watch = org_updates.watch(db)
                chat.dispatch(db, self.p.now, self.hub, actor, dict(action="share", **share))
                self.assertEqual(org_updates.collect(db, watch), ("chat", listeners))
        self.assertEqual(self.room.t.wake(), "idle")
        self.assertFalse(self.room.t.runs())
        # An ordinary message with identical words remains a real message.
        with self.p.db() as db:
            watch = org_updates.watch(db)
            store.event(db, self.p.now, "owner", "message", "Question", chat._BODY, peer=self.agent, notify=True)
            self.assertEqual(org_updates.collect(db, watch), ("chat", {self.agent: "chat"}))

    def test_pending_signed_question_survives_unrelated_shares(self):
        key = self.room.t.owner(body="Did the build pass?")["event_id"]
        original, = self.room.poll()
        self.post("owner", self.dm)
        self.post(self.guest, self.main)
        self.assertEqual(self.room.poll(), [original])
        for _ in range(2):
            agent_arrival_mail.deliver(self.room.t.a, key, "Build passed.", self.p.exchange)
        self.assertFalse(self.room.poll())
        history = self.room.t.history()
        self.assertEqual([msg["body"] for msg in history], [original["body"], chat._BODY, "Build passed."])
        self.assertEqual(history[-1]["answers"], [key])
        self.assertNotIn(_SUMMARY, str(history))

    def test_sharing_cannot_turn_a_group_check_into_a_private_follow_up(self):
        question = self.room.t.owner(member_id="coordinator", body="Check availability?")["event_id"]
        with self.p.db() as db:
            data = dict(group_id=self.room.room, revision=2, body="@Leo Grey Which day?")
            key = org_chat.post(db, self.p.now, data, actor="coordinator", question=dict(event=question))["event_id"]
        dest = dict(self.main, root=key, reply_to=key)
        self.assertRaisesRegex(store.Conflict, "onward", self.prepare, self.agent, dest)
        self.assertEqual([m["id"] for m in self.room.poll()], [key])
        self.assertEqual(len(self.room.t.history(self.room.thread)), 1)

    def test_live_appends_skip_cards_without_hiding_later_human_traffic(self):
        for n in range(7):
            self.post("owner", self.dm, request=f"voice_share_000{n}")
        with self.p.db() as db:
            org_spoken.install(db)
            call = dict(id=1, actor=self.agent, room="", dm_cursor=0)
            self.assertEqual(org_spoken.incoming(db, call, self.p.now), ([], None))
            key = store.event(db, self.p.now, "owner", "message", "Question", chat._BODY, peer=self.agent)
            events, through = org_spoken.incoming(db, call, self.p.now)
            self.assertEqual(through, key)
            item, = events
            self.assertIn(chat._BODY, item["content"])
            self.assertNotIn(_SUMMARY, item["content"])

    def test_unrelated_app_card_never_consumes_signed_owner_message(self):
        # An independent recipient sees only the owner's explicit DM, even
        # when a card is inserted between polling and signed delivery.
        self.room.t.owner(body="Earlier discussion")
        from studio import agent_arrival_mail as mail
        ticket = self.room.t.owner(body="What should we check now?")["event_id"]
        first = self.post("owner",self.dm,mode="snapshot",request="before_owner_answer")
        inbox = mail.poll(self.room.t.a,self.p.exchange)["result"]["messages"]
        self.assertIn(ticket,[row["id"] for row in inbox])
        self.assertNotIn(first["event"],[row["id"] for row in inbox])
        self.post("owner",self.dm,mode="snapshot",request="during_owner_answer")
        before = len(self.p.sent)
        receipt = mail.deliver(self.room.t.a,ticket,"Check build status.",self.p.exchange)
        self.assertEqual(mail.deliver(self.room.t.a,ticket,"Check build status.",self.p.exchange),receipt)
        self.assertNotIn(_SUMMARY,str(self.p.sent[before:]))
        self.assertNotIn(chat._BODY,str(self.p.sent[before:]))
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers WHERE message=%s",(ticket,)).fetchone()[0],1)

    def test_live_vote_replay_retraction_and_filtered_updates(self):
        a = self.post("owner", self.main)
        b, = self.shared(self.guest, self.main)
        self.assertEqual(self.call(self.agent, "updates")["items"], [])
        self.hub.follow[self.agent] = 0
        before = self.call(self.agent, "updates")
        self.assertEqual(len(before["items"]), 1)
        stamp = self.hint(self.guest)
        v = self.vote("owner", a, 0)
        self.assertNotEqual(stamp, self.hint(self.guest))
        self.assertEqual(v["counts"], [1, 0])
        self.assertRaises(ValueError, self.vote, self.guest, b, False)
        self.assertRaises(store.Conflict, self.vote, "owner", a, 1, "second_vote_request")
        w = self.vote(self.guest, b, 1)
        self.assertEqual(w["counts"], [1, 1])
        self.assertEqual(self.vote(self.guest, b, 1), w)
        self.assertRaises(store.Conflict, self.vote, self.guest, b, 0)
        self.assertEqual(self.vote("owner", v, None, "owner_retraction")["counts"], [0, 1])
        page = self.call(self.agent, "updates", after=before["after"])
        self.assertEqual([i["event"] for i in page["items"]], [a["event"]])
        self.assertEqual(page["items"][0]["counts"], [0, 1])
        self.assertIsNone(page["items"][0]["choice"])
        self.assertEqual(self.call(self.agent, "updates", after=page["after"])["items"], [])
        self.assertEqual(len(self.room.t.history(self.room.thread)), 1)

    def test_member_thread_event_and_source_rechecked_on_every_surface(self):
        root = self.room.post()["event_id"]
        dest = dict(self.main, root=root)
        card = self.post(self.guest, dest)
        self.assertEqual(card["author"], "Sam Miller")
        event = card["event"]
        self.assertEqual(self.shared("owner", self.main, events=[event]), [])
        self.assertEqual(self.shared(self.agent, dest, events=[event])[0]["event"], event)
        with self.p.db() as db:
            page = org_people_view.conversation(db, self.p.now, self.guest, self.room.room, root=root)
            items = [page["root"], *page["items"]]
            chat.decorate(db, self.p.now, self.hub, self.guest, items)
            self.assertNotIn("app_card", items[0])
            self.assertEqual(items[1]["app_card"], card)
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)", (root, self.p.now+90))
            chat.decorate(db, self.p.now, self.hub, self.guest, items)
            self.assertNotIn("app_card", items[1])
        self.hub.follow["owner"] = 0
        self.assertEqual(self.call("owner", "updates")["items"], [])
        self.assertRaises(store.Conflict, self.vote, self.guest, card, 0)

    def test_pre_join_hidden_branch_and_changed_preview(self):
        old = self.room.post()["event_id"]
        preview = self.prepare("owner", self.main)
        guest = self.room.add(self.room.room, 2, "Jo Lane", "jo@example.org")
        self.assertRaises(store.Conflict, self.call, "owner", "share", **preview)
        dest = dict(self.main, root=old)
        prior = self.hint(guest)
        share = self.prepare("owner", dest)
        with self.p.db() as db:
            watch = org_updates.watch(db)
            chat.dispatch(db, self.p.now, self.hub, "owner", dict(action="share", **share))
            self.assertEqual(org_updates.collect(db, watch), ("chat", {self.guest: "chat"}))
        with patch.object(org_people, "channels", side_effect=AssertionError("No full channel list per room")):
            self.assertEqual(self.hint(guest), prior)
            self.assertNotEqual(self.hint(self.guest), prior)
        self.assertRaises(store.Conflict, self.shared, guest, dest)
        self.hub.follow[guest] = 0
        self.hub.enabled.add(guest)
        self.assertEqual(self.call(guest, "updates")["items"], [])
        self.assertEqual(self.shared(guest, self.main), [])

    def test_invalidated_discussion_index_reads_the_new_native_reply(self):
        root = self.room.post()["event_id"]
        dest = dict(self.main, root=root)
        with self.p.db() as db:
            db.execute("UPDATE org_discussion_rooms SET dirty=1 WHERE thread=%s", (self.room.thread,))
        card = self.post("owner", dest)
        self.assertEqual(self.shared(self.guest, dest)[0]["event"], card["event"])
        self.p.path = self.p.service.swarm.db_path = reopen_workspace(self,self.p.path)
        self.assertEqual(self.shared(self.agent, dest)[0]["event"], card["event"])

    def test_rejoin_never_revives_post_or_vote(self):
        other = self.room.create("Second room")
        self.room.add(other, 1)  # Preserve the same account across the departure.
        own = self.prepare(self.guest, self.main)
        post = self.call(self.guest, "share", **own)["item"]
        self.assertEqual(self.vote(self.guest, post, 0)["counts"], [1, 0])
        self.room.change(self.room.room, 2, action="remove", id=self.guest)
        self.assertRaises(PermissionError, self.shared, self.guest, self.main)
        self.assertEqual(self.shared("owner", self.main), [])
        self.assertEqual(self.room.add(self.room.room, 3), self.guest)
        self.assertEqual(self.shared(self.guest, self.main), [])
        self.assertRaises(store.Conflict, self.call, self.guest, "share", **own)
        self.assertRaises(store.Conflict, self.vote, self.guest, post, 0)
        self.assertEqual(self.shared("owner", self.main), [])

    def test_signed_group_only_answers_visible_question_and_never_broadcasts(self):
        self.assertRaises(store.Conflict, self.prepare, self.agent, self.main)
        root = self.room.post()["event_id"]
        a = self.room.post("@Leo Grey Which day?", "a", reply_to=root)["event_id"]
        b = self.room.post("@Leo Grey Other day?", "b", reply_to=root)["event_id"]
        dest = dict(self.main, root=root)
        self.assertRaises(store.Conflict, self.prepare, self.agent, dest)
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(dest, reply_to=root))
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(self.main, root=b))
        share = self.prepare(self.agent, dict(dest, reply_to=b))
        result = self.call(self.agent, "share", **share)
        self.assertEqual(self.call(self.agent, "share", **share), result)
        self.assertEqual([m["id"] for m in self.room.poll()], [a])
        answer = self.room.t.history(self.room.thread)[-1]
        self.assertEqual((answer["reply_to"], answer["answers"]), (b, [b]))
        self.assertEqual(result["item"]["event"], answer["id"])
        self.assertEqual(self.shared(self.guest, dest)[0]["author"], "Leo Grey")
        self.assertEqual(self.shared("owner", dest)[0]["event"], answer["id"])
        self.p.share(False)
        self.assertRaises(store.Conflict, self.call, self.agent, "share", **share)

    def test_second_eligible_question_beyond_mail_page_blocks_implicit_share(self):
        def ask(body, **fields):
            return self.room.t.owner("group_message", group_id=self.room.room, revision=2,
                                     body="@Leo Grey " + body, **fields)["event_id"]

        first = ask("Which day?")
        dest = dict(self.main, root=first)
        approved = self.prepare(self.agent, dest)
        for n in range(MAIL_PAGE-1):
            ask(f"What about release {n}?")
        self.assertEqual(self.prepare(self.agent, dest), approved)
        last = ask("Which time?", reply_to=first)
        self.assertNotIn(last, [m["id"] for m in self.room.poll()])
        with patch.object(org_replies, "pending", wraps=org_replies.pending) as pending:
            self.assertRaises(store.Conflict, self.prepare, self.agent, dest)
            # One room status query and one mailbox pass, not a pass per question.
            self.assertLessEqual(pending.call_count, 2)
        self.assertRaises(store.Conflict, self.call, self.agent, "share", **approved)
        self.post(self.agent, dict(dest, reply_to=last))
        self.assertEqual(self.room.t.history(self.room.thread)[-1]["answers"], [last])
        self.assertEqual(self.prepare(self.agent, dest), approved)

    def test_implicit_group_uses_only_this_thread_even_behind_owner_mail(self):
        for n in range(MAIL_PAGE):
            self.room.post(f"@Leo Grey Check release {n}?", str(n))
        root = self.room.post("Window plan")["event_id"]
        target = self.room.post("@Leo Grey Which time?", "time", reply_to=root)["event_id"]
        dest = dict(self.main, root=root)
        share = self.prepare(self.agent, dest)
        private = self.room.t.owner(body="Did the build pass?")["event_id"]
        image = self.room.post("@Leo Grey Which image?", "photo", reply_to=root)["event_id"]
        with self.p.db() as db:
            org_channel_media.share(db, image)
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(dest, reply_to=image))
        self.assertEqual(self.prepare(self.agent, dest), share)
        self.call(self.agent, "share", **share)
        self.assertEqual(self.room.t.history(self.room.thread)[-1]["answers"], [target])
        self.assertEqual([m["id"] for m in self.room.poll()], [private])

    def test_implicit_dm_excludes_meet_and_private_media_before_paging(self):
        for n in range(MAIL_PAGE):
            event = self.room.t.owner(body=f"Meet question {n}?")["event_id"]
            with self.p.db() as db:
                org_meet_chat.queue(db, self.p.now, self.agent, event, "a"*20)
        target = self.room.t.owner(body="Did the build pass?")["event_id"]
        self.assertNotIn(target, [m["id"] for m in self.room.poll()])
        share = self.prepare(self.agent, self.dm)
        image = self.room.t.owner(body="Which image?")["event_id"]
        with self.p.db() as db:
            org_arrival_media.mark(db, image)
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(self.dm, reply_to=image))
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(self.dm, reply_to=event))
        self.assertEqual(self.prepare(self.agent, self.dm), share)
        other = self.room.t.owner(body="Which release needs review?")["event_id"]
        self.assertRaises(store.Conflict, self.call, self.agent, "share", **share)
        self.post(self.agent, dict(self.dm, reply_to=other), request="answer_other_0001")
        self.call(self.agent, "share", **share)
        self.assertEqual(self.room.t.history()[-1]["answers"], [target])
        self.assertEqual(len(self.room.poll()), MAIL_PAGE)

    def test_signed_dm_exact_answer_only_once(self):
        a = self.room.t.owner(body="Which day?")["event_id"]
        b = self.room.t.owner(body="What else?")["event_id"]
        self.assertRaises(store.Conflict, self.prepare, self.agent, self.dm)
        self.assertRaises(store.Conflict, self.prepare, self.agent, dict(self.dm, thread="owner:coordinator"))
        choice = dict(self.dm, reply_to=a)
        share = self.prepare(self.agent, choice)
        result = self.call(self.agent, "share", **share)
        self.p.path = self.p.service.swarm.db_path = reopen_workspace(self,self.p.path)
        self.assertEqual(self.call(self.agent, "share", **share), result)
        self.assertEqual([m["id"] for m in self.room.poll()], [b])
        self.assertEqual(self.room.t.history()[-1]["answers"], [a])
        self.assertRaises(store.Conflict, self.prepare, self.agent, choice)
        self.assertEqual(self.shared("owner", self.dm)[0]["event"], result["item"]["event"])

    def test_enable_hint_only_for_permitted_snapshot_with_details(self):
        self.post("owner", self.main, mode="snapshot")
        self.hub.enabled.remove(self.guest)
        card, = self.shared(self.guest, self.main)
        self.assertIs(card.get("can_enable"), True)
        self.assertNotIn("data", card)
        self.hub.invoke.remove(self.guest)
        denied, = self.shared(self.guest, self.main)
        self.assertNotIn("data", denied)
        self.assertNotIn("can_enable", denied)
        self.assertNotEqual(denied["stamp"], card["stamp"])
        self.hub.invoke.add(self.guest)
        self.hub.enabled.add(self.guest)
        opened, = self.shared(self.guest, self.main)
        self.assertEqual(opened["data"], self.hub.data)
        self.assertNotIn("can_enable", opened)

    def test_text_only_snapshot_never_promises_unavailable_details(self):
        self.hub.data = None
        self.post("owner", self.main, mode="snapshot")
        self.hub.enabled.remove(self.guest)
        card, = self.shared(self.guest, self.main)
        self.assertNotIn("can_enable", card)
        self.assertNotIn("data", card)

    def test_grant_recheck_and_plain_fallback(self):
        share = self.prepare("owner", self.main)
        self.hub.summary = "A different receipt"
        self.assertRaises(store.Conflict, self.call, "owner", "share", **share)
        self.hub.summary = _SUMMARY
        card = self.call("owner", "share", **share)["item"]
        self.hub.enabled.remove("owner")
        self.assertEqual(self.call("owner", "share", **share)["item"]["summary"], _SUMMARY)
        self.hub.invoke.remove(self.agent)
        for actor in ("owner", self.agent):
            plain, = self.shared(actor, self.main)
            self.assertEqual(plain["summary"], _SUMMARY)
            self.assertFalse(set(plain) & {"data", "choices", "counts", "choice"})
            self.assertRaises(store.Conflict, self.vote, actor, plain, 0)
        self.hub.present.remove("owner")
        self.assertRaises(store.Conflict, self.call, "owner", "share", **share)
        self.assertEqual(self.shared(self.guest, self.main), [])
        self.assertRaises(store.Conflict, self.vote, self.guest, card, 0)

    def test_rollback_after_native_post_aborts_delivery_and_refresh_hint(self):
        question = self.room.post("@Leo Grey Status?")["event_id"]
        share = self.prepare(self.agent, dict(self.main, root=question))
        original = self.hub.card_source
        self.hub.card_source = lambda *args, published=False: None if published else original(*args)
        with self.p.db() as db:
            watch = org_updates.watch(db)
            self.assertRaises(store.Conflict, chat.dispatch, db, self.p.now, self.hub, self.agent,
                              dict(action="share", **share))
            self.assertEqual(org_updates.collect(db, watch), ("", {}))
        with store.database(self.p.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards").fetchone()[0],0)
        self.assertEqual([m["id"] for m in self.room.poll()], [question])
        self.assertEqual(len(self.room.t.history(self.room.thread)), 1)

    def test_chat_only_owner_question_cannot_become_a_meet_reply(self):
        key = self.room.t.owner(body="First window?")["event_id"]
        share = self.prepare(self.agent, dict(self.dm, reply_to=key))
        with self.p.db() as db:
            # Also keep a missed or superseded Meet delivery out of private app mail.
            org_meet_chat.queue(db, self.p.now, self.agent, key, "a"*20)
        self.assertRaises(store.Conflict, self.call, self.agent, "share", **share)
        self.assertEqual([m["id"] for m in self.room.poll()], [key])
        self.assertEqual(len(self.room.t.history()), 1)

    def test_old_receipts_do_not_reopen_agent_history_across_room_stays(self):
        card = self.post("owner", self.main)
        first, = self.shared(self.agent, self.main)
        self.vote(self.agent, first, 0)
        self.hub.follow[self.agent] = 0
        for action, revision in [("remove_group", 2), ("add_group", 3)]:
            self.room.t.owner(action, members=[self.agent], group_id=self.room.room, revision=revision)
            self.assertRaises(store.Conflict, self.vote, self.agent, first, 0)
            self.assertEqual(self.call(self.agent, "updates")["items"], [])
        self.assertEqual(self.shared(self.agent, self.main), [])
        self.assertEqual(self.shared("owner", self.main)[0]["counts"], [0, 0])
        fresh = self.post("owner", self.main, request="more_post_000001")
        self.assertNotEqual(fresh["event"], card["event"])
        self.assertEqual([c["event"] for c in self.shared(self.agent, self.main)], [fresh["event"]])

    def test_updates_do_not_backfill_and_page_beyond_hidden_changes(self):
        # Old cards stay deliberately readable. A new subscription starts now.
        old = self.post("owner", self.main)
        self.hub.follow[self.guest] = 1
        self.assertEqual(self.call(self.guest, "updates")["items"], [])
        for n in range(14):
            self.post("owner", self.dm, request=f"hidden_request_{n:03d}")
        ids = [self.post("owner", self.main, request=f"public_request_{n:03d}")["event"] for n in range(13)]
        first = self.call(self.guest, "updates")
        self.assertTrue(first["more"])
        self.assertEqual([c["event"] for c in first["items"]], ids[:12])
        second = self.call(self.guest, "updates", after=first["after"])
        self.assertFalse(second["more"])
        self.assertEqual([c["event"] for c in second["items"]], ids[12:])
        self.vote("owner", old, 1)
        last = self.call(self.guest, "updates", after=second["after"])
        self.assertEqual([c["event"] for c in last["items"]], [old["event"]])
        page = self.call(self.guest, "shared", destination=self.main, query="LAB openings")
        self.assertEqual([c["event"] for c in page["items"]], ids[:0:-1])
        self.assertEqual([c["event"] for c in self.shared(self.guest, self.main, cursor=page["next"])],
                         [ids[0], old["event"]])
        self.assertEqual(self.shared(self.guest, self.main, query="not here"), [])
        self.assertEqual(self.shared(self.guest, self.main, events=[]), [])

    def test_raw_candidate_pages_keep_hidden_batches_and_tied_sequence_keys(self):
        self.hub.follow[self.guest]=0
        hidden=[self.post("owner",self.main,request=f"invalid_source_{i:03d}")["event"] for i in range(29)]
        with self.p.db() as db:
            # Retained raw cards may no longer match their exact chat source.
            db.execute("UPDATE org_events SET body='Edited source' WHERE id = ANY(%s::bigint[])",(hidden,))
        self.assertEqual(self.call(self.guest,"updates"),dict(items=[],after=0,more=False))
        visible=[self.post("owner",self.main,request=f"valid_source_{i:03d}")["event"] for i in range(14)]
        first=self.call(self.guest,"updates")
        self.assertEqual([r["event"] for r in first["items"]],visible[:12])
        self.assertTrue(first["more"])
        second=self.call(self.guest,"updates",after=first["after"])
        self.assertEqual([r["event"] for r in second["items"]],visible[12:])
        self.assertFalse(second["more"])
        # Sequence zero is shared by native interactive sources. Exercise
        # the raw cursor directly with tied retained card keys and invalid
        # source rows; event remains the unique deterministic second key.
        with self.p.db() as db:
            db.execute("UPDATE org_app_cards SET seq=0 WHERE event = ANY(%s::bigint[])",(hidden+visible,))
            rows=chat._row_pages(db,"c.thread=%s AND c.seq=0",(self.main["thread"],),descending=True,batch=3)
            self.assertEqual([r["event"] for r in rows],visible[::-1])

    def test_stamp_candidate_pairs_keep_exact_revision_and_tied_order(self):
        cards=[self.post("owner",self.main,request=f"stamp_pair_request_{i:03d}")["event"] for i in range(8)]
        with self.p.db() as db:
            for event,app,revision,seq in (
                    (cards[0],"desk","rev",0),(cards[1],"other","other-rev",0),
                    (cards[2],"desk","other-rev",9),(cards[3],"other","rev",10),
                    (cards[4],"desk","rev",12),(cards[5],"other","other-rev",12),
                    (cards[6],"old","rev",13),(cards[7],"desk","rev",14)):
                db.execute("UPDATE org_app_cards SET app=%s,revision=%s,seq=%s WHERE event=%s",
                           (app,revision,seq,event))
            db.execute("UPDATE org_events SET body='Edited source' WHERE id=%s",(cards[7],))
            revisions=store.compact({"desk":"rev","other":"other-rev"})
            expected=[cards[5],cards[4],cards[1],cards[0]]
            for thread in (None,self.main["thread"]):
                self.assertEqual([r["event"] for r in chat._stamp_rows(db,revisions,thread)],expected)

    def test_updates_seek_each_follow_floor_without_scanning_old_cards(self):
        from tests.app_pg_observe import measured_read
        first=self.post("owner",self.main)
        with self.p.db() as db:
            sample=db.execute("SELECT * FROM org_app_cards WHERE event=%s",(first["event"],)).fetchone()
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count=10000
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,'owner','group','Chat',%s,%s)""",((base+i+1,chat._BODY,self.p.now) for i in range(count+1)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((base+i+1,self.main["thread"]) for i in range(count+1)))
            db.executemany("INSERT INTO org_app_cards VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                ((base+i+1,sample["actor"],sample["thread"],sample["root"],sample["parent"],
                  "desk" if i==count else "recently-followed",sample["revision"],sample["source"],
                  sample["checksum"],sample["mode"],sample["updated"],i+2) for i in range(count+1)))
            def read():
                return chat._page(chat._View(db,self.p.now,self.hub,self.guest),dict(action="updates"))
            apps={"desk":1,"recently-followed":count+1,**{f"idle-{i}":0 for i in range(98)}}
            with patch.object(self.hub,"subscriptions",return_value=apps):
                page,ticks=measured_read(db,read)
            self.assertEqual([c["event"] for c in page["items"]],[base+count+1])
            self.assertEqual(page["after"],count+2)
            self.assertFalse(page["more"])
            self.assertLess(ticks,300) # Independent of the 10k old card joins.
            with patch.object(self.hub,"subscriptions",return_value={k:0 for k in apps if k!="desk" and k!="recently-followed"}):
                empty,quiet=measured_read(db,read)
            self.assertEqual(empty,dict(items=[],after=0,more=False))
            self.assertLess(quiet,60) # Many empty subscriptions, one indexed precheck.

    def test_updates_equal_floors_share_one_ordered_range(self):
        from tests.app_pg_observe import measured_read
        first = self.post("owner", self.main)
        with self.p.db() as db:
            sample = db.execute("SELECT * FROM org_app_cards WHERE event=%s", (first["event"],)).fetchone()
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count = 100
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,'owner','group','Chat',%s,%s)""", ((base+i+1,chat._BODY,self.p.now) for i in range(count)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((base+i+1,self.main["thread"]) for i in range(count)))
            db.executemany("INSERT INTO org_app_cards VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                ((base+i+1,sample["actor"],sample["thread"],sample["root"],sample["parent"],
                  f"app-{i}",sample["revision"],sample["source"],sample["checksum"],sample["mode"],
                  sample["updated"],i+2) for i in range(count)))
            source = self.hub.card_source
            def card_source(db, now, actor, app, *args, **kwargs):
                return source(db, now, actor, "desk", *args, **kwargs)
            def read(after=1):
                return chat._page(chat._View(db,self.p.now,self.hub,self.guest),dict(action="updates",after=after))
            apps = {f"app-{i}":i%2 for i in range(count)} # Same effective floor at after=1.
            with patch.object(self.hub,"subscriptions",return_value=apps), patch.object(self.hub,"card_source",side_effect=card_source):
                page,ticks = measured_read(db,read)
                self.assertEqual([c["event"] for c in page["items"]], list(range(base+1,base+13)))
                self.assertEqual(page["after"],13)
                self.assertTrue(page["more"])
                self.assertLess(ticks,1000) # Do not open 100 app-specific projection queries.
                after = page["after"]
                next_page = read(after)
                self.assertEqual([c["event"] for c in next_page["items"]],list(range(base+13,base+25)))
            # The same sorted page when the authorized starts really differ.
            apps = {key:1 if i<12 else 20 for i,key in enumerate(apps)}
            with patch.object(self.hub,"subscriptions",return_value=apps), patch.object(self.hub,"card_source",side_effect=card_source):
                self.assertEqual(read(),page)

            # Many repeated but distinct floors must not each scan the same
            # unrelated sequence backlog, even with planner statistics.
            archive = 12000
            db.execute("UPDATE org_app_cards SET seq=seq+%s WHERE app LIKE 'app-%%'",(archive,))
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,'owner','group','Chat',%s,%s)""", ((base+count+i+1,chat._BODY,self.p.now) for i in range(archive)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((base+count+i+1,self.main["thread"]) for i in range(archive)))
            db.executemany("INSERT INTO org_app_cards VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                ((base+count+i+1,sample["actor"],sample["thread"],sample["root"],sample["parent"],
                  "unrelated",sample["revision"],sample["source"],sample["checksum"],sample["mode"],
                  sample["updated"],i+2) for i in range(archive)))
            db.execute("ANALYZE")
            apps = {key:1+i//2 for i,key in enumerate(apps)}
            with patch.object(self.hub,"subscriptions",return_value=apps), patch.object(self.hub,"card_source",side_effect=card_source):
                mixed,ticks = measured_read(db,read)
                self.assertEqual([c["event"] for c in mixed["items"]],[c["event"] for c in page["items"]])
                self.assertEqual(mixed["after"],page["after"]+archive)
                self.assertTrue(mixed["more"])
                self.assertLess(ticks,4000)

    def test_signed_pages_keep_the_first_oversized_row_for_the_next_page(self):
        self.hub.data["text"] = "字" * 10500
        self.hub.follow[self.agent] = 0
        ids = [self.post("owner", self.main, request=f"large_result_{i:03d}")["event"] for i in range(9)]
        for action, args in (("updates", {}), ("shared", dict(destination=self.main))):
            first = self.call(self.agent, action, **args)
            self.assertEqual(self.call(self.agent, action, **args), first)
            self.assertLess(len(store.compact(first).encode()), 220_000)
            self.assertTrue(0 < len(first["items"]) < len(ids))
            args.update(dict(after=first["after"]) if action == "updates" else dict(cursor=first["next"]))
            second = self.call(self.agent, action, **args)
            events = [r["event"] for page in (first, second) for r in page["items"]]
            self.assertEqual(events, ids if action == "updates" else ids[::-1])

    def test_same_second_authorized_cards_refresh_after_concurrent_retractions(self):
        self.post("owner", self.main)

        def loaded():
            with self.p.db() as db:
                page = org_people_view.conversation(db, self.p.now, self.guest, self.room.room)
                chat.decorate(db, self.p.now, self.hub, self.guest, page["items"])
                item, = page["items"]
                return item["app_card"]

        a = self.vote("owner", self.shared("owner", self.main)[0], 0)
        b = self.vote(self.guest, loaded(), 1)
        before = self.hint(self.guest)
        self.assertEqual(loaded()["counts"], [1, 1])
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.vote, actor, card, None, "retract_choice_001")
                    for actor, card in (("owner", a), (self.guest, b))]
            for job in jobs:
                self.assertIsNone(job.result()["choice"])
        self.assertNotEqual(self.hint(self.guest), before)
        self.assertEqual(loaded()["counts"], [0, 0])
        self.assertEqual(self.vote("owner", a, None, "retract_choice_001")["counts"], [0, 0])
        self.assertRaises(store.Conflict, self.vote, self.guest, b, 0, "stale_choice_001")

    def test_source_and_native_event_must_still_match_even_on_retry(self):
        share = self.prepare("owner", self.main)
        card = self.call("owner", "share", **share)["item"]
        self.hub.summary = "Changed in place"
        self.assertEqual(self.shared(self.guest, self.main), [])
        self.hub.summary = _SUMMARY
        with self.p.db() as db:
            db.execute("UPDATE org_chat_log SET thread='trash:'||thread WHERE event_id=%s", (card["event"],))
        self.assertEqual(self.shared(self.guest, self.main), [])
        self.assertRaises(store.Conflict, self.call, "owner", "share", **share)

    def test_only_unambiguous_options_and_tightly_typed_requests(self):
        for value in (None, dict(labels=["Sun", "sun"]), dict(labels=["", "Test"]),
                      dict(a=["A", "B"], b=["C", "D"]), dict(number=[1, 2])):
            self.hub.data = value
            self.assertRaises(ValueError, self.post, "owner", self.main)
        self.assertFalse(self.room.t.history(self.room.thread))
        for dest in (dict(self.main, root=True), dict(self.dm, root=1), dict(self.main, reply_to=1),
                     dict(thread="pair:coordinator:other", root=0), dict(self.dm, extra="x")):
            self.assertRaises(ValueError, self.prepare, "owner", dest)
        for fields in (dict(cursor=True), dict(events=[False]), dict(events=list(range(1, 52))),
                       dict(events="1"), dict(query=1)):
            self.assertRaises(ValueError, self.shared, "owner", self.main, **fields)

    def test_publication_receipt_returns_only_to_its_current_author_and_destination(self):
        for actor in ("owner", self.guest):
            with self.subTest(actor=actor):
                fields = dict(app="desk", revision="rev", source=_SOURCE, destination=self.main)
                def preview():
                    return self.call(actor, "preview", **fields)
                first = preview()
                self.assertNotIn("previous", first)
                self.assertEqual(first["post_id"], preview()["post_id"])
                post = self.post(actor, self.main, request=first["post_id"])
                self.vote(actor, post, 0)
                self.p.path = self.p.service.swarm.db_path = reopen_workspace(self,self.p.path)
                second = preview()
                self.assertEqual(second["previous"], dict(mode="live", request_id=first["post_id"]))
                self.assertNotEqual(second["post_id"], first["post_id"])
                self.assertEqual(self.post(actor, self.main, request=first["post_id"])["event"], post["event"])
                another = self.post(actor, self.main, request=second["post_id"], mode="snapshot")
                self.assertNotEqual(another["event"], post["event"])
                self.assertEqual(preview()["previous"], dict(mode="snapshot", request_id=second["post_id"]))
                self.assertNotIn("previous", self.call(actor, "preview", **dict(fields,
                    destination=dict(self.main, root=post["event"]))))
        self.assertNotIn("previous", self.call("owner", "preview", **dict(fields, destination=self.dm)))
        self.assertEqual(len(self.shared("owner", self.main)), 4)

    def test_changed_audience_requires_a_new_publication_review(self):
        fields = dict(app="desk", revision="rev", source=_SOURCE, destination=self.main)
        first = self.call("owner", "preview", **fields)
        earlier = self.prepare("owner", self.main, request=first["post_id"])
        self.call("owner", "share", **earlier)
        self.room.add(self.room.room, 2, "Jo Lane", "jo@example.org")
        changed = self.call("owner", "preview", **fields)
        self.assertEqual(changed["previous"], dict(mode="live"))
        self.assertNotEqual(changed["post_id"], first["post_id"])
        self.assertRaises(store.Conflict, self.call, "owner", "share", **dict(earlier, request_id=changed["post_id"]))
        self.assertEqual(len(self.shared("owner", self.main)), 1)

    def test_two_open_previews_converge_and_an_edited_source_needs_review(self):
        fields = dict(app="desk", revision="rev", source=_SOURCE, destination=self.main)
        def preview():
            return self.call("owner", "preview", **fields)
        first, second = preview(), preview()
        def share(view, mode="snapshot"):
            return self.call("owner", "share", **fields, mode=mode, stamp=view["stamp"], request_id=view["post_id"])
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(share, [first, second])
        self.assertEqual(a, b)
        self.assertRaises(store.Conflict, share, second, "live")
        self.assertEqual(len(self.shared("owner", self.main)), 1)
        self.hub.summary = "Revised build result"
        changed = preview()
        self.assertEqual(changed["previous"], dict(mode="snapshot"))
        self.assertNotEqual(changed["post_id"], first["post_id"])
        self.assertRaises(store.Conflict, share, first)

    def test_checking_a_missing_post_never_creates_it(self):
        post = self.prepare("owner", self.main)
        self.assertRaises(store.Conflict, self.call, "owner", "share", **post, check_only=True)
        self.assertEqual(self.shared("owner", self.main), [])
        original = self.call("owner", "share", **post)
        self.assertEqual(self.call("owner", "share", **post, check_only=True), original)
        self.assertRaises(store.Conflict, self.call, "owner", "share", **dict(post, mode="snapshot"), check_only=True)
        self.assertRaises(ValueError, self.call, "owner", "share", **post, check_only=False)
