"""The automatic typed context on a signed owner mail read is local to this seat."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_history, org_agent_history, org_chat, org_continuity
from studio import org_knowledge, org_meet_chat, org_personal
from studio import org_primary, org_review_links, org_store as store
from studio.agent_store import digest, encode
from tests import test_org_arrival_recall as signed


class Earlier(TestCase):
    def setUp(self):
        self.r = signed.Recall()
        self.addCleanup(self.r.doCleanups)
        self.r.setUp()
        self.f, self.p = self.r.f, self.r.p

    def ask(self, body, parent=None):
        if parent is None:
            return self.r.ask(body)
        key = self.f.owner("message", member_id=self.f.b, body=body, reply_to=parent)["event_id"]
        return self.f.request(self.f.bob, key)

    def early(self, source):
        items, reply = self.r.recall(source, [source["event"]])
        self.assertEqual(len(items), 1)
        lines = items[0].get("earlier", [])
        if lines:
            self.assertEqual(items[0]["earlier_check"], digest(lines))
        else:
            self.assertNotIn("earlier_check", items[0])
        return lines, reply

    def exchange(self, question, answer):
        source = self.ask(question)
        return source["event"], self.r.deliver(dict(source, body=answer))

    def recent(self):
        return [*self.exchange("Is packaging approved?", "Packaging passed."),
                *self.exchange("Did the second build run?", "The second build is in progress.")]

    def test_older_quoted_reply_plus_four_latest_own_lines_only(self):
        first, answer = self.exchange("Which image passed?", "The Alpine image passed.")
        latest = self.recent()
        self.f.ask(self.f.dan, "Dan only.")
        self.f.pair()
        source = self.ask("Is that correct?", answer)
        lines, reply = self.early(source)
        self.assertEqual([line["id"] for line in lines], [answer, *latest])
        self.assertEqual(lines[0]["text"], "The Alpine image passed.")
        self.assertEqual([i["id"] for i in lines if i.get("quoted")], [answer])
        self.assertEqual([i["sender"] for i in lines], [self.f.b, "owner", self.f.b, "owner", self.f.b])
        self.assertNotIn(first, [i["id"] for i in lines])
        report = self.r.deliver(dict(reply, body="Yes, the Alpine image passed."))
        store.init(self.p.path, self.p.now)
        next_dm = self.ask("And the second one?")
        prior, _ = self.r.recall(next_dm, [source["event"], report, next_dm["event"]])
        self.assertEqual(prior[0]["earlier_check"], digest(lines))
        self.assertNotIn("earlier", prior[0])
        self.assertEqual(prior[1]["id"], report)
        self.assertEqual(prior[2]["earlier"][-1]["id"], report)
        self.assertNotIn("earlier", encode(prior[2]["earlier"]))

    def test_ordinary_reply_keeps_delivery_rules_but_not_unsafe_history(self):
        self.exchange("How is the build?", "The build is passing.")
        source = self.ask("Which project did you check?")
        lines, pending = self.early(source)
        self.assertTrue(lines)
        answer = self.r.deliver(dict(pending, body="I checked Project #1."))
        later = self.ask("What next?")
        self.assertNotIn(answer, [i["id"] for i in self.early(later)[0]])
        self.assertEqual(self.r.recall(later, [answer])[0], [])

    def test_explicit_parent_preserved_once_and_no_future_or_other_chat(self):
        old, reply = self.exchange("Use the first archive.", "The first archive is ready.")
        source = self.ask("Is that correct?", old)
        before = self.early(source)
        self.assertEqual([i["id"] for i in before[0]], [old, reply])
        self.assertTrue(before[0][0]["quoted"])
        self.f.ask(self.f.dan, "Another seat.")
        self.ask("Send the agenda later.")
        self.assertEqual(before, self.early(source))
        self.r.deliver(before[1])

    def test_correction_during_delivery_rechecks_same_question_only(self):
        old, answer = self.exchange("The Cypress budget is 0.250 SYS.", "Cypress has 0.250 SYS.")
        source = self.ask("Is that correct?", answer)
        _, pending = self.early(source)

        def correct(packet):
            self.f.owner("message", member_id=self.f.b, body="Use 0.125 SYS instead.", reply_to=old)
            return self.p.exchange(packet)

        self.assertRaises(ValueError, agent_arrival.call, self.f.bob.agent, "deliver", pending, correct)
        self.assertEqual(self.f.request(self.f.bob, source["event"]), source)
        self.assertEqual(self.early(source)[0], [])
        self.assertRaises(ValueError, self.r.deliver, pending)

    def test_superseded_old_quote_carries_only_its_current_correction(self):
        old, _ = self.exchange("The Cypress budget is 0.250 SYS.", "The budget is 0.250 SYS.")
        amended = self.ask("Use 0.125 SYS instead.", old)
        self.r.deliver(dict(amended, body="Cypress now has 0.125 SYS."))
        recent = self.recent()
        source = self.ask("Is that correct?", old)
        lines, _ = self.early(source)
        self.assertEqual([line["id"] for line in lines], [amended["event"], *recent])
        self.assertTrue(lines[0]["corrects_quote"])
        self.assertEqual(lines[0]["topic"], "The Cypress budget")
        self.assertNotIn("0.250", encode(lines))

    def test_correcting_an_explicit_source_drops_followup_but_not_an_unrelated_reply(self):
        old, answer = self.exchange("The Cypress budget is 0.250 SYS.", "Cypress has 0.250 SYS.")
        other, _ = self.exchange("The Elm color is green.", "Elm is green.")
        source = self.ask("Is that correct?", answer)
        _, pending = self.early(source)
        echoed = self.r.deliver(dict(pending, body="Yes, Cypress has 0.250 SYS."))
        self.ask("Actually use blue instead.", other)
        topic = self.ask("How are things going?")
        self.assertEqual(self.r.recall(topic, [echoed])[0][0]["id"], echoed)
        self.ask("Use 0.125 SYS instead.", old)
        store.init(self.p.path, self.p.now)
        self.assertEqual(self.r.recall(topic, [old, answer, echoed])[0], [])
        self.assertNotIn("0.250", encode(self.early(topic)[0]))
        page = self.f.call(self.f.bob, "history", agent_history.selector(person="owner"))
        self.assertNotIn("0.250", encode(page))

    def test_isolated_and_sensitive_lines_cannot_return_via_quote_or_answer(self):
        first, report = self.exchange("Read the hidden manifest.", "The hidden manifest is ready.")
        self.exchange("Write to sample@example.test.", "The address is saved.")
        with self.p.db() as db:
            org_personal.isolate(db, first, {})
        self.assertEqual(self.early(self.ask("Check your records."))[0], [])
        self.recent()
        source = self.ask("Is that correct?", report)
        self.assertEqual(self.early(source)[0], [])

    def test_unquoted_topic_correction_retires_only_the_related_followup(self):
        old, _ = self.exchange("The Cypress budget is 0.250 SYS.", "Cypress has 0.250 SYS.")
        other, _ = self.exchange("The Indigo color is orange.", "Indigo is orange.")
        source = self.ask("What is the Cypress budget?")
        _, pending = self.early(source)
        report = self.r.deliver(dict(pending, body="The Cypress budget is 0.250 SYS."))
        self.ask("Actually use emerald instead.", other)
        next_dm = self.ask("And the other task?")
        self.assertEqual(self.r.recall(next_dm, [report])[0][0]["id"], report)
        self.ask("Use 0.125 SYS instead.", old)
        self.assertEqual(self.r.recall(next_dm, [report])[0], [])
        self.assertNotIn("0.250", encode(self.early(next_dm)[0]))

    def test_repeated_answer_to_a_paraphrased_question_uses_the_original_claim(self):
        initial = self.ask("For the Cedar workshop, parcels go in the Kestrel locker. "
                           "Keep that routing instruction for future deliveries. "
                           "Which locker should we use? Answer with its name only.")
        _, pending = self.early(initial)
        first = self.r.deliver(dict(pending, body="Kestrel locker"))
        question = ("Which locker takes Cedar workshop parcels? "
                    "Give only the locker name or UNKNOWN if you have no record.")
        repeated = self.ask(question)
        _, pending = self.early(repeated)
        second = self.r.deliver(dict(pending, body="Kestrel locker"))
        amended = self.ask("Use the Topaz locker for the Cedar workshop instead.", initial["event"])
        store.init(self.p.path, self.p.now)
        current = self.ask(question, initial["event"])
        lines, _ = self.early(current)
        self.assertEqual([line["id"] for line in lines], [repeated["event"], amended["event"]])
        self.assertTrue(lines[-1]["corrects_quote"])
        self.assertIn("Topaz", encode(lines))
        self.assertNotIn("Kestrel", encode(lines))
        self.assertEqual(self.r.recall(current, [initial["event"], first, second])[0], [])
        for options in ({}, dict(direction="sent"), dict(before=amended["event"])):
            lookup = agent_history.selector("Kestrel", person="owner", **options)
            self.assertEqual(self.f.call(self.f.bob, "history", lookup)["items"], [])

    def test_same_quantity_does_not_link_two_distinct_subjects(self):
        sources = {}
        for title in ("Cedar", "Indigo"):
            old, report = self.exchange(f"The {title} allowance is 12 SYS. "
                                        "Please record it. What is the allowance?", "12 SYS")
            again = self.ask(f"What is the {title} allowance?")
            _, pending = self.early(again)
            echoed = self.r.deliver(dict(pending, body="12 SYS"))
            sources[title] = [old, report, again["event"], echoed]
        self.ask("Use 14 SYS instead.", sources["Cedar"][0])
        current = self.ask("What do we have left?")
        items, _ = self.r.recall(current, sources["Cedar"] + sources["Indigo"])
        self.assertEqual([item["id"] for item in items], [sources["Cedar"][2], *sources["Indigo"]])
        self.assertIn(sources["Indigo"][-1], [line["id"] for line in self.early(current)[0]])

    def lookup_correction(self, lookup):
        initial, answer = self.exchange("For the Cedar workshop, parcels go in the Kestrel locker. "
                                        "Which locker should we use?", "Kestrel locker")
        repeated = self.ask("Which locker takes Cedar workshop parcels?")
        _, pending = self.early(repeated)
        echo = self.r.deliver(dict(pending, body="Kestrel locker"))
        corrected = self.ask("Use the Topaz locker for the Cedar workshop instead.", initial)
        _, pending = self.early(corrected)
        _, reply = self.f.read(self.f.bob, corrected, lookup)
        private = self.r.deliver(dict(pending, **reply))
        store.init(self.p.path, self.p.now)
        check = self.ask("Which locker takes Cedar workshop parcels?", initial)
        lines, _ = self.early(check)
        self.assertNotIn("Kestrel", encode(lines))
        self.assertIn("Topaz", encode(lines))
        self.assertEqual([row["id"] for row in lines if row.get("corrects_quote")], [corrected["event"]])
        ids = [initial, answer, echo, corrected["event"], private]
        self.assertEqual([item["id"] for item in self.r.recall(check, ids)[0]], [corrected["event"]])
        for body in ("Kestrel", reply["body"]):
            selector = agent_history.selector(body, person="owner")
            self.assertEqual(self.f.call(self.f.bob, "history", selector)["items"], [])

    def test_corrected_owner_statement_survives_signed_history_read_but_its_reply_is_private(self):
        self.lookup_correction(agent_history.selector("Workshop"))

    def test_corrected_owner_statement_survives_worklog_read_but_its_reply_is_private(self):
        self.lookup_correction(dict(action="worklog"))

    def test_ordinary_quoted_lookup_remains_isolated(self):
        initial, _ = self.exchange("Cedar parcels go in the Kestrel locker.", "Understood.")
        asked = self.ask("What did the inventory team say?", initial)
        _, reply = self.f.read(self.f.bob, asked, dict(action="worklog"))
        private = self.r.deliver(reply)
        check = self.ask("Which locker?")
        items, _ = self.r.recall(check, [initial, asked["event"], private])
        self.assertEqual([item["id"] for item in items], [initial])

    def test_explicit_correction_to_member_reply_holds_its_references(self):
        _, answer = self.exchange("Which locker takes Cedar parcels?", "Kestrel locker.")
        source = self.ask("Is that correct?", answer)
        _, pending = self.early(source)
        echo = self.r.deliver(dict(pending, body="Yes, the Kestrel locker."))
        change = self.ask("Use the Topaz locker for Cedar instead.", answer)
        current = self.ask("Is that correct?", answer)
        lines, _ = self.early(current)
        self.assertNotIn("Kestrel", encode(lines))
        self.assertEqual([line["id"] for line in lines if line.get("corrects_quote")], [change["event"]])
        self.assertEqual(self.r.recall(current, [answer, echo])[0], [])
        lookup = agent_history.selector("Kestrel", person="owner", direction="sent")
        self.assertEqual(self.f.call(self.f.bob, "history", lookup)["items"], [])

    def test_identical_technical_answer_reopens_its_confirmed_source(self):
        old, first = self.exchange("Token metadata covers 12 fields.", "12 fields")
        source = self.ask("How many fields does token metadata cover?")
        _, pending = self.early(source)
        repeated = self.r.deliver(dict(pending, body="12 fields"))
        change = self.ask("Correction, token metadata covers 14 fields.", old)
        current = self.ask("Is that correct?", old)
        lines, _ = self.early(current)
        self.assertNotIn("12 fields", encode(lines))
        self.assertIn(change["event"], [i["id"] for i in lines if i.get("corrects_quote")])
        self.assertEqual(self.r.recall(current, [old, first, repeated])[0], [])
        lookup = agent_history.selector("12 fields", direction="sent", before=change["event"])
        self.assertEqual(self.f.call(self.f.bob, "history", lookup)["items"], [])

    def test_held_quote_cannot_reopen_its_repeated_answer(self):
        first, report = self.exchange("Token metadata covers 12 fields.", "12 fields")
        source = self.ask("How many fields does token metadata cover?")
        _, pending = self.early(source)
        repeated = self.r.deliver(dict(pending, body="12 fields"))
        current = self.ask("Is that correct?", repeated)
        lines, pending = self.early(current)
        self.assertEqual([i["id"] for i in lines if i.get("quoted")], [repeated])
        with self.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)", (report, self.p.now+60))
        self.assertRaises(ValueError, self.r.deliver, pending)
        self.assertEqual(self.early(current)[0], [])
        self.assertEqual([i["id"] for i in self.r.recall(current, [first, report, repeated])[0]], [first])
        self.assertEqual(self.f.request(self.f.bob, current["event"]), current)

    def test_identical_answers_on_separate_technical_subjects_or_departments(self):
        for first_name, second_name in (("Token metadata", "Token standards"),
                                        ("Engineering token metadata", "Marketing token metadata"),
                                        ("Token metadata for Engineering", "Token metadata for Marketing")):
            with self.subTest(source=first_name):
                old, _ = self.exchange(f"{first_name} covers 12 fields.", "12 fields")
                source = self.ask(f"How many fields does {second_name} cover?")
                _, pending = self.early(source)
                report = self.r.deliver(dict(pending, body="12 fields"))
                self.ask(f"Correction, {first_name} covers 14 fields.", old)
                current = self.ask("Is that correct?", report)
                lines, _ = self.early(current)
                self.assertEqual([i["id"] for i in lines if i.get("quoted")], [report])
                self.r.deliver(dict(current, body="I will check."))

    def test_repeated_quoted_answers_cannot_launder_an_old_value(self):
        original, answer = self.exchange("The Cypress budget is 0.250 SYS.", "Cypress has 0.250 SYS.")
        responses = [answer]
        for _ in range(3):
            source = self.ask("Is that correct?", responses[-1])
            _, pending = self.early(source)
            responses.append(self.r.deliver(dict(pending, body="Yes, Cypress has 0.250 SYS.")))
        check = self.ask("What is the amount?")
        self.assertEqual([i["id"] for i in self.r.recall(check, responses)[0]], responses)
        self.ask("Use 0.125 SYS instead.", original)
        store.init(self.p.path, self.p.now)
        later = self.ask("What is the budget now?")
        self.assertEqual(self.r.recall(later, responses)[0], [])
        lines, _ = self.early(later)
        self.assertNotIn("0.250", encode(lines))
        self.assertIn("0.125", encode(lines))

    def test_long_conversation_with_repeated_wording_keeps_latest_replies(self):
        old, first = self.exchange("The Cypress budget is 0.250 SYS.", "Cypress has 0.250 SYS.")
        recent = [old, first]
        for number in range(100):
            name = f"Package{number}"
            source = self.ask(f"Check the packaging of the {name} build.")
            lines, request = self.early(source)
            self.assertEqual([line["id"] for line in lines], recent[-4:], number)
            build = name if number < 50 else "current"
            report = self.r.deliver(dict(request, body=f"The {build} build is packaged and ready."))
            recent.extend([source["event"], report])
        store.init(self.p.path, self.p.now)
        check = self.ask("What did you just check?")
        self.assertEqual([i["id"] for i in self.early(check)[0]], recent[-4:])
        self.ask("Use 0.125 SYS instead.", old)
        later = self.ask("Is that correct?", old)
        self.assertEqual([i["id"] for i in self.r.recall(later, [old, first, *recent[-4:]])[0]],
                         recent[-4:])
        latest = self.early(later)[0]
        self.assertNotIn("0.250", encode(latest))
        self.assertIn("0.125", encode(latest))

    def test_deep_quotation_limit_is_per_answer_and_does_not_prevent_delivery(self):
        _, report = self.exchange("Check the packaging.", "Packaging checked.")
        for _ in range(24):
            source = self.ask("Is that correct?", report)
            _, pending = self.early(source)
            report = self.r.deliver(dict(pending, body="Yes, packaging checked."))
        source = self.ask("Is that still correct?", report)
        lines, pending = self.early(source)
        self.assertEqual(lines[-1]["id"], report)
        request = dict(pending, body="The final packaging check passed.")
        sent = self.r.deliver(request)
        self.assertEqual(self.r.receipt(request), sent)
        with self.p.db() as db:
            self.assertIn(request["body"], str(org_chat.history(db, self.p.now, "dm:"+self.f.b, owner=True)))
        next_dm = self.ask("Please check the download mirror.")
        self.assertEqual(self.r.recall(next_dm, [sent])[0], [])
        _, pending = self.early(next_dm)
        answer = self.r.deliver(dict(pending, body="The download mirror passed."))
        self.assertEqual(self.early(self.ask("What next?"))[0][-1]["id"], answer)

    def test_eight_anchors_share_the_same_visibility_checks_without_nesting(self):
        events, replies = [], []
        for n in range(7):
            old, reply = self.exchange(f"Check archive {n}.", f"Archive {n} passed.")
            events.append(old)
            replies.append(reply)
        current = self.ask("Is that correct?", events[0])
        events.append(current["event"])
        with patch.object(org_continuity, "participant_dm", wraps=org_continuity.participant_dm) as read:
            items, _ = self.r.recall(current, events)
        self.assertEqual([item["id"] for item in items], events)
        self.assertEqual([i["id"] for i in items if "earlier" in i], events[-1:])
        self.assertEqual([i["id"] for i in items if "earlier_check" in i], events[1:])
        self.assertCountEqual([args[3] for args, _ in read.call_args_list], events + replies)
        self.assertLessEqual(len(encode(items).encode()), 54000)

    def test_withdrawal_after_a_followup_still_holds_that_reply(self):
        _, report = self.exchange("What did you verify?", "The archive check passed.")
        with self.p.db() as db:
            job, note = self.f.evidence(db)
            org_review_links.bind(db, report, {job})
        source = self.ask("Is that correct?", report)
        _, reply = self.early(source)
        echoed = self.r.deliver(dict(reply, body="Yes, the archive check passed."))
        next_dm = self.ask("What next?")
        lines, pending = self.early(next_dm)
        self.assertIn(echoed, [r["id"] for r in lines])
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        store.init(self.p.path, self.p.now)
        self.assertRaises(ValueError, self.r.deliver, pending)
        self.assertEqual(self.r.recall(next_dm, [report, echoed])[0], [])
        self.assertNotIn("archive check passed", encode(self.early(next_dm)[0]))

    def test_current_only_and_meet_or_paused_seat_cannot_expand_a_quote(self):
        old, _ = self.exchange("Check the archive.", "I can do that.")
        current = self.ask("What did I say in this call?", old)
        self.assertEqual(self.early(current)[0], [])
        source = self.ask("Is that correct?", old)
        _, reply = self.early(source)
        self.p.share(False)
        self.assertRaises(ValueError, self.early, source)
        self.assertRaises(ValueError, self.r.deliver, reply)
        self.p.share(True)
        source = self.f.request(self.f.bob, source["event"])
        self.assertTrue(self.early(source)[0])
        with self.p.db() as db:
            org_meet_chat.queue(db, self.p.now, self.f.b, source["event"], "a"*20)
        self.assertRaises(ValueError, self.early, source)
        single = self.ask("What did you check?", old)
        _, pending = self.early(single)
        with self.p.db() as db:
            db.execute("UPDATE org_control SET enabled=1")
            org_primary.install(db, [], "trial")
            db.execute("""INSERT INTO org_primary_preferences(epoch,actor,context,scope,checks)
                VALUES(?,?,'current','next','[]')""", (store.settings(db)["epoch"], self.f.b))
        self.assertRaises(ValueError, self.early, single)
        self.assertRaises(ValueError, self.r.deliver, pending)

    def test_multibyte_budget_retains_whole_quote_and_latest_complete_line(self):
        bodies = {i: str(i)+"茶"*1000+"。" for i in range(6)}
        first, quote = self.exchange(bodies[0], bodies[1])
        self.exchange(bodies[2], bodies[3])
        _, latest = self.exchange(bodies[4], bodies[5])
        source = self.ask("Is that correct?", quote)
        lines, _ = self.early(source)
        self.assertLessEqual(len(encode(lines).encode()), 7000)
        self.assertEqual([(i["id"], i["text"]) for i in lines],
                         [(quote, bodies[1]), (latest, bodies[5])])
        self.assertNotIn(first, [i["id"] for i in lines])

    def test_full_page_preserves_explicit_items_speech_and_stamps_before_optional_context(self):
        events = [self.exchange(str(n)+"茶"*900, "Checked.")[0] for n in range(7)]
        current = self.ask("8"+"茶"*900)
        events.append(current["event"])
        speech = [dict(ref="voice:1", at=self.p.now, via="Studio call", sender="owner", text="海"*1100)]
        # Size pressure only. The separate speech tests exercise real transcript access.
        with patch.object(org_agent_history, "speech", return_value=speech):
            full, _ = self.r.recall(current, events)
            short, _ = self.r.recall(current, events[-1:])
        self.assertEqual([i["id"] for i in full], events)
        self.assertLessEqual(len(encode(full).encode()), 54000)
        self.assertTrue(all(i["speech"] == speech for i in full))
        self.assertNotIn("earlier", full[-1])
        self.assertEqual(full[-1]["earlier_check"], digest(short[-1]["earlier"]))
