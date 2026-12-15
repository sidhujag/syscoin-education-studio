"""End-to-end Aster recall with real Studio transactions and an offline scripted provider."""
from unittest import TestCase
from unittest.mock import Mock

from studio import org_meet, org_meet_console, org_meet_memory, org_store, org_knowledge
from tests import test_org_runtime as scripted, test_org_meet_history as history
from tests.test_org_meet_playback import fragment


class OneAster(TestCase):
    def setUp(self):
        f = self.f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.stop()
        def private(name, model, context, schema, instructions, *, before_send, **options):
            self.assertEqual(name, "organization_reply")
            before_send()
            f.sent.append(context)
            return f.answer, scripted.USAGE
        self.provider = f.request.side_effect = private
        self.sent = []
        self.audio = Mock()
        self.connect()

    def connect(self, code="abc-defg-hij", memory=True):
        f = self.f
        self.ctl = org_meet_console.Controller(f.swarm, clock=lambda: f.now)
        self.ctl._configured = Mock(return_value=True)
        f.swarm.meet = self.ctl
        with org_store.database(f.path) as db:
            epoch = org_store.settings(db)["epoch"]
        grant = org_meet_console.Permission(epoch, False, f.now+1800, code, True,
                     org_meet_memory.Snapshot(()), follow_discussion=True, use_memory=memory)
        self.ctl.active = session = org_meet_console.Session(self.ctl, grant)
        self.ctl._set("joined")
        self.pages = {"": {"results": []}}
        api = self.ctl._api = Mock(return_value=Mock(side_effect=self.pages.__getitem__))
        session.attach(api(), "/bot_today")
        self.room = org_meet.Conversation(f.path, epoch, f.now+1800, "", clock=lambda: f.now,
                                           approved=session, rehearsal=True, follow_discussion=True)
        self.rows = []

    def poll(self, words, *, takeaway="", line="", before=None, during=None):
        f = self.f
        f.now += 6
        self.rows.append(fragment(words, (f.now-3)*1000))
        def respond(name, model, context, schema, instructions, *, before_send, **options):
            if before:
                before()
            before_send()
            self.sent.append(context)
            if during:
                during()
            result = {"line":line, "action":"answer" if line else "listen"}
            if "takeaway" in schema["properties"]:
                result["takeaway"] = takeaway
            return result, scripted.USAGE
        f.request.side_effect = respond
        self.room.consider(lambda:self.rows, lambda line:b"voice", self.audio, finalized=True)

    def test_voice_fact_survives_restart_in_studio_and_another_meet_without_adapter_history(self):
        f = self.f
        fact = "The demo reference is 8652."
        self.poll("Remember this for the demo. The demo reference is 8652.", takeaway=fact)
        self.audio.assert_not_called()
        note = f.one("SELECT member_id,shared,body FROM org_notes WHERE source='Meet takeaway'")
        self.assertEqual(tuple(note), ("coordinator",0,fact))
        f.restart()
        self.connect("xyz-lmno-rst")
        f.request.side_effect = self.provider
        f.owner_action("ask", member_id="coordinator",body="What was the demo reference?")
        self.assertTrue(f.tick(after=8, answer="8652.",meet_action="none"))
        self.assertIn(fact, str(f.sent[-1]["memory"]))
        self.poll("Do you remember our demo reference?", line="8652.")
        self.assertIn(fact, str(self.sent[-1]["studio_context"]))
        self.audio.assert_called_once()
        self.assertFalse(f.rows("SELECT * FROM org_chat_log WHERE thread='dm:coordinator'"))
        self.assertEqual(f.usage()["calls"],3)

    def test_private_studio_and_live_spoken_correction_have_distinct_sources(self):
        f = self.f
        f.owner_action("ask", member_id="coordinator",body="Remember the demo number is 7814.")
        self.assertTrue(f.tick(after=5,answer="Okay.",meet_action="none"))
        self.poll("What is the demo number in Studio?",line="7814.")
        self.assertIn("7814", str(self.sent[-1]["studio_context"]))
        session = self.ctl.active
        live = history.bot("bot_today",f.now-100,key=session.session,state="joined_recording",
                           events=[history.event("joined_meeting",f.now-100)])
        self.pages[""]["results"] = [live]
        self.pages["/bot_today/transcript"] = [
            history.caption("The demo number is 6605.",f.now-20),
            history.caption("Correction. Use 4429 instead.",f.now-3)]
        f.request.side_effect = self.provider
        f.owner_action("ask",member_id="coordinator",body="Which demo number did I say on this call?")
        self.assertTrue(f.tick(after=5, answer="4429.",meet_action="none"))
        self.assertIn("4429", f.sent[-1]["private_recollection"][0]["text"])
        self.assertTrue(f.sent[-1]["voice_access"]["meet"]["follow_discussion"])

    def test_rejected_or_corrected_speech_never_creates_a_durable_note(self):
        for words, memory in (("The demo number is 6351.", "The demo number is 9921."),
                              ("My login code is 7812.", "My login code is 7812."),
                              ("The demo number is 1234.", "The confidential number is 1234.")):
            self.poll(words, takeaway=memory)
        def revise():
            self.rows[-1]["transcription"]["transcript"] = "The demo reference is cancelled."
        self.poll("The demo reference is 8399.", takeaway="The demo reference is 8399.", during=revise)
        self.assertFalse(self.f.rows("SELECT id FROM org_notes WHERE source='Meet takeaway'"))

    def test_withdrawal_before_send_suppresses_old_memory_and_cost(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            key = org_meet_memory.remember(db, f.now, "The demo number is 9588.")
        def withdraw():
            with org_store.database(f.path,write=True) as db:
                org_knowledge.withdraw(db,key,now=f.now)
        self.poll("What was the demo number?",line="9588.",before=withdraw)
        self.assertEqual(self.sent,[])
        self.assertEqual(f.usage()["calls"],0)
        self.audio.assert_not_called()

    def test_legacy_join_cannot_activate_cross_call_recall(self):
        self.connect(memory=False)
        self.f.ask("coordinator","Our demo number is 9843.")
        self.poll("What was our demo number?", takeaway="The demo number is 9843.")
        self.assertNotIn("studio_context", self.sent[-1])
        self.assertNotIn("earlier_calls", self.sent[-1])
        self.assertFalse(self.f.rows("SELECT id FROM org_notes WHERE source='Meet takeaway'"))

    def test_memory_does_not_require_following_everyone(self):
        self.room.follow_discussion = False
        self.poll("Aster, remember the demo reference is 7623.", takeaway="The demo reference is 7623.")
        self.assertTrue(self.f.rows("SELECT id FROM org_notes WHERE body='The demo reference is 7623.'"))

    def test_transient_memory_does_not_keep_a_lease_on_an_entire_meeting(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            key = org_meet_memory.remember(db, f.now, "The demo number is 9588.")
        self.poll("What was the demo number?",line="9588.")
        self.assertIn("9588",str(self.sent[-1]["studio_context"]))
        with org_store.database(f.path, write=True) as db:
            org_knowledge.withdraw(db, key, now=f.now)
        self.assertTrue(self.room.active())
        self.poll("What was the demo number?")
        self.assertNotIn("9588",str(self.sent[-1].get("studio_context",[])))

    def test_false_premise_cannot_become_a_personal_fact(self):
        for words in ("Was our number 5617?", "The number is not 5617.",
                      "Confidential. Our number is 5617."):
            self.poll(words,takeaway="Our number is 5617.")
        self.assertFalse(self.f.rows("SELECT id FROM org_notes WHERE source='Meet takeaway'"))

    def test_pointing_to_a_specific_conversation(self):
        self.f.ask("coordinator", "Remember the demo number is 6471.")
        self.rows.append(fragment("What was the demo number", (self.f.now+1)*1000,1500))
        self.poll("that I gave you in Studio?")
        self.assertIn("6471",str(self.sent[-1].get("studio_context")))
        self.poll("What was the number I gave you on this call?")
        self.assertNotIn("6471",str(self.sent[-1].get("studio_context")))
