"""Historical call notes and private recall on a real signed worker mailbox."""
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from studio import cloud_voice as voice, org_knowledge
from tests import test_agent_memory_mail as mail, test_independent_voice as calls
from tests import test_independent_voice_mail as room
from tests.test_agent_mail_context import decision
from tests.meet_legacy_fixture import seed_private


ASK = "what about that?"
HEARD = "The compiler build is ready for Cypress."
SAID = "I verified it on a cobalt machine."
LESSON = "Olivine belongs beside compiler traces."


@skipUnless(find_spec("agents"), "Voice setup needs the hosted SDK.")
class Inbox(TestCase):
    def setUp(self):
        v = self.v = room.VoiceMail()
        self.addCleanup(v.doCleanups)
        v.setUp()
        self.w, self.p, self.model = v.worker, v.p, v.model
        self.meeting = False

    def teach(self):
        # No term shared by the short follow-up and this lesson.
        self.original = self.w.ask("The compiler release uses Magnolia.")
        self.model.return_value = mail.offer(lesson=LESSON, topic="compiler")
        self.w.wake()

    def open(self, meeting=False):
        self.meeting = meeting
        if meeting:
            self.ticket = self.v.join()
        else:
            self.ticket = calls.PRIVATE
            voice.reserve(self.v.service, self.v.actor, self.ticket)
            voice.preflight(self.v.service, self.ticket, admitted=True)
            voice.mark_live(self.v.service, self.ticket, "live_private")
        self.offset = 0

    def speak(self, heard=HEARD, said=SAID):
        lines = [calls.line(heard, self.offset)]
        if said:
            lines.append(dict(calls.line(said, self.offset + 600), role="assistant"))
        self.offset += 2000
        self.p.now += 2
        if self.meeting:
            from tests.meet_legacy_fixture import seed
            self.assertEqual(seed(self.v.service,self.ticket,lines,now=self.p.now),len(lines))
        else:
            # Existing historical note fixtures exercise the retained reader.
            # Live private-call ingress must never persist these lines.
            self.assertEqual(seed_private(self.v.service,self.ticket,lines,now=self.p.now),len(lines))

    def ask(self, question=ASK):
        return self.v.dm(question) if self.meeting else self.w.ask(question)

    def recalls(self, event):
        return [packet["recall"] for packet in self.w.c.requests("poll")
                if packet.get("event") == event and "recall" in packet]

    def speech(self):
        cards = self.w.packet()["your_memory"]["reminders"]
        return [line for card in cards if card["kind"] == "speech" for line in card["sources"]]

    def follow(self, meeting):
        self.teach()
        self.open(meeting)
        self.speak()
        event = self.ask()
        if meeting:
            self.v.pump()
        self.model.return_value = mail.offer("I can explain the check.",action="answer_meet" if meeting else "answer")
        self.w.wake()
        self.assertEqual([(s["sender"],s["text"]) for s in self.speech()],
                         [("you", SAID), ("participant" if meeting else "owner", HEARD)])
        packet = str(self.w.packet()["your_memory"])
        for text in (self.w.secret, self.w.profile) if meeting else (self.w.secret, self.w.profile, LESSON):
            self.assertIn(text, packet)
            self.assertNotIn(text, str(self.p.sent))
        self.assertNotIn("live_refs", packet)
        self.assertEqual(self.recalls(event), [[event], [event,self.original], [event,self.original]])
        delivered = self.w.c.requests("deliver")[-1]
        self.assertEqual(delivered["recall"], [event,self.original])
        self.assertEqual(len(delivered["recall_check"]), 64)
        self.assertEqual(self.v.chat()["items"][-1]["answers"], [event])
        self.assertEqual(self.model.call_count, 2)
        self.assertNotIn(HEARD, str(self.p.sent))
        self.assertNotIn(SAID, str(self.p.sent))
        if meeting:
            self.v.pump()
            # A historical central visit is not the worker-local memory source.
            # Its signed page cannot reopen an unrelated earlier DM; the
            # deliberately composed current reply can cross without the lesson.
            self.assertNotIn(LESSON, packet)
            self.assertEqual(len(self.v.frames), 2)
            self.assertTrue(self.v.frames[0]["content"].endswith(ASK))
            self.assertTrue(self.v.frames[1]["content"].endswith("I can explain the check."))
            self.assertNotIn(LESSON, str(self.v.frames))
            voice.end(self.v.service, self.ticket)
            self.w.ask("What about the compiler?")
            self.model.return_value = mail.offer("I can check the compiler privately.")
            self.w.wake()
            self.assertIn(LESSON, str(self.w.packet()))
            self.assertNotIn(LESSON, str(self.p.sent))

    def test_private_followup_adds_the_spoken_topic_without_another_generation(self):
        self.follow(False)

    def test_archived_meet_visit_is_scoped_and_original_dm_lesson_remains(self):
        self.follow(True)

    def test_meet_without_private_sources_still_receives_the_reply(self):
        self.open(True)
        self.speak()
        event = self.ask()
        self.v.pump()
        self.v.reply("Both were addressed.")
        self.v.pump()
        self.assertEqual(len(self.v.frames), 2)
        self.assertNotIn(HEARD, str(self.v.frames))
        self.assertEqual(self.recalls(event), [[event],[event]])

    def test_old_call_supplies_no_extra_ranking_hint(self):
        self.teach()
        self.open()
        self.speak()
        voice.end(self.v.service, self.ticket)
        event = self.ask()
        self.v.reply("Please clarify.")
        self.assertEqual(len(self.speech()), 2)
        self.assertNotIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.recalls(event), [[event],[event]])

    def test_current_only_scope_does_not_expand_a_personal_search(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask("What did I say in this call?")
        self.v.reply("I need a little more detail.")
        self.assertNotIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.speech(), [])
        self.assertEqual(self.recalls(event), [[event],[event]])

    def test_explicit_current_visit_quote_does_not_admit_older_dm(self):
        self.teach()
        self.open(True)
        text="The current visit quoted source is the violet ticket."
        quoted=self.v.dm(text)
        self.v.pump()
        self.v.reply("Noted.")
        self.v.dm("Unrelated later visit message.")
        self.v.pump()
        self.v.reply("Noted.")
        self.v.dm("What did I say in this call?",reply_to=quoted)
        self.v.pump()
        self.v.reply("Please clarify.")
        rows=self.w.packet()["your_memory"].get("recent_dialogue",[])
        self.assertEqual([(r["id"],r["text"],r.get("quoted")) for r in rows],[(quoted,text,True)])
        self.assertNotIn(LESSON,str(self.w.packet()["your_memory"]))
        from studio import agent_arrival, agent_arrival_mail
        event=self.v.dm("What did I say in this call?",reply_to=self.original)
        self.v.pump()
        msg=next(m for m in agent_arrival_mail.poll(self.v.f.a,self.p.exchange)["result"]["messages"] if m["id"]==event)
        page=agent_arrival.call(self.v.f.a,"poll",dict(event=event,source=msg["source"],recall=[event]),self.p.exchange)["result"]
        self.assertFalse(page["items"][0].get("earlier"))
        self.assertNotIn(LESSON,str(page))

    def test_no_memory_no_automatic_read(self):
        self.teach()
        self.open()
        self.speak()
        self.v.f.a.memory(enabled=False)
        event = self.ask()
        self.model.return_value = decision("answer", "What part?")
        self.w.wake()
        self.assertNotIn("your_memory", self.w.packet())
        self.assertEqual(self.recalls(event), [])

    def test_repeated_signed_read_rejects_changed_speech_before_the_model(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask()
        def withdraw(packet):
            if packet["action"] == "poll" and packet["data"].get("recall") == [event,self.original]:
                with self.p.db() as db:
                    note = db.execute("SELECT note FROM org_spoken WHERE speaker='user'").fetchone()[0]
                    org_knowledge.withdraw(db, note, now=self.p.now)
            return self.p.exchange(packet)
        self.w.wake("held", withdraw)
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(len(self.w.c.requests("deliver")), 1)

    def test_hangup_during_an_owner_answer_preserves_the_finalized_evidence(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask()
        def answer(*args, **kwargs):
            voice.end(self.v.service, self.ticket)
            return mail.offer("I can explain.")
        self.model.side_effect = answer
        self.w.wake()
        self.assertIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.w.c.requests("deliver")[-1]["recall"], [event,self.original])

    def test_optional_card_offer_does_not_revise_plain_reply_on_call_transition(self):
        from studio import agent_messages,agent_chat
        event=self.ask("Show the current checks.")
        agent=self.w.f.a
        old,=[m for m in agent_messages.poll(agent,self.p.exchange)["result"]["messages"] if m["id"]==event]
        self.assertIn("reply_card",old)
        self.open()
        current,=[m for m in agent_messages.poll(agent,self.p.exchange)["result"]["messages"] if m["id"]==event]
        self.assertNotIn("reply_card",current)
        self.assertEqual(current["source"],old["source"])
        card={"title":"Checks","text":"Ready.","data":{"ready":True}}
        with self.assertRaises(ValueError):
            agent_messages.deliver(agent,event,agent_chat.INTERACTIVE_BODY,self.p.exchange,
                source=old["source"],attachment=card,reply_card=old["reply_card"])
        reply=agent_messages.deliver(agent,event,"Ready.",self.p.exchange,source=old["source"])["result"]
        self.assertEqual(reply["state"],"delivered")
        self.assertEqual(self.v.chat()["items"][-1]["body"],"Ready.")

    def test_paid_card_draft_keeps_original_offer_when_call_opens(self):
        import json
        from studio import agent_messages
        event=self.ask("Show the current checks.")
        initial,=[m for m in agent_messages.poll(self.w.f.a,self.p.exchange)["result"]["messages"] if m["id"]==event]
        card={"title":"Checks","text":"Ready.","data":{"ready":True}}
        def choose(*args,**kwargs):
            self.assertIn("answer_card",kwargs["schema"]["properties"]["action"]["enum"])
            self.open()
            return mail.offer(json.dumps(card),action="answer_card")
        self.model.side_effect=choose
        state=self.w.c.wake(cold=True)
        self.assertIn(state,("held","check slot"))
        self.assertEqual(self.model.call_count,1)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(event,)).fetchone())
        with self.w.c.actor.store() as db:
            raw,=db.execute("SELECT proposed FROM agent_model_runs WHERE state='completed'").fetchone()
            self.assertEqual(json.loads(raw)["reply_card"],initial["reply_card"])
        self.assertIn(self.w.c.wake(cold=True),("held","idle","check slot"))
        self.assertEqual(self.model.call_count,1)

    def test_named_older_topic_can_be_looked_up_during_an_active_call(self):
        self.open()
        self.speak("The Juniper schedule uses a violet ticket.", "Juniper passed on the second try.")
        self.speak("The first parcel arrived.", "I marked it received.")
        self.speak("Another parcel is late.", "I will check the tracking.")
        event = self.ask()
        self.model.side_effect = [mail.offer("Juniper",action="history"), decision("answer","Second try.")]
        self.w.wake("ready")
        self.assertNotIn("Juniper", str(self.w.packet()))
        self.w.wake()
        page = self.w.packet()["page"]["speech"]
        self.assertEqual({row["sender"] for row in page}, {"owner","you"})
        self.assertIn("violet ticket", str(page))
        self.assertIn("second try", str(page))
        self.assertEqual(self.w.c.requests("deliver")[-1]["event"], event)
        other = self.p.agent.history("Juniper", transport=self.p.exchange)["studio"]
        self.assertNotIn("speech", other)
        self.assertNotIn("violet ticket", str(other))

    def test_spoken_correction_keeps_chronological_evidence(self):
        self.open()
        self.speak("The Cypress budget is 0.250 SYS.", "I will use 0.250 SYS for Cypress.")
        self.speak("The Cypress budget is now 0.075 SYS.", "")
        self.ask()
        self.v.reply("Thanks for the update.")
        new, old_answer, old = self.speech()
        self.assertIn("0.075", new["text"])
        self.assertIn("0.250", old["text"])
        self.assertIn("0.250", old_answer["text"])
        self.assertGreater(new["at"], old["at"])
        self.assertEqual((new["sender"],old_answer["sender"],old["sender"]),("owner","you","owner"))

    def test_typed_correction_keeps_chronological_evidence(self):
        self.open()
        self.speak("The Cypress budget is 0.250 SYS.", "I will use 0.250 SYS for Cypress.")
        self.ask("The Cypress budget is now 0.075 SYS.")
        self.v.reply("Noted.")
        self.ask()
        self.v.reply("I can check.")
        new, = [line for line in self.w.packet()["your_memory"]["recent_dialogue"]
                if "0.075" in line["text"]]
        old_answer, old = self.speech()
        self.assertIn("0.250", old["text"])
        self.assertIn("0.250", old_answer["text"])
        self.assertGreater(new["at"], old["at"])
        self.assertEqual((new["sender"],old_answer["sender"],old["sender"]),("owner","you","owner"))

    def test_topic_already_explicit_does_not_add_a_read(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask("What about the compiler?")
        self.v.reply("I can check.")
        self.assertIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.recalls(event), [[event,self.original],[event,self.original]])

    def test_citing_the_current_speech_keeps_a_reopenable_source_after_hangup(self):
        self.teach()
        self.open()
        self.speak()
        self.ask()
        self.v.reply("I will check.", topic="oak", lesson="Record a blue oak result.")
        voice.end(self.v.service, self.ticket)
        self.ask("What did we discuss about oak?")
        self.v.reply("I'll check the result.")
        self.assertIn("blue oak", str(self.w.packet()))
        self.assertNotIn("live_refs", str(self.w.packet()))

    def test_sharing_pause_during_rerank_is_not_a_fallback_to_an_unverified_prompt(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask()
        def pause(packet):
            if packet["action"] == "poll" and packet["data"].get("recall") == [event,self.original]:
                self.p.share(False)
            return self.p.exchange(packet)
        self.w.wake("held", pause)
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(len(self.w.c.requests("deliver")), 1)

    def test_reply_does_not_erase_the_prior_lesson_during_active_speech(self):
        self.teach()
        self.open()
        self.speak()
        event = self.ask()
        def amend(packet):
            if packet["action"] == "poll" and packet["data"].get("recall") == [event,self.original]:
                self.w.f.owner(body="Use Cherry for the compiler instead.",reply_to=self.original)
            return self.p.exchange(packet)
        # A later typed reply is not a signed withdrawal of the original.
        # The already-open question retains its exact prior references.
        self.w.wake("completed", amend)
        self.assertIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.w.c.requests("deliver")[-1]["recall"], [event,self.original])
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(len(self.w.c.requests("deliver")), 2)

    def test_unrelated_active_call_and_an_older_private_topic_do_not_mix_for_ranking(self):
        self.teach()
        self.open()
        self.speak()
        voice.end(self.v.service, self.ticket)
        self.p.now += 5
        self.open(True)
        self.speak("Lunch is ready.", "I will join.")
        event = self.ask()
        self.v.reply("Thanks.")
        self.assertNotIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.recalls(event), [[event],[event]])
        self.assertNotIn(HEARD, str(self.v.frames))

    def test_group_after_private_call_can_use_local_mind_without_live_owner_recall(self):
        self.teach()
        self.open()
        self.speak()
        self.ask()
        self.v.reply("Thanks.")
        self.v.f.group_question()
        self.model.return_value = decision("answer","Group only.")
        self.w.wake()
        for phrase in (HEARD, SAID, LESSON):
            self.assertNotIn(phrase, str(self.model.call_args))
        self.assertIn("your_memory",str(self.model.call_args))
        self.assertNotIn(self.w.secret,str(self.w.c.requests("deliver")))

    def test_meet_nonmatching_question_uses_both_recent_speakers(self):
        self.open(True)
        self.speak("The Cypress speaker is Emma.", "I can introduce her.")
        self.ask("What did they just say in Meet?")
        self.v.reply("The participant named Emma.")
        self.assertEqual([r["sender"] for r in self.speech()], ["you","participant"])
        self.assertIn("Emma", str(self.speech()))

    def test_unspecific_work_question_uses_participant_without_promoting_to_owner(self):
        self.open(True)
        self.speak("The Cypress speaker is Emma.", "")
        self.ask("Who just spoke about our work?")
        self.v.reply("I cannot confirm who spoke.")
        line, = self.speech()
        self.assertEqual(line["sender"], "participant")
        self.assertEqual(line["text"], "The Cypress speaker is Emma.")

    def test_request_for_a_meet_does_not_select_a_live_private_call_as_fallback(self):
        self.open()
        self.speak()
        self.ask("What did they just say in Meet?")
        self.v.reply("Could you give me more detail?")
        self.assertEqual(self.speech(), [])

    def test_new_unrelated_utterances_before_delivery_do_not_replace_earlier_evidence(self):
        self.open()
        self.speak()
        event = self.ask("Who just spoke about our work?")
        def later(*args, **kw):
            self.p.now += 3
            seed_private(self.v.service, self.ticket,[calls.line("A separate reminder.",5000)],now=self.p.now)
            return mail.offer("I heard Cypress.")
        self.model.side_effect = later
        self.w.wake()
        self.assertEqual(self.w.c.requests("deliver")[-1]["recall"], [event])
        self.assertIn(HEARD, str(self.speech()))
        self.assertNotIn("separate reminder", str(self.speech()))

    def test_more_than_one_window_of_post_question_speech_does_not_cancel_the_answer(self):
        self.open()
        self.speak()
        event = self.ask("Who just spoke about our work?")
        def later(*args, **kw):
            # 69 additional segments would otherwise evict both original lines.
            for i in range(3):
                self.p.now += 20
                lines = [dict(calls.line("New announcement %d." % k, 5000 + k*600), role="assistant")
                         for k in range(i*23, i*23 + 23)]
                self.assertEqual(seed_private(self.v.service,self.ticket,lines,now=self.p.now),len(lines))
            return mail.offer("I heard Cypress.")
        self.model.side_effect = later
        self.w.wake()
        self.assertEqual(self.w.c.requests("deliver")[-1]["recall"], [event])
        self.assertIn(HEARD, str(self.speech()))
        self.assertNotIn("New announcement", str(self.speech()))

    def test_a_second_signed_person_has_no_access_to_the_active_call(self):
        self.open()
        self.speak()
        page = self.p.agent.history("Cypress", transport=self.p.exchange)["studio"]
        self.assertNotIn("speech", page)
        self.assertNotIn(HEARD, str(page))
        own = self.v.f.a.history("Cypress", transport=self.p.exchange)["studio"]
        self.assertIn(HEARD, str(own["speech"]))
