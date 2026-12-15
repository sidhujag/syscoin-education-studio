"""One supervised Meet connection, real turn ledger, no live voice or connector."""
from dataclasses import replace
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_meet_console as console, org_meet_memory, org_runtime, org_store
from tests import test_org_runtime as scripted


INVITE = "Aster, bring Keiko and the marketing lead into this call."
GUESTS = {"engineering-tools": "Keiko Tann", "marketing": "Romi Tejada"}


class MeetGuests(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()  # Disposable SQLite, blocks the network, subprocesses and real models.
        self.f.request.side_effect = self.provider
        self.clock = lambda: self.f.now
        self.before = self.during = None
        self.output, self.lines = [], []
        self.connect()

    def connect(self, **options):
        ctl = self.f.swarm.meet = console.Controller(self.f.swarm,clock=self.clock)
        epoch, enabled = self.f.one("SELECT epoch,enabled FROM org_control")
        grant = console.Permission(epoch,bool(enabled),self.f.now+300,"abc-defg-hij",True,
                                   org_meet_memory.Snapshot(()),allow_guests=True,follow_discussion=True)
        grant = replace(grant,**options)
        self.session = ctl.active = console.Session(ctl,grant)
        self.session.progress("joined")
        self.room = meet.Conversation(self.f.path,epoch,grant.until,"Private briefing",clock=self.clock,
                                      approved=self.session,rehearsal=not enabled,
                                      follow_discussion=grant.follow_discussion)
        self.rows = []

    def provider(self,name,model,context,schema,instructions,**kw):
        self.assertEqual(name,"standup_conversation")
        if self.before:
            self.before()
        kw["before_send"]()
        self.f.sent.append(context)
        if self.during:
            self.during()
        result = {"action":"answer","line":context["profile"].get("name","Aster")+" here."}
        if "takeaway" in schema["properties"]:
            result["takeaway"] = ""
        return result, scripted.USAGE

    def add(self, words, *, via="caption"):
        self.f.now += 3
        self.rows.append({"timestamp_ms":(self.f.now-1)*1000, "duration_ms":0, "via":via,
                          "speaker_name":"Colleague", "speaker_uuid":"synthetic",
                          "transcription":{"transcript":words}})

    def say(self, words, *, via="caption", render=None):
        self.add(words,via=via)
        self.room.consider(lambda:self.rows,render or self.render,self.output.append,finalized=True)

    def render(self,speech):
        self.lines.append(speech)
        return b"mp3"

    def test_guest_uses_own_voice_and_turn_without_earlier_or_private_context(self):
        self.connect(use_memory=True,allow_search=True)
        self.session.bodies = ("Only Aster knows the private notes.",)
        self.add("The earlier answer was red.")
        self.say(INVITE)
        self.assertEqual(self.session.meet_guests,GUESTS)
        self.assertIn("Keiko Tann",self.lines[0])
        self.assertIn("Romi Tejada",self.lines[0])
        self.assertIn("connection",self.lines[0])
        self.assertEqual(self.f.usage()["calls"],0)
        self.add("The shared answer is green.")
        with patch.object(org_meet_memory,"recollect",side_effect=AssertionError("No private recall")), \
                patch("studio.org_public.answer",side_effect=AssertionError("No lookup")):
            self.say("Keiko, what is the answer?")
            self.say("Marketing lead, how should we share it?",via="chat")
        self.assertEqual(len(self.output),3)
        with patch.object(meet.org_voice,"speak",return_value=b"wav") as speak, \
                patch.object(meet.subprocess,"run",return_value=Mock(stdout=b"mp3")):
            for (actor,name),speech,context in zip(GUESTS.items(),self.lines[1:],self.f.sent,strict=True):
                self.assertEqual(context["profile"]["name"],name)
                self.assertIn("green",str(context))
                for forbidden in ("red.","Private briefing","standup_notes","private notes","studio_context"):
                    self.assertNotIn(forbidden,str(context))
                self.assertEqual(speech.member_id,actor)
                self.assertEqual(meet.audio(speech,"offline"),b"mp3")
                speak.assert_called_with(actor,name+" here.",meet=True,language="en-US")
        self.assertEqual([tuple(r) for r in self.f.rows(
            "SELECT member_id,charged,status,input_tokens,output_tokens FROM org_turns ORDER BY id")],
            [(actor,1,"completed",*scripted.USAGE) for actor in GUESTS])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_questions"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_huddle_messages"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_notes"))

    def test_stopped_foreground_and_public_followup(self):
        self.f.stop()
        self.connect(follow_discussion=False)
        self.say(INVITE)
        self.say("Keiko Tann, your view?")
        self.say("Aster, who else is here?")
        self.assertEqual(self.f.sent[0]["profile"]["name"],"Keiko Tann")
        self.assertEqual(self.f.sent[1]["guest_speakers"],list(GUESTS.values()))
        self.assertEqual(self.f.sent[1]["previous_speaker"],"Keiko Tann")
        self.assertFalse(self.f.one("SELECT enabled FROM org_control")[0])
        self.assertEqual(self.f.usage()["calls"],2)

    def test_no_widening_from_ambient_names_or_unknown_guests(self):
        self.connect(follow_discussion=False)
        self.say("Bring Keiko into this call.")
        self.say("Keiko, are you ready?")
        self.assertFalse(self.output)
        self.say("Aster, bring Keiko and Unknown Person into this call.")
        self.assertIn("full name",self.lines[-1])
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(self.f.request.called)
        self.connect(allow_guests=False)
        self.say(INVITE)
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(any("name" in c["profile"] for c in self.f.sent))

    def test_admission_waits_for_unchanged_caption_and_delivery(self):
        def correct(speech):
            self.rows[-1]["transcription"]["transcript"] = "Aster, skip this."
            return b"mp3"
        self.say(INVITE,render=correct)
        self.assertFalse(self.output)
        self.assertFalse(self.session.meet_guests)
        self.say(INVITE)
        self.assertEqual(self.session.meet_guests,GUESTS)
        self.connect()
        self.assertFalse(self.session.meet_guests)

    def test_question_mark_withdraws_invite_even_when_revision_key_matches(self):
        def revise(speech):
            self.rows[-1]["transcription"]["transcript"] = "Aster, invite Keiko?"
            return b"mp3"
        for follow in (True, False):
            with self.subTest(follow=follow):
                self.connect(follow_discussion=follow)
                self.say("Aster, invite Keiko.",render=revise)
                self.assertFalse(self.session.meet_guests)
                self.assertFalse(self.output)
        self.assertFalse(self.f.sent)

    def test_recheck_guest_resolution_after_render(self):
        def hire(speech):
            with org_store.database(self.f.path,write=True) as db:
                org_store.hire(db,self.f.now,org_store.member(db,"marketing"),"staff",
                               "Keiko West","Art specialist",owner=True)
            return b"mp3"
        self.say("Aster, invite Keiko.",render=hire)
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(self.output)
        self.assertFalse(self.f.sent)

    def test_guest_voice_busy_drops_only_that_line_without_another_charge(self):
        def busy(speech):
            raise meet.org_voice.VoiceUnavailable("Another voice is rendering.")
        self.say(INVITE)
        self.say("Keiko, what do you think?",render=busy)
        self.room.consider(lambda:self.rows,self.render,self.output.append)
        self.rows[-1]["transcription"]["transcript"] = "Keiko, what is your opinion?"
        self.room.consider(lambda:self.rows,self.render,self.output.append)
        self.say("Romi, can you describe it?")
        self.assertEqual(len(self.output),2)
        self.assertEqual(self.lines[-1].member_id,"marketing")
        self.assertEqual([tuple(r) for r in self.f.rows(
            "SELECT member_id,charged FROM org_turns ORDER BY id")],[(actor,1) for actor in GUESTS])

    def test_guest_called_aster_needs_full_name(self):
        with org_store.database(self.f.path,write=True) as db:
            actor = org_store.hire(db,self.f.now,org_store.member(db,"marketing"),"staff",
                                   "Aster West","Art specialist",owner=True)
        self.say("Aster, invite Aster West to this call.")
        self.say("Aster, can you hear me?")
        self.say("Aster, invite Romi to this call.")
        self.assertFalse(self.f.sent)
        self.assertIn("marketing",self.session.meet_guests)
        self.assertTrue(all(isinstance(line,str) for line in self.lines))
        self.say("Aster, what did we decide?")
        self.say("Aster West, what should we do?")
        self.assertEqual([r[0] for r in self.f.rows("SELECT member_id FROM org_turns ORDER BY id")],
                         ["coordinator",actor])

    def test_shared_chat_bot_self_and_nested_flags_cannot_invite_or_speak(self):
        def receive(words,tags):
            self.f.now += 3
            item = {"id":"new","to":"everyone","sender_name":"Colleague","sender_uuid":"synthetic",
                    "timestamp_ms":self.f.now*1000-500,"text":words,**tags}
            def read():
                return meet.discussion(lambda path: [item] if path.endswith("/chat_messages") else [],
                                       "/bot_fake",0,shared_chat=True)
            self.room.consider(read,self.render,self.output.append,finalized=True)
        markers = ({"sender_is_bot":True},{"sender_is_self":True},{"sender_name":"Aster"},
                   {"sender":{"is_bot":True}},{"participant":{"is_self":True}})
        for tags in markers:
            receive(INVITE,tags)
        self.assertFalse(self.session.meet_guests)
        receive(INVITE,{})
        self.assertEqual(self.session.meet_guests,GUESTS)
        for tags in markers:
            receive("Keiko, what do you think?",tags)
        self.assertFalse(self.f.sent)
        self.assertEqual(len(self.output),1)

    def test_final_name_in_split_invitation_is_not_a_speaker_request(self):
        self.say("Aster, invite Keiko.")
        self.add("Aster, invite Romi and")
        self.rows[-1]["duration_ms"] = 2400
        self.say("Keiko.")
        self.assertEqual(self.session.meet_guests,GUESTS)
        self.assertFalse(self.f.sent)
        self.assertEqual(len(self.output),2)

    def test_unpunctuated_thanks_to_aster_does_not_take_the_guests_turn(self):
        self.say("Aster, invite Keiko.")
        for thanks, question in (("Thanks Aster","Keiko, what do you think?"),
                                 ("Gracias Áster","Keiko, ¿qué opinas?")):
            with self.subTest(thanks=thanks):
                self.add(thanks)
                self.rows[-1]["duration_ms"] = 2400
                self.say(question)
                self.assertEqual(self.lines[-1].member_id,"engineering-tools")
        self.assertEqual([r[0] for r in self.f.rows("SELECT member_id FROM org_turns WHERE charged=1")],
                         ["engineering-tools","engineering-tools"])

    def test_cached_chat_during_outage_cannot_activate_guests(self):
        self.connect(follow_discussion=False)
        self.add(INVITE,via="chat")
        polls = iter([self.rows, meet._ChatUnavailable(), []])
        self.room.consider(lambda:next(polls),self.render,self.output.append)
        self.room.consider(lambda:next(polls),self.render,self.output.append)
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(self.output)
        self.assertFalse(self.f.sent)

    def test_shutdown_before_send_holds_charge_and_rehearsal_stays_scoped(self):
        self.f.stop()
        self.connect()
        self.say(INVITE)
        self.f.swarm.org_shutdown = Event()
        self.before = self.f.swarm.org_shutdown.set
        self.say("Keiko, any ideas?")
        self.assertEqual(self.f.usage()["calls"],0)
        self.assertEqual(len(self.output),1)
        self.assertFalse(self.f.sent)
        with org_store.database(self.f.path,write=True) as db:
            key,*_ = org_runtime._reserve(db,org_store.settings(db),"engineering-tools",self.f.now)
            db.execute("UPDATE org_turns SET result=? WHERE id=?",(org_runtime.MEET_REHEARSAL,key))
            with self.assertRaises(org_runtime.Interrupted):
                org_runtime._live(db,key,self.f.now,"preparing",rehearsal=True)

    def test_stop_in_flight_charges_only_what_was_sent(self):
        self.say(INVITE)
        self.during = self.f.stop
        self.say("Romi, what should we share?")
        self.assertEqual(len(self.output),1)
        self.assertEqual(tuple(self.f.one(
            "SELECT member_id,charged,status,input_tokens,output_tokens FROM org_turns")),
            ("marketing",1,"interrupted",*scripted.USAGE))

    def test_guest_cancelled_during_voice_render_is_silent(self):
        self.say(INVITE)
        def revoke(speech):
            self.session.meet_guests.clear()
            return b"mp3"
        self.say("Keiko, what do you suggest?",render=revoke)
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertEqual(len(self.output),1)

    def test_retirement_and_replay_do_not_transfer_membership(self):
        self.say(INVITE)
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering-tools'",self.f.now)
        self.say("Keiko, are you there?")
        self.assertFalse(self.f.sent)
        self.say("Aster, who's available?")
        self.assertEqual(self.f.sent[-1]["guest_speakers"],["Romi Tejada"])

    def test_adjacent_name_and_question_share_one_turn(self):
        self.connect(follow_discussion=False)
        self.say(INVITE)
        self.say("Keiko is working with marketing.")
        self.assertFalse(self.f.sent)
        self.add("Keiko,")
        self.rows[-1]["duration_ms"] = 2500
        self.say("what do you think?")
        self.assertEqual(self.f.sent[-1]["profile"]["name"],"Keiko Tann")
        self.assertEqual(self.f.sent[-1]["request_parts"],2)

    def test_one_participant_two_speakers_one_leave(self):
        paths = []
        steps = iter((INVITE,"Keiko, your thoughts?","Romi, how about you?","Aster, leave the call."))

        def api(path,body=None):
            paths.append(path)
            if path == "":
                self.assertEqual(body["bot_name"],meet.NAME)
                return {"id":"bot_fake"}
            if path == "/bot_fake":
                return {"state":"joined_not_recording"}
            if path == "/bot_fake/transcript":
                return self.rows
            if path == "/bot_fake/output_audio":
                self.assertEqual(body["type"],"audio/mp3")
            else:
                self.assertEqual(path,"/bot_fake/leave")
            return {}

        with patch.object(meet.org_voice,"keep_meet_warm"),self.assertRaises(org_runtime.Interrupted):
            meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=lambda _:self.add(next(steps)))
        self.assertEqual(paths.count(""),1)
        self.assertEqual(paths.count("/bot_fake/output_audio"),4)
        self.assertEqual(paths.count("/bot_fake/leave"),1)
        self.assertEqual([s.member_id for s in self.lines[2:]],list(GUESTS))
        self.assertFalse(self.session.meet_guests)
        self.assertEqual(self.f.usage()["calls"],2)

    def test_allowance_busy_slot_and_leave(self):
        self.f.update("UPDATE org_control SET budget=1")
        self.say(INVITE)
        with org_store.database(self.f.path,write=True) as db:
            key,*_ = org_runtime._reserve(db,org_store.settings(db),"marketing",self.f.now,
                                          slot=org_runtime.WORKER_SLOTS[0])
        self.say("Romi, your view?")
        self.assertFalse(self.f.sent)
        self.f.update("UPDATE org_turns SET status='completed' WHERE id=?",key)
        self.room.consider(lambda:self.rows,self.render,self.output.append)
        self.say("Keiko, any other ideas?")
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertEqual(len(self.output),2)
        with self.assertRaises(org_runtime.Interrupted):
            self.say("Aster, leave the call.")
