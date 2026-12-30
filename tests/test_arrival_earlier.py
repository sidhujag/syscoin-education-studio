"""The automatic typed context on a signed owner mail read is local to this seat."""
from unittest import TestCase

from studio import agent_arrival, agent_history, org_chat
from studio import org_knowledge, org_meet_chat, org_personal
from studio import org_review_links, org_store as store
from studio.agent_store import digest, encode
from tests import test_org_arrival_recall as signed


class Earlier(TestCase):
    def setUp(self):
        self.r = signed.Recall()
        self.addCleanup(self.r.doCleanups)
        self.r.setUp()
        self.f, self.p = self.r.f, self.r.p

    def ask(self, body, parent=None, *, supersedes=None):
        if parent is None:
            return self.r.ask(body)
        key = self.f.owner("message", member_id=self.f.b, body=body, reply_to=parent,
                           **({"supersedes":supersedes} if supersedes is not None else {}))["event_id"]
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
        self.f.restart()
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
            self.f.owner("message", member_id=self.f.b, body="Use 0.125 SYS instead.", reply_to=old,supersedes=old)
            return self.p.exchange(packet)

        self.assertRaises(ValueError, agent_arrival.call, self.f.bob.agent, "deliver", pending, correct)
        self.assertEqual(self.f.request(self.f.bob, source["event"]), source)
        self.assertTrue(any(i.get("superseded_sources") for i in self.early(source)[0]))
        self.assertRaises(ValueError, self.r.deliver, pending)

    def test_amendments_to_another_seat_or_newer_message_leave_the_pending_question_alone(self):
        other = self.f.ask(self.f.dan, "First project scheduled.")
        self.recent()
        question = self.ask("What about the other project?")
        before = self.early(question)
        self.f.owner("message", member_id=self.f.d, body="First project postponed.",
                     reply_to=other["event"], supersedes=other["event"])
        later = self.ask("Ship the newsletter on Monday.")["event"]
        self.ask("Ship the newsletter on Tuesday.", later, supersedes=later)
        self.assertEqual(self.early(question), before)
        self.r.deliver(before[1])

    def test_editing_an_edit_rechecks_the_pending_answer_without_changing_the_question(self):
        old, _ = self.exchange("Use cobalt ink.", "I will check the design.")
        self.recent()
        question = self.ask("What ink do we need?")
        original = self.early(question)
        self.assertNotIn(old, [item["id"] for item in original[0]])
        first = self.ask("Use teal ink.", old, supersedes=old)["event"]
        amended = self.early(question)
        self.assertNotEqual(amended[1]["recall_check"], original[1]["recall_check"])
        self.ask("Use vermilion ink.", first, supersedes=first)
        self.assertEqual(self.f.request(self.f.bob, question["event"]), question)
        self.assertRaises(ValueError, self.r.deliver, amended[1])
        current = self.early(question)
        self.assertNotEqual(current[1]["recall_check"], amended[1]["recall_check"])
        self.r.deliver(dict(current[1], body="Vermilion ink."))

    def test_quoted_answer_receipt_matches_current_signed_source_markers(self):
        from studio import agent_messages,agent_observation_turn as attention
        original,answer=self.exchange("Which image passed?","Alpine passed.")
        parent=self.ask("Is that correct?",answer)
        _,pending=self.early(parent)
        command=dict(pending,body="Yes, Alpine passed.")
        sent=self.r.deliver(command)
        proof=dict(receipt=parent["event"],checksum=digest(command))
        agent=self.f.bob.agent
        with agent.store() as db:
            row=next(i for i in attention.observations(db,agent,["studio_chat"]) if i["source_id"]==sent)
        self.ask("Use Pine instead.",original,supersedes=original)
        self.f.restart()
        signed,=agent_messages.events(agent,self.p.exchange,after=sent-1,limit=1)["events"]
        self.assertEqual(signed["superseded_sources"],[original])
        receipt=self.f.call(self.f.bob,"poll",proof)
        self.assertEqual(receipt["observation"]["superseded_sources"],[original])
        self.assertEqual(agent_messages.event_body_stamp(row["scope"],receipt["observation"]),
                         agent_messages.event_body_stamp(row["scope"],signed))
        with agent.store() as db:
            self.assertIsNone(attention.open_observation(db,agent,attention.pin_item(row)))
            fresh,=attention.open_ids(db,agent,[row["id"]])
            self.assertEqual(fresh["body"]["superseded_sources"],[original])
            self.assertEqual(fresh["body"]["text"],command["body"])
        with self.p.db() as db:
            org_personal.isolate(db,original,{})
        hidden=self.f.call(self.f.bob,"poll",proof)
        self.assertNotIn("superseded_sources",hidden.get("observation",{}))

    def test_superseded_old_quote_carries_only_its_current_correction(self):
        old, _ = self.exchange("The Cypress budget is 0.250 SYS.", "The budget is 0.250 SYS.")
        amended = self.ask("Use 0.125 SYS instead.", old,supersedes=old)
        self.r.deliver(dict(amended, body="Cypress now has 0.125 SYS."))
        recent = self.recent()
        source = self.ask("Is that correct?", old)
        lines, _ = self.early(source)
        self.assertEqual([line["id"] for line in lines], [old, *recent])
        self.assertTrue(lines[0]["quoted"])
        self.assertEqual(lines[0]["superseded_by"],amended["event"])
        self.assertIn("0.250", encode(lines))


    def test_isolated_and_sensitive_lines_cannot_return_via_quote_or_answer(self):
        first, report = self.exchange("Read the hidden manifest.", "The hidden manifest is ready.")
        self.exchange("Write to sample@example.test.", "The address is saved.")
        with self.p.db() as db:
            org_personal.isolate(db, first, {})
        self.assertEqual(self.early(self.ask("Check your records."))[0], [])
        self.recent()
        source = self.ask("Is that correct?", report)
        self.assertEqual(self.early(source)[0], [])




    def lookup_correction(self, lookup):
        initial, answer = self.exchange("For the Cedar workshop, parcels go in the Kestrel locker. "
                                        "Which locker should we use?", "Kestrel locker")
        repeated = self.ask("Which locker takes Cedar workshop parcels?")
        _, pending = self.early(repeated)
        echo = self.r.deliver(dict(pending, body="Kestrel locker"))
        corrected = self.ask("Use the Topaz locker for the Cedar workshop instead.", initial,supersedes=initial)
        _, pending = self.early(corrected)
        _, reply = self.f.read(self.f.bob, corrected, lookup)
        private = self.r.deliver(dict(pending, **reply))
        self.f.restart()
        check = self.ask("Which locker takes Cedar workshop parcels?", initial)
        lines, _ = self.early(check)
        self.assertTrue(any(row.get("superseded_by")==corrected["event"] for row in lines))
        ids = [initial, answer, echo, corrected["event"], private]
        self.assertEqual([item["id"] for item in self.r.recall(check, ids)[0]], ids[:-1])
        selector = agent_history.selector(reply["body"], person="owner")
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



    def test_held_quote_cannot_reopen_its_repeated_answer(self):
        first, report = self.exchange("Token metadata covers 12 fields.", "12 fields")
        source = self.ask("How many fields does token metadata cover?",report)
        _, pending = self.early(source)
        repeated = self.r.deliver(dict(pending, body="12 fields"))
        current = self.ask("Is that correct?", repeated)
        lines, pending = self.early(current)
        self.assertEqual([i["id"] for i in lines if i.get("quoted")], [repeated])
        with self.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)", (report, self.p.now+60))
        self.assertRaises(ValueError, self.r.deliver, pending)
        self.assertEqual(self.early(current)[0], [])
        self.assertEqual([i["id"] for i in self.r.recall(current, [first, report, repeated])[0]], [first])
        self.assertEqual(self.f.request(self.f.bob, current["event"]), current)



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
        self.f.restart()
        check = self.ask("What did you just check?")
        self.assertEqual([i["id"] for i in self.early(check)[0]], recent[-4:])
        corrected=self.ask("Use 0.125 SYS instead.", old,supersedes=old)
        later = self.ask("Is that correct?", old)
        archived=self.r.recall(later, [old, first, *recent[-4:]])[0]
        self.assertEqual([i["id"] for i in archived],[old, first,*recent[-4:]])
        self.assertEqual(archived[0]["superseded_by"],corrected["event"])
        self.assertEqual(archived[1]["superseded_sources"],[old])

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
        items, _ = self.r.recall(current, events)
        self.assertEqual([item["id"] for item in items], events)
        self.assertEqual([i["id"] for i in items if "earlier" in i], events[-1:])
        self.assertEqual([i["id"] for i in items if "earlier_check" in i], events[1:])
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
        self.f.restart()
        self.assertRaises(ValueError, self.r.deliver, pending)
        self.assertEqual(self.r.recall(next_dm, [report, echoed])[0], [])
        self.assertNotIn("archive check passed", encode(self.early(next_dm)[0]))

    def test_meet_paused_or_departed_seat_cannot_expand_a_quote(self):
        old, _ = self.exchange("Check the archive.", "I can do that.")
        current = self.ask("What did I say in this call?", old)
        self.assertEqual([(row["id"], row["text"], row["quoted"]) for row in self.early(current)[0]],
                         [(old, "Check the archive.", True)])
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
        self.f.call(self.f.bob,"leave",{})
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

    def test_full_page_preserves_explicit_items_and_stamps_before_optional_context(self):
        # Use complete, visible typed history to fill the page. Private speech
        # remains on the worker and cannot supply padding for a Studio lookup.
        bodies = [str(n)+"🌊"*1330 for n in range(7)]
        with self.p.db() as db:
            events = [store.event(db, self.p.now, "owner", "message", "🌲"*120,
                                  body, peer=self.f.b) for body in bodies]
        question = "8"+"🌊"*1100
        current = self.ask(question)
        events.append(current["event"])
        full, _ = self.r.recall(current, events)
        short, _ = self.r.recall(current, events[-1:])
        self.assertEqual([i["id"] for i in full], events)
        self.assertEqual([i["text"] for i in full], bodies+[question])
        self.assertTrue(all("speech" not in i for i in full))
        self.assertLessEqual(len(encode(full).encode()), 54000)
        self.assertGreater(len(encode(full).encode())+len(encode(short[-1]["earlier"]).encode()), 54000)
        self.assertNotIn("earlier", full[-1])
        self.assertEqual(full[-1]["earlier_check"], digest(short[-1]["earlier"]))
