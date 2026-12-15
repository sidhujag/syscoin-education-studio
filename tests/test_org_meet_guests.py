"""Supervised Meet participants, real turn ledger, no live voice or connector."""
import base64
from dataclasses import replace
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_meet_console as console, org_meet_memory, org_runtime, org_store
from studio.org_meet_party import Party
from tests import test_org_runtime as scripted


INVITE = "Aster, bring Keiko and the marketing lead into this call."
GUESTS = {"engineering-tools": "Keiko Tann", "marketing": "Romi Tejada"}


class AdmittedParty:
    """Immediate host approval for conversation tests. Integration tests use Party."""
    def __init__(self, clock, output):
        self.clock, self.audio = clock, output
        self.seats, self.discarded, self.speakers = {}, set(), []

    def invite(self, seats):
        for seat in seats:
            self.seats.setdefault(seat.actor,seat._replace(since=int(self.clock()*1000)))

    def poll(self):
        return {actor:s for actor,s in self.seats.items() if actor not in self.discarded}

    def status(self):
        return [dict(id=actor,name=seat.name,state="ended" if actor in self.discarded else "joined")
                for actor,seat in self.seats.items()]

    def output(self, actor, body, *, permitted):
        if actor not in self.poll() or not permitted(self.seats[actor]):
            return False
        self.speakers.append(actor)
        self.audio.append(body)
        return True

    def discard(self, actor):
        self.discarded.add(actor)

    def close(self):
        self.discarded.update(self.seats)


class Participants:
    """Give each participant a separate route. Only the primary reads the transcript."""
    routes = {meet.NAME:"/bot_aster", "Keiko Tann":"/bot_keiko", "Romi Tejada":"/bot_romi"}

    def __init__(self, rows):
        self.rows = rows
        self.states = {route:"joined_not_recording" for route in self.routes.values()}
        self.calls = []

    def __call__(self, path, body=None, *, timeout=None):
        self.calls.append((path,body))
        if not path:
            return {"id":self.routes[body["bot_name"]][1:],"deduplication_key":body["deduplication_key"]}
        if path in self.states:
            return {"id":path[1:],"state":self.states[path]}
        if path == "/bot_aster/transcript":
            return self.rows
        if path.endswith(("/output_audio","/leave")):
            return {}
        raise AssertionError(path)

    def audio(self):
        return [(path,body["type"],base64.b64decode(body["data"],validate=True))
                for path,body in self.calls if path.endswith("/output_audio")]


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
        self.room.party = AdmittedParty(self.clock,self.output)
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
        self.assertIn("to join",self.lines[0])
        self.assertIn("host approval",self.lines[0])
        self.assertEqual(self.f.usage()["calls"],0)
        self.add("The shared answer is green.")
        with patch.object(org_meet_memory,"recollect",side_effect=AssertionError("No private recall")), \
                patch("studio.org_public.answer",side_effect=AssertionError("No lookup")):
            self.say("Keiko, what is the answer?")
            self.say("Marketing lead, how should we share it?",via="chat")
        self.assertEqual(len(self.output),3)
        self.assertEqual(self.room.party.speakers,list(GUESTS))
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

    def test_guest_captions_are_attributed_history_only_since_admission(self):
        from tests.test_org_meet_roster import Roster, event, page
        self.add("Our earlier choice was violet.")
        self.rows[-1].update(speaker_name=meet.NAME, speaker_uuid="aster-device")
        self.say(INVITE)
        self.room.roster = Roster(Mock(return_value=page(
            event(1, "keiko-device", "Keiko Tann"), event(2, "romi-device", "Romi Tejada")
        )), "/bot_demo", self.clock)
        self.add("I suggest blue.")
        self.rows[-1].update(speaker_name=meet.NAME, speaker_uuid="aster-device")
        self.say("Keiko, which test?")
        self.add("Verify the colors on a small screen.")
        self.rows[-1].update(speaker_name="Keiko Tann (Guest)", speaker_uuid="keiko-device",
                             speaker_is_bot=True)
        self.room.consider(lambda:self.rows, self.render, self.output.append)
        self.assertEqual(self.f.usage()["calls"], 1)
        self.add("I suggest green.")
        self.rows[-1].update(speaker_name="Keiko Tann", speaker_uuid="human-device")
        self.say("Romi, what did Keiko recommend for testing?")
        self.say("Aster, what did Keiko recommend in this call?")
        keiko, romi, aster = self.f.sent
        self.assertNotIn("violet", str((keiko,romi)))
        self.assertIn("violet", str(aster["discussion"]))
        for context in (romi, aster):
            labels = {line["text"]:line["speaker"] for line in context["discussion"]}
            self.assertEqual(labels["I suggest blue."], "Aster")
            self.assertEqual(labels["Verify the colors on a small screen."], "Studio guest: Keiko Tann")
            self.assertTrue(labels["I suggest green."].startswith("participant"))
            self.assertNotIn("-device", str(context))
        self.assertEqual(aster["previous_speaker"], "Romi Tejada")
        self.assertEqual(self.f.usage()["calls"], 3)

    def test_only_studio_captions_cannot_request_exit_or_reactivate_an_old_question(self):
        self.say(INVITE)
        self.room.roster = Mock()
        self.room.roster.poll.return_value = 1
        self.room.roster.is_studio.side_effect = lambda row: row.get("speaker_uuid") == "guest-device"
        self.add("Aster, are you ready?")
        self.f.now += 25
        self.add("Aster, please leave the call.")
        self.rows[-1].update(speaker_name="Unconfirmed name", speaker_uuid="guest-device")
        self.add("Aster, what about the orchard?")
        self.rows[-1].update(speaker_is_bot=True)
        self.room.consider(lambda:self.rows, self.render, self.output.append)
        self.assertFalse(self.f.sent)
        self.assertEqual(len(self.output), 1)
        self.say("Aster, what did we discuss?")
        context, = self.f.sent
        self.assertIn("Studio guest", str(context))
        self.assertNotIn("Unconfirmed name", str(context))
        self.assertNotIn("orchard", str(context))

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
        self.assertFalse(self.room.party.status())
        self.say(INVITE)
        self.assertEqual(self.session.meet_guests,GUESTS)
        self.connect()
        self.assertFalse(self.session.meet_guests)

    def test_unavailable_guest_connections_do_not_create_local_speakers(self):
        self.room.party = None
        self.say(INVITE)
        self.assertIn("unavailable",self.lines[-1])
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(self.f.request.called)

    def test_withdrawal_during_confirmation_creates_no_participants(self):
        api = self.connect_party()
        self.add(INVITE)

        def cancel(body):
            self.output.append(body)
            self.session.cancel.set()

        self.room.consider(lambda:self.rows,self.render,cancel,finalized=True)
        self.assertEqual(len(self.output),1)
        self.assertFalse(api.calls)
        self.assertFalse(self.session.meet_guests)
        self.assertFalse(self.f.request.called)

    def test_question_mark_withdraws_invite_even_when_revision_key_matches(self):
        def revise(speech):
            self.rows[-1]["transcription"]["transcript"] = "Aster, invite Keiko?"
            return b"mp3"
        for follow in (True, False):
            with self.subTest(follow=follow):
                self.connect(follow_discussion=follow)
                self.say("Aster, invite Keiko.",render=revise)
                self.assertFalse(self.session.meet_guests)
                self.assertFalse(self.room.party.status())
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
        self.assertFalse(self.room.party.status())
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
        self.room.consider(lambda:self.rows,self.render,self.output.append,finalized=True)
        self.assertEqual(self.room.party.discarded,{"engineering-tools"})
        self.assertEqual(self.session.meet_guests,{"marketing":"Romi Tejada"})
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

    def test_three_participants_separate_outputs_and_one_leave_each(self):
        self.room.party = None  # attend must create and own the real guest workers.
        api = Participants(self.rows)
        api.states["/bot_romi"] = "waiting_room"

        def render(speech):
            self.lines.append(speech)
            return getattr(speech,"member_id","coordinator").encode()

        def turns():
            yield INVITE
            self.assertIsInstance(self.room.party,Party)
            self.assertEqual(self.session.meet_guests,{"engineering-tools":"Keiko Tann"})
            self.assertEqual({p["id"]:p["state"] for p in self.session.participants},
                             {"engineering-tools":"joined","marketing":"waiting"})
            self.assertFalse(self.f.sent)
            # Romi's admission will be observed in the next poll, after this exchange.
            self.add("The first marker is ginkgo.")
            api.states["/bot_romi"] = "joined_not_recording"
            yield "Keiko, your thoughts?"
            self.assertEqual(self.session.meet_guests,GUESTS)
            self.assertEqual({p["id"]:p["state"] for p in self.session.participants},
                             {actor:"joined" for actor in GUESTS})
            yield "Romi, how about you?"
            yield "Aster, leave the call."

        steps = turns()
        with patch.object(meet.org_voice,"keep_meet_warm"),self.assertRaises(org_runtime.Interrupted):
            meet.attend(self.room,api,"abc-defg-hij",render,sleep=lambda _:self.add(next(steps)))
        creates = [body for path,body in api.calls if not path]
        self.assertCountEqual([b["bot_name"] for b in creates],api.routes)
        self.assertEqual(len({b["deduplication_key"] for b in creates}),3)
        self.assertEqual({b["meeting_url"] for b in creates},{"https://meet.google.com/abc-defg-hij"})
        self.assertEqual({path for path,_ in api.calls if path.endswith("/transcript")},{"/bot_aster/transcript"})
        self.assertEqual(api.audio(),[
            ("/bot_aster/output_audio","audio/mp3",b"coordinator"),
            ("/bot_aster/output_audio","audio/mp3",b"coordinator"),
            ("/bot_keiko/output_audio","audio/mp3",b"engineering-tools"),
            ("/bot_romi/output_audio","audio/mp3",b"marketing")])
        self.assertCountEqual([path for path,_ in api.calls if path.endswith("/leave")],
                              [path+"/leave" for path in api.routes.values()])
        self.assertEqual([s.member_id for s in self.lines[2:]],list(GUESTS))
        keiko, romi = self.f.sent
        self.assertIn("ginkgo",str(keiko))
        self.assertNotIn("ginkgo",str(romi))
        self.assertFalse(self.session.meet_guests)
        self.assertEqual({p["id"]:p["state"] for p in self.session.participants},
                         {actor:"ended" for actor in GUESTS})
        self.assertFalse(self.session.leave_failed)
        self.assertEqual(self.f.usage()["calls"],2)

    def connect_party(self):
        api = Participants(self.rows)
        party = Party(api,self.session.grant.code,self.session,self.room.end,self.clock)
        self.session.party = self.room.party = party
        self.addCleanup(party.close)
        return api

    def _withdraw_at_handoff(self, withdraw):
        api = self.connect_party()
        self.say("Aster, invite Keiko.")
        rendered = Event()
        def render(line):
            rendered.set()
            return self.render(line)
        def observer(path, body=None, **kw):
            data = api(path, body, **kw)
            if path == "/bot_keiko" and rendered.is_set():
                rendered.clear()
                withdraw()
            return data
        self.room.party.api = observer
        self.say("Keiko, which check would you use?",render=render)
        self.assertFalse(rendered.is_set())
        self.assertFalse(api.audio())
        self.assertEqual(self.session.last_outcome["outcome"],"guest_unavailable")
        self.assertEqual(self.f.usage()["calls"],1)

    def test_stop_while_confirming_guest_before_audio(self):
        self._withdraw_at_handoff(self.f.stop)

    def test_retirement_while_confirming_guest_before_audio(self):
        self._withdraw_at_handoff(lambda:self.f.update(
            "UPDATE org_members SET active=0,retired_at=? WHERE id='engineering-tools'",self.f.now))

    def test_question_while_waiting_does_not_go_to_aster_or_replay_after_admission(self):
        api = self.connect_party()
        api.states["/bot_romi"] = "waiting_room"
        self.say("Aster, invite Romi to this call.")
        self.assertFalse(self.session.meet_guests)
        self.say("Romi, what would you do with the mauve version?")
        self.assertFalse(self.f.sent)
        api.states["/bot_romi"] = "joined_not_recording"
        self.f.now += 1
        self.room.consider(lambda:self.rows,self.render,self.output.append,finalized=True)
        self.assertEqual(self.session.meet_guests,{"marketing":"Romi Tejada"})
        self.assertEqual(self.f.usage()["calls"],0)
        self.assertFalse(api.audio())
        self.say("Romi, which example should we use?")
        self.assertEqual(len(self.output),1)
        self.assertEqual(api.audio(),[("/bot_romi/output_audio","audio/mp3",b"mp3")])
        reply, = self.f.sent
        self.assertNotIn("mauve",str(reply))
        self.assertEqual(reply["profile"]["name"],"Romi Tejada")

    def test_admission_lost_during_render_never_uses_aster_or_another_guest(self):
        api = self.connect_party()
        self.say(INVITE)
        self.assertEqual(self.session.meet_guests,GUESTS)

        def lose_admission(speech):
            self.assertEqual(speech.member_id,"engineering-tools")
            api.states["/bot_keiko"] = "waiting_room"
            return b"private to Keiko"

        self.say("Keiko, your thoughts?",render=lose_admission)
        self.room.consider(lambda:self.rows,self.render,self.output.append,finalized=True)
        self.assertEqual(self.session.meet_guests,{"marketing":"Romi Tejada"})
        self.assertFalse(api.audio())
        self.assertEqual({p["id"]:p["state"] for p in self.session.participants},
                         {"engineering-tools":"ended","marketing":"joined"})
        self.assertEqual(len(self.output),1)  # Only Aster's invitation confirmation.
        self.assertEqual(self.f.usage()["calls"],1)
        api.states["/bot_keiko"] = "joined_not_recording"
        self.say("Romi, how about you?")
        self.assertEqual(self.session.meet_guests,{"marketing":"Romi Tejada"})
        self.assertEqual(api.audio(),[("/bot_romi/output_audio","audio/mp3",b"mp3")])
        self.assertEqual(len(self.output),1)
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
