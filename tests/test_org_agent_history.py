"""Private history on disposable, signed Studio placements. No provider calls."""
from unittest import TestCase

from studio import agent_arrival_mail as mail, org_agent_history as history, org_arrival_context
from studio import org_chat, org_knowledge, org_personal, org_primary, org_review_links, org_store as store
from studio.agent_store import encode
from tests import test_arrival_context as context, test_arrival_mail as legacy


class History(TestCase):
    def setUp(self):
        f = self.f = context.Context()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p = f.p
        self.bob, self.dan = f.b, f.d
        self.ada = f.ada.sync()["actor"]

    def page(self, query="", *, actor=None, **options):
        with store.database(self.p.path) as db:
            db.execute("PRAGMA query_only=ON")
            return history.page(db, self.p.now, actor or self.bob, query, **options)

    def ids(self, *args, **options):
        return [item["id"] for item in self.page(*args, **options)["items"]]

    def dm(self, text, **options):
        self.p.now += 1
        return self.f.owner("message", member_id=self.bob, body=text, **options)["event_id"]

    def room(self, title="Build room", *, members=None):
        return self.f.owner("create_group", title=title, members=members or [self.bob, self.ada])["group_id"]

    def post(self, room, body, revision=1, actor="owner"):
        with self.p.db() as db:
            return org_chat.post(db, self.p.now, dict(group_id=room, revision=revision, body=body),
                                 actor=actor)["event_id"]

    def test_fyi_question_answer_and_peer_name_after_restart(self):
        fyi = mail.post(self.f.ada.agent, self.bob, "The Arm build passed.", self.p.exchange,
                        subject="Packaging", operation="notice")["result"]["event"]
        ask = mail.post(self.f.bob.agent, self.ada, "What about Alpine?", self.p.exchange,
                        operation="check", needs_reply=True)["result"]["event"]
        mail.poll(self.f.ada.agent, self.p.exchange)
        reply = mail.deliver(self.f.ada.agent, ask, "Alpine passed.", self.p.exchange)["result"]["event"]
        original = self.page(person=" aDA ")
        store.init(self.p.path, self.p.now)
        self.assertEqual(self.page(person=self.ada), original)
        self.assertEqual([r["id"] for r in original["items"]], [reply, ask, fyi])
        row = original["items"][-1]
        self.assertEqual((row["thread"], row["sender"], row["name"], row["at"], row["subject"]),
                         (org_chat.pair(self.bob, self.ada), self.ada, "Ada", self.p.now, "Packaging"))
        self.assertEqual(self.ids("packaging ADA arm"), [fyi])
        self.assertEqual(self.ids("Ada", direction="sent"), [ask])
        self.assertEqual(self.ids(person="Ada", direction="received"), [reply, fyi])
        self.assertEqual(self.ids(actor="coordinator"), [])
        self.assertEqual(self.ids(actor=self.dan), [])
        self.assertEqual(self.ids(direct_only=True), [])
        self.assertEqual({m["id"] for m in mail.poll(self.f.bob.agent, self.p.exchange)["result"]["messages"]},
                         {fyi, reply})

    def test_owner_exclusion_paging_and_receipt(self):
        events = [self.dm(f"Release check {i}?") for i in range(13)]
        first = self.page(limit=5, exclude=events[-1], direct_only=True)
        self.assertEqual([m["id"] for m in first["items"]], events[-2:-7:-1])
        self.assertEqual(first["before"], events[-6])
        self.dm("New message after page one.")
        self.assertEqual(self.ids(before=first["before"], person="owner"), events[:-6][::-1])
        self.assertEqual(len(self.ids()), 10)
        self.assertEqual(self.ids(actor="coordinator"), [])
        self.assertEqual(self.ids(actor=self.ada), [])
        source = self.f.request(self.f.bob, events[0])
        answer = self.f.call(self.f.bob, "deliver", dict(source, body="Ready."))["event"]
        self.assertEqual(self.ids(person="owner", direction="sent"), [answer])
        self.assertEqual(self.ids(person="Bob", actor=self.ada), [])
        self.assertEqual(self.ids(direct_only=True, person=self.ada), [])

    def test_correction_supersedes_original_and_its_answer_even_on_an_older_page(self):
        old = self.dm("The Cypress budget is 0.250 SYS.")
        source = self.f.request(self.f.bob, old)
        answer = self.f.call(self.f.bob, "deliver", dict(source, body="Cypress has 0.250 SYS."))["event"]
        self.assertEqual(self.ids("Cypress"), [answer, old])
        update = self.dm("Use 0.125 SYS instead.", reply_to=old)
        self.assertEqual(self.ids("Cypress"), [update])
        self.assertEqual(self.ids(before=update), [])
        self.assertEqual(self.ids(exclude=update), [])
        self.assertNotIn("0.250", str(self.page()))
        current = self.dm("The Cypress budget is now 0.075 SYS.")
        store.init(self.p.path, self.p.now)
        self.assertEqual(self.ids("Cypress"), [current])
        self.assertEqual(self.ids("0.125"), [])

    def test_group_membership_and_author_filter_even_for_coordinator(self):
        room = self.room()
        first = self.post(room, "Before the interval.", actor=self.ada)
        own = self.post(room, "I can take this.", actor=self.bob)
        self.assertEqual(self.ids(group="build ROOM", person="Ada"), [first])
        self.assertEqual(self.ids(group=str(room), direction="sent"), [own])
        self.assertEqual(self.ids(person=self.ada), [])
        self.assertEqual(self.ids(group="Build room", actor="coordinator"), [])
        self.assertEqual(self.ids(actor="coordinator"), [])
        self.f.owner("remove_group", members=[self.bob], group_id=room, revision=1)
        self.post(room, "While absent.", 2)
        self.assertEqual(self.ids(), [])
        self.f.owner("add_group", members=[self.bob], group_id=room, revision=2)
        latest = self.post(room, "Current interval.", 3)
        store.init(self.p.path, self.p.now)
        self.assertEqual(self.ids(), [latest])
        self.assertEqual(self.ids(group="Build room", person="owner"), [latest])
        self.assertEqual(self.ids(group=str(room), person=self.ada), [])
        self.assertEqual(self.ids(group=str(room), direct_only=True), [])

    def test_buried_technical_amendment_rechecked_on_read_only_upgrade_and_first_write(self):
        from studio import org_continuity, org_dialogue_index as index
        old = self.dm("Token metadata covers 12 fields.")
        original = self.f.request(self.f.bob, old)
        self.f.call(self.f.bob, "deliver", dict(original, body="I will check the 12 fields."))
        for i in range(14):
            self.dm(f"Is the opening slide {i} ready?")
        latest = self.dm("Correction, token metadata covers 14 fields.", reply_to=old)
        for i in range(14):
            self.dm(f"Is the demo {i} ready?")
        def verify():
            self.assertEqual(self.ids("token metadata",person="owner"),[latest])
            self.assertEqual(self.ids("12 fields",before=latest),[])
            self.assertEqual(self.ids("12 fields",direction="sent"),[])
            with self.p.db() as db:
                visible,_ = org_continuity.lookup(db,self.bob,self.p.now,f"@dialogue:dm:{old}",direct=True)
                self.assertEqual(visible,[])
        verify()
        with self.p.db() as db:
            db.execute("DELETE FROM org_dialogue_terms WHERE tag IN (?,?)",
                       (index._tag(self.bob,"participant:ready"),index._tag(self.bob,f"participant:r:{old}")))
        verify()
        self.dm("Remember the new slide schedule.")
        with self.p.db() as db:
            self.assertTrue(index._indexed(db,self.bob,participant=True))
        verify()

    def test_restatement_of_a_technical_field_after_the_owner_messages_leave_the_window(self):
        for i in range(14):
            self.dm(f"Was request {i} sent?")
        old = self.dm("The token supply is 80 SYS.")
        new = self.dm("The token supply is 92 SYS.")
        for i in range(14):
            self.dm(f"Is the build for test {i} available?")
        self.assertEqual(self.ids("token supply"),[new])
        self.assertEqual(self.ids("supply",before=new),[])
        self.assertNotIn(old,self.ids("80 SYS"))

    def test_separate_correction_keeps_old_sent_and_received_lookups_invalid_after_restart(self):
        from studio import agent_history
        f = self.f
        def exchange(question,answer):
            event = self.dm(question)
            f.call(f.bob,"deliver",dict(f.request(f.bob,event),body=answer))
        exchange("Token metadata covers 12 fields.","I will check all 12 fields.")
        ask = f.ask(f.bob,"Which fields should we test?")
        receipts = []
        for direction in ("sent","received"):
            lookup = agent_history.selector("12 fields",person="owner",direction=direction)
            page,delivery = f.read(f.bob,ask,lookup)
            self.assertEqual(len(page["items"]),1)
            receipts.append(delivery)
        exchange("Correction, token metadata covers 14 fields.","I will check all 14 fields.")
        self.assertFalse(self.ids("12 fields"))
        for i in range(8):
            exchange(f"Is slide {i} ready?",f"Slide {i} is ready.")
        store.init(self.p.path,self.p.now)
        self.assertFalse(self.ids("12 fields"))
        self.assertEqual(len(self.ids("14 fields")),2)
        for reply in receipts:
            self.assertRaises(ValueError,f.call,f.bob,"deliver",dict(reply,body="Test all 12 fields."))

    def test_unquoted_change_distinguishes_two_technical_subjects_beyond_the_window(self):
        other = self.dm("Token metadata displays 8 languages.")
        old = self.dm("Token metadata covers 12 fields.")
        for i in range(15):
            self.dm(f"Can you review slide {i}?")
        new = self.dm("Correction, token metadata covers 14 fields.")
        for i in range(15):
            self.dm(f"Is chart {i} ready?")
        self.assertEqual(self.ids("token metadata"),[new,other])
        self.assertNotIn(old,self.ids("12 fields"))
        self.assertEqual(self.ids("languages"),[other])

    def test_never_inherit_a_technical_subject_from_a_private_or_other_member_message(self):
        old = self.dm("My private token metadata is 117.")
        self.dm("Use 118 instead.",reply_to=old)
        self.assertFalse(self.ids("token metadata"))
        self.assertFalse(self.ids("117"))
        self.assertNotIn("topic",self.page()["items"][0])
        self.assertFalse(self.ids(actor=self.ada))

    def test_quoted_account_question_cannot_contribute_a_topic_to_a_technical_update(self):
        old = self.dm("Use token metadata revision 117.")
        with self.p.db() as db:
            account = store.event(db, self.p.now, self.bob, "personal_account", "Directory", "Saved.")
            org_chat.answer(db, self.bob, account, [dict(id=old,body="Use token metadata revision 117.")])
        self.dm("Use revision 118 instead.",reply_to=old)
        self.assertEqual(self.ids("token metadata"),[])
        self.assertNotIn("topic",self.page()["items"][0])

    def test_last_five_sent_to_a_person_and_last_ten_sent_on_a_topic(self):
        room = self.room()
        sent, group = [], []
        with self.p.db() as db:
            for i in range(12):
                sent.append(store.event(db, self.p.now, self.bob, "handoff", "Orchid",
                                        f"Result {i}", peer=self.ada))
                store.event(db, self.p.now, self.ada, "handoff", "Orchid", "Acknowledged.", peer=self.bob)
                post = org_chat.post(db, self.p.now, dict(group_id=room, revision=1, body=f"Report {i}"),
                                     actor=self.bob, subject="Orchid summary")
                group.append(post["event_id"])
        self.assertEqual(self.ids(direction="sent", person="Ada", limit=5), sent[:-6:-1])
        self.assertEqual(self.ids(direction="sent", group="Build room", limit=10), group[:-11:-1])
        self.assertEqual(self.ids("orchid", direction="sent"), sorted(group+sent, reverse=True)[:10])
        self.assertEqual(self.ids("summary", direction="received"), [])
        self.assertEqual(self.ids("summary", group=str(room), person="Bob", limit=5), group[:-6:-1])

    def test_ambiguous_names_do_not_select_an_arbitrary_conversation(self):
        first = self.room()
        with self.p.db() as db:
            second = org_chat.change(db, self.p.now, dict(action="create_group", title="Build room",
                                     members=[self.bob]), actor=self.ada)["group_id"]
            db.execute("UPDATE org_members SET name='Ａｄａ' WHERE id=?", (self.dan,))
            contact = store.event(db, self.p.now, self.ada, "handoff", "Summary", "Good.", peer=self.bob)
        post = self.post(first, "One.")
        self.post(second, "Two.")
        self.assertEqual(self.ids(group="Build room"), [])
        self.assertEqual(self.ids(group=str(first)), [post])
        self.assertEqual(self.ids(person="Ada"), [])
        self.assertEqual(self.ids(person=self.ada), [contact])

    def test_group_heading_tracks_its_own_withdrawal(self):
        room = self.room("Poppy release")
        original = self.post(room, "Old plan.")
        later = self.post(room, "Revised plan.")
        with self.p.db() as db:
            job, note = self.f.evidence(db)
            org_review_links.bind(db, original, {job})
            db.execute("CREATE TABLE org_group_titles(room INTEGER,event INTEGER,job INTEGER)")
            db.execute("INSERT INTO org_group_titles VALUES(?,?,?)", (room, original, job))
        self.assertEqual(self.ids(group="Poppy release"), [later, original])
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        self.assertEqual(self.ids(group="Poppy release"), [])
        self.assertEqual(self.ids("Poppy"), [])
        self.assertEqual(self.ids(group=str(room)), [later])
        self.assertNotIn("Poppy", str(self.page()))

    def test_isolated_owner_request_and_old_account_lookup_do_not_return(self):
        safe = self.dm("Show the work summary.")
        hidden = self.dm("Show the saved label.")
        older = self.dm("Which handle did I save?")
        with self.p.db() as db:
            msg = dict(id=hidden, sender="owner", kind="message", body="Show the saved label.")
            reply = store.event(db, self.p.now, self.bob, "progress", "Label", "Marigold.")
            org_chat.answer(db, self.bob, reply, [msg])
            org_personal.isolate(db, reply, dict(messages=[msg]))
            account = store.event(db, self.p.now, self.bob, "personal_account", "Directory", "Violet.")
            org_chat.answer(db, self.bob, account, [dict(id=older, body="Which handle did I save?")])
        self.assertEqual(self.ids(), [safe])

    def test_isolation_sensitive_inferred_held_and_simulated_content(self):
        public = self.dm("Ordinary planning.")
        with self.p.db() as db:
            def add(text, title="Timeline"):
                return store.event(db, self.p.now, self.ada, "handoff", title, text, peer=self.bob)
            db.execute("INSERT INTO org_simulated_events VALUES(?)", (add("Exercise."),))
            db.execute("INSERT INTO org_held_events VALUES(?,?)", (add("Waiting."), self.p.now+300))
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=?", (add("Guessed."),))
            org_personal.isolate(db, add("Directory lookup."), {})
            add("Unremarkable body.", "Confidential release")
            for unsafe in ("Private design.", "Call 555-123-4567.", "See Work #3.", "Try someone@example.test."):
                add(unsafe)
            store.event(db, self.p.now+1, self.ada, "handoff", "Tomorrow", "Future.", peer=self.bob)
            store.event(db, self.p.now, self.bob, "private_note", "Note", "Saved detail.")
        self.assertEqual(self.ids(), [public])
        self.assertEqual(self.ids("Directory"), [])

    def test_read_is_bound_to_the_original_event_even_after_evidence_withdrawal(self):
        with self.p.db() as db:
            event = store.event(db, self.p.now, self.ada, "handoff", "Review", "Packaging passed.", peer=self.bob)
            job, note = self.f.evidence(db)
            org_review_links.bind(db, event, {job})
        current = self.dm("What did Ada say?")
        page = self.page("Ada", exclude=current)
        self.assertEqual([r["id"] for r in page["items"]], [event])
        with self.p.db() as db:
            sent = store.event(db, self.p.now, self.bob, "progress", "Reply", "Looks good.", reply_to=current)
            msg = dict(id=current, sender="owner", kind="message", body="What did Ada say?")
            org_chat.answer(db, self.bob, sent, [msg])
            org_arrival_context.isolate(db, store.member(db, self.bob), msg,
                                        dict(action="conversations"), page, sent)
            org_knowledge.withdraw(db, note, now=self.p.now+1)
            self.assertIn(sent, org_review_links.hidden(db, [sent]))
        self.p.now += 2
        self.assertEqual(self.ids(), [])

    def test_paused_blind_departed_and_hosted_have_no_history(self):
        self.dm("Reminder.")
        self.p.share(False)
        self.assertRaises(store.Conflict, self.page)
        self.p.share(True)
        with self.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)", (self.bob,))
        self.assertRaises(store.Conflict, self.page)
        with self.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=?", (self.bob,))
        self.assertTrue(self.ids())
        self.f.call(self.f.bob, "leave", {})
        self.assertRaises(store.Conflict, self.page)

    def test_complete_messages_and_cursor_when_bytes_limit_the_page(self):
        body = "🌊"*1180
        with self.p.db() as db:
            ids = [store.event(db, self.p.now, self.ada, "handoff", "Ocean", body+str(i), peer=self.bob)
                   for i in range(20)]
        found = []
        before = 0
        while True:
            page = self.page(before=before, limit=20)
            self.assertLessEqual(len(encode(page).encode()), 54000)
            self.assertLess(len(page["items"]), 20)
            for item in page["items"]:
                found.append(item["id"])
                self.assertEqual(item["text"], body+str(ids.index(item["id"])))
            before = page["before"]
            if not before:
                break
            self.assertEqual(before, found[-1])
        self.assertEqual(found, ids[::-1])

    def test_scope_validation_and_unavailable_filters(self):
        self.dm("A useful marker.")
        for options in (dict(limit=21), dict(limit=0), dict(before=True), dict(exclude=-1),
                        dict(direction="unknown"), dict(direct_only=1), dict(group=42)):
            with self.subTest(options=options):
                self.assertRaises(ValueError, self.page, **options)
        self.assertEqual(self.ids(group="missing"), [])
        self.assertEqual(self.ids(person="missing"), [])


class Mixed(TestCase):
    def test_legacy_start_only_and_current_only_preference(self):
        f = legacy.Mail()
        self.addCleanup(f.doCleanups)
        f.setUp()
        message = f.owner("The Canary build is ready.")
        with store.database(f.path, write=True) as db:
            self.assertEqual(history.page(db, f.now, f.actor, "")["items"][0]["id"], message)
            self.assertRaises(store.Conflict, history.page, db, f.now, "engineering", "")
            org_primary.install(db, [], "trial")
            db.execute("""INSERT INTO org_primary_preferences(epoch,actor,context,scope,checks)
                VALUES(?,?,'current','next','[]')""", (store.settings(db)["epoch"], f.actor))
            self.assertRaises(store.Conflict, history.page, db, f.now, f.actor, "")
            db.execute("UPDATE org_control SET enabled=0")
            self.assertRaises(store.Conflict, history.page, db, f.now, f.actor, "")
