"""Private history on disposable, signed Studio placements. No provider calls."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_messages, agent_arrival_mail as mail, org_agent_history as history, org_arrival_context
from studio import org_chat, org_knowledge, org_personal, org_review_links, org_store as store
from studio.agent_store import encode
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as context
from tests.native_signed_checks import reopen


class History(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,context.Context())
        self.p = f.p
        self.bob, self.dan = f.b, f.d
        self.ada = f.ada.sync()["actor"]

    def page(self, query="", *, actor=None, **options):
        with store.database(self.p.path) as db:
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
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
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

    def test_plain_peer_history_avoids_unrelated_source_correction_query(self):
        from studio import org_chat_sources
        with patch.object(org_chat_sources,"replaced",wraps=org_chat_sources.replaced) as lookup:
            result=agent_arrival.call(self.f.ada.agent,"post",dict(to=self.bob,subject="Packaging",
                body="Exact plain peer observation.",needs_reply=False,operation="plain-correction-scope"),self.p.exchange)["result"]
        event=result["event"]
        self.assertEqual(result["observation"]["id"],event)
        self.assertEqual(result["observation"]["sender"],self.ada)
        self.assertEqual(result["observation"]["text"],"Exact plain peer observation.")
        self.assertTrue(lookup.call_args_list)
        self.assertTrue(all(not call.args[1] for call in lookup.call_args_list))
        before=self.page(person=self.ada)
        self.assertEqual([row["id"] for row in before["items"]],[event])
        with patch.object(org_chat_sources,"replaced",wraps=org_chat_sources.replaced) as lookup:
            after=self.page(person=self.ada)
        self.assertEqual(after,before)
        self.assertEqual(len(lookup.call_args_list),1)
        self.assertFalse(lookup.call_args.args[1])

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
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
        self.assertEqual(self.ids(), [latest])
        self.assertEqual(self.ids(group="Build room", person="owner"), [latest])
        self.assertEqual(self.ids(group=str(room), person=self.ada), [])
        self.assertEqual(self.ids(group=str(room), direct_only=True), [])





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
            db.execute("UPDATE org_members SET name='Ａｄａ' WHERE id=%s", (self.dan,))
            contact = store.event(db, self.p.now, self.ada, "handoff", "Summary", "Good.", peer=self.bob)
        post = self.post(first, "One.")
        self.post(second, "Two.")
        self.assertEqual(self.ids(group="Build room"), [])
        self.assertEqual(self.ids(group=str(first)), [post])
        self.assertEqual(self.ids(person="Ada"), [])
        self.assertEqual(self.ids(person=self.ada), [contact])

    def test_signed_group_filter_matches_current_explicit_communication(self):
        room = self.room("Private release room")
        event = self.f.owner("group_message", group_id=room, revision=1,
                             body="Check the revised package.")["event_id"]
        def signed(**filters):
            page = self.f.call(self.f.bob, "history", agent_history.selector(**filters))
            return [r["id"] for r in page["items"]]
        self.assertEqual(signed(), [event])
        self.assertEqual(signed(group=str(room)), [event])
        self.assertEqual(signed(group="Private release room"), [event])
        # Model-context lookups keep their narrower audience and evidence
        # gate, and the signed selectors cannot regain a previous stay.
        self.assertEqual(self.ids(group=str(room)), [])
        self.assertEqual(self.ids(group="Private release room"), [])
        self.f.owner("remove_group", members=[self.bob], group_id=room, revision=1)
        self.assertEqual(signed(group=str(room)), [])
        self.assertEqual(signed(group="Private release room"), [])
        self.f.owner("add_group", members=[self.bob], group_id=room, revision=2)
        late = self.f.owner("group_message", group_id=room, revision=3,
                            body="Check the current package.")["event_id"]
        self.assertEqual(signed(group=str(room)), [late])
        self.assertEqual(signed(group="Private release room"), [late])

    def test_group_heading_tracks_its_own_withdrawal(self):
        room = self.room("Poppy release")
        original = self.post(room, "Old plan.")
        later = self.post(room, "Revised plan.")
        with self.p.db() as db:
            job, note = self.f.evidence(db)
            org_review_links.bind(db, original, {job})
            db.execute("CREATE TABLE org_group_titles(room INTEGER,event INTEGER,job INTEGER)")
            db.execute("INSERT INTO org_group_titles VALUES(%s,%s,%s)", (room, original, job))
        self.assertEqual(self.ids(group="Poppy release"), [later, original])
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        self.assertEqual(self.ids(group="Poppy release"), [])
        self.assertEqual(self.ids("Poppy"), [])
        self.assertEqual(self.ids(group=str(room)), [later])
        self.assertNotIn("Poppy", str(self.page()))

    def test_signed_group_observations_share_the_current_heading(self):
        room = self.room("Cedar release")
        original = self.post(room, "Opening plan.")
        question = self.f.owner("group_message", group_id=room, revision=1,
                                body="@Bob Check this revision.")["event_id"]
        with self.p.db() as db:
            separate = org_chat.post(db, self.p.now, dict(group_id=room, revision=1,
                body="Check the other route.", mentions=[self.bob]), subject="Independent plan")["event_id"]
            job, note = self.f.evidence(db)
            org_review_links.bind(db, original, {job})
            db.execute("CREATE TABLE org_group_titles(room INTEGER,event INTEGER,job INTEGER)")
            db.execute("INSERT INTO org_group_titles VALUES(%s,%s,%s)", (room, original, job))

        def check(heading):
            messages = mail.poll(self.f.bob.agent, self.p.exchange)["result"]["messages"]
            events = agent_messages.events(self.f.bob.agent, self.p.exchange, after=0)["events"]
            page = self.f.call(self.f.bob, "history", agent_history.selector(group=str(room)))["items"]
            for source, rows in (("inbox", messages), ("replay", events), ("history", page)):
                with self.subTest(source=source, heading=heading):
                    by_id = {row["id"]: row.get("observation", row) for row in rows}
                    self.assertEqual(by_id[question]["title"], heading)
                    self.assertNotIn("event_subject", by_id[question])
                    self.assertEqual(by_id[separate]["title"], heading)
                    self.assertEqual(by_id[separate]["event_subject"], "Independent plan")
                    if heading != "Cedar release":
                        self.assertNotIn("Cedar", str(rows))

        check("Cedar release")
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        check(f"Group #{room} · source on hold")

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
            db.execute("INSERT INTO org_simulated_events VALUES(%s)", (add("Exercise."),))
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)", (add("Waiting."), self.p.now+300))
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s", (add("Guessed."),))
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
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.bob,))
        self.assertRaises(store.Conflict, self.page)
        with self.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (self.bob,))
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

    def test_signed_history_and_event_pages_count_complete_utf8_rows_once(self):
        with self.p.db() as db:
            after = db.execute("SELECT max(id) FROM org_events").fetchone()[0] or 0
        bodies = ["🌊"*700 + f' release check {i} "quoted" \\ notes' for i in range(24)]
        ids = [self.dm(body) for body in bodies]

        def measure(read):
            lengths = []
            def counted(value):
                encoded = encode(value)
                lengths.append(len(encoded.encode()))
                return encoded
            with patch.object(history, "encode", counted):
                result = read()
            # Even the rejected next message and history cursor envelope are
            # bounded. Re-encoding each accumulated prefix multiplies the work.
            self.assertLessEqual(sum(lengths), 2*54000)
            return result

        def earlier(before=0):
            return self.f.call(self.f.bob, "history", agent_history.selector(person="owner", limit=20, before=before))
        first = measure(earlier)
        self.assertGreater(len(first["items"]), 1)
        self.assertLess(len(first["items"]), 20)
        older = measure(lambda: earlier(first["before"]))
        items = first["items"] + older["items"]
        self.assertEqual([item["id"] for item in items], ids[::-1])
        self.assertEqual([item["text"] for item in items], bodies[::-1])
        self.assertEqual(first["before"], first["items"][-1]["id"])
        self.assertEqual(older["before"], 0)
        self.assertLessEqual(len(encode(first).encode()), 54000)
        next_item = older["items"][0]
        self.assertGreater(len(encode(dict(items=[*first["items"], next_item], before=next_item["id"])).encode()), 54000)

        def replay(cursor=None):
            return agent_messages.events(self.f.bob.agent, self.p.exchange, limit=20,
                                         **(dict(cursor=cursor) if cursor else dict(after=after)))
        first = measure(replay)
        self.assertTrue(first["more"])
        later = measure(lambda: replay(first["cursor"]))
        self.assertFalse(later["more"])
        items = first["events"] + later["events"]
        self.assertEqual([item["id"] for item in items], ids)
        self.assertEqual([item["text"] for item in items], bodies)
        self.assertLessEqual(len(encode(first["events"]).encode()), 54000)
        self.assertGreater(len(encode([*first["events"], later["events"][0]]).encode()), 54000)
        # A read does not acknowledge the signed event cursor.
        self.assertEqual(replay(), first)

    def test_scope_validation_and_unavailable_filters(self):
        self.dm("A useful marker.")
        for options in (dict(limit=21), dict(limit=0), dict(before=True), dict(exclude=-1),
                        dict(direction="unknown"), dict(direct_only=1), dict(group=42)):
            with self.subTest(options=options):
                self.assertRaises(ValueError, self.page, **options)
        self.assertEqual(self.ids(group="missing"), [])
        self.assertEqual(self.ids(person="missing"), [])


class SignedOnly(TestCase):
    def test_unplaced_and_wrong_member_cannot_inherit_history(self):
        f=setup_fixture(self,context.Context())
        message=f.owner("message",member_id=f.b,body="The Canary build is ready.")["event_id"]
        applicant=f.p.submit("Unplaced applicant")
        self.assertRaises(ValueError,agent_arrival.call,applicant,"history",
                          agent_history.selector("Canary"),f.p.exchange)
        with f.p.db() as db:
            self.assertEqual(history.page(db,f.p.now,f.b,"")["items"][0]["id"],message)
            self.assertNotIn(message,[i["id"] for i in history.page(db,f.p.now,f.d,"")["items"]])
            self.assertRaises(store.Conflict,history.page,db,f.p.now,"engineering","")
        f.p.share(False)
        with f.p.db() as db:
            self.assertRaises(store.Conflict,history.page,db,f.p.now,f.b,"")


class PageBudget(TestCase):
    def test_exact_encoded_boundaries_and_oversized_complete_message(self):
        for framed in (False, True):
            def size(rows):
                value = dict(items=rows, before=rows[-1]["id"]) if framed else rows
                return len(encode(value).encode())
            left = dict(id=9, text='🌊"\\\n', fields={"names": ["É", "漢字"]})
            right = dict(id=2**63-1, text="α")
            right["text"] += "x"*(54000-size([left,right]))
            self.assertEqual(size([left,right]), 54000)
            extra = dict(id=100, text="Another complete note")
            self.assertEqual(history._bounded_page([left,right,extra],20,history=framed), ([left,right],True))
            self.assertEqual(history._bounded_page([left,right],20,history=framed), ([left,right],False))
            self.assertEqual(history._bounded_page([left,right],1,history=framed), ([left],True))
            self.assertEqual(history._bounded_page([],20,history=framed), ([],False))
            first = dict(id=10, text='🌊"\\')
            first["text"] += "x"*(54000-size([first]))
            self.assertEqual(size([first]), 54000)
            self.assertEqual(history._bounded_page([first],20,history=framed), ([first],False))
            first["text"] += "x"
            kind = "history" if framed else "event"
            with self.assertRaisesRegex(store.Conflict,f"complete message does not fit this {kind} page"):
                history._bounded_page([first],20,history=framed)
