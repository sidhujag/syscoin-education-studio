"""Current typed voice/Meet handoff and actor-local private memory."""
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from studio import cloud_voice as voice
from tests import test_agent_memory_mail as mail, test_independent_voice as calls
from tests import test_independent_voice_mail as room
from tests.test_agent_mail_context import decision
from tests.native_work_fixture import actual_functions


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

    def ask(self, question=ASK):
        return self.v.dm(question) if self.meeting else self.w.ask(question)

    def recalls(self, event):
        return [packet["recall"] for packet in self.w.c.requests("poll")
                if packet.get("event") == event and "recall" in packet]

    def speech(self):
        cards = self.w.packet()["your_memory"]["reminders"]
        return [line for card in cards if card["kind"] == "speech" for line in card["sources"]]

    def test_meet_without_private_sources_still_receives_the_reply(self):
        self.open(True)
        event = self.ask()
        self.v.pump()
        self.v.reply("Both were addressed.")
        self.v.pump()
        self.assertEqual(len(self.v.frames), 2)
        self.assertNotIn(HEARD, str(self.v.frames))
        self.assertEqual(self.recalls(event), [[event],[event]])

    def test_explicit_current_visit_quote_does_not_admit_older_dm(self):
        self.teach()
        self.open(True)
        text="The current visit quoted source is the violet ticket."
        quoted=self.v.dm(text)
        self.v.pump()
        self.v.reply("Noted.")
        later=self.v.dm("Unrelated later visit message.")
        self.v.pump()
        self.v.reply("Noted.")
        self.v.dm("What did I say in this call?",reply_to=quoted)
        self.v.pump()
        self.v.reply("Please clarify.")
        memory=self.w.packet()["your_memory"]
        rows=memory.get("recent_dialogue",[])
        self.assertNotIn("your_previous_replies",memory)
        self.assertEqual([r["speaker"] for r in rows],["owner","you","owner","you"])
        self.assertEqual([r["text"] for r in rows],[text,"Noted.","Unrelated later visit message.","Noted."])
        self.assertEqual([r["id"] for r in rows if r.get("quoted")],[quoted])
        self.assertEqual(rows[2]["id"],later)
        self.assertNotIn(self.original,[r["id"] for r in rows])
        # The worker still knows its lesson. No earlier DM or private lesson
        # becomes a quote, a related reminder or a message in this visit.
        lesson, = [r for r in memory["recent_observations"] if LESSON in r["text"]]
        self.assertEqual((lesson["source"],lesson["audience"],lesson["tentative"]),
                         ("reflection","agent_private",True))
        self.assertNotIn(LESSON,str((rows,memory["reminders"],self.v.frames)))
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
        self.v.f.a.memory(enabled=False)
        event = self.ask()
        self.model.return_value = decision("answer", "What part?")
        self.w.wake()
        self.assertNotIn("your_memory", self.w.packet())
        self.assertEqual(self.recalls(event), [])

    def test_hangup_during_an_owner_answer_preserves_the_finalized_evidence(self):
        self.teach()
        self.open()
        event=self.ask("What about the compiler?")
        def answer(*args,**kwargs):
            voice.end(self.v.service, self.ticket)
            return mail.offer("I can explain.")
        self.model.side_effect = answer
        self.w.wake()
        self.assertIn(LESSON, str(self.w.packet()))
        self.assertEqual(self.w.c.requests("deliver")[-1]["recall"][0],event)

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
            self.assertIsNone(kwargs["schema"])
            self.assertIn("reply_card",actual_functions(kwargs))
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

    def test_group_after_private_call_can_use_local_mind_without_live_owner_recall(self):
        from tests.received_speech_fixture import received,SPEECH
        self.teach()
        self.open()
        source=received(self.w.c.actor)
        self.v.f.group_question()
        self.model.return_value=decision("answer","Group only.")
        self.w.wake()
        self.assertIn("your_memory",str(self.model.call_args))
        self.assertNotIn(SPEECH,str(self.w.c.requests("deliver")))
        self.assertNotIn(self.w.secret,str(self.w.c.requests("deliver")))
        self.assertTrue(self.w.c.actor.open_observations([source])["items"])

    def test_a_second_signed_person_has_no_access_to_the_active_call(self):
        from tests.received_speech_fixture import received,SPEECH
        self.open()
        source=received(self.w.c.actor)
        page=self.p.agent.history("private speech",transport=self.p.exchange)["studio"]
        self.assertNotIn("speech",page)
        self.assertNotIn(SPEECH,str(page))
        self.assertIn(SPEECH,str(self.w.c.actor.open_observations([source])))
