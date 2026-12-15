"""Exercise the standup adapter with a disposable Studio, scripted captions and no network."""
from unittest import TestCase
from unittest.mock import Mock, patch
import io
import json

from studio import org_meet as meet, org_runtime, org_store
from studio.swarm import StepError
from tests import test_org_runtime as scripted


class Meeting(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.epoch = self.f.one("SELECT epoch FROM org_control")[0]
        self.room = meet.Conversation(self.f.path, self.epoch, self.f.now + 1800,
                                      "We have a test build.", clock=lambda: self.f.now)
        self.f.request.side_effect = self.model
        self.action, self.line = "ask", "Which result would change our release decision?"
        self.rows = []
        self.render = Mock(return_value=b"mp3")
        self.audio = []
        self.add("Aster, what do you need from us?")

    def add(self, text, age=4, speaker="Some Name"):
        self.rows.append(dict(timestamp_ms=(self.f.now - age - 1)*1000, duration_ms=1000,
                              speaker_name=speaker, speaker_uuid="private-id",
                              transcription={"transcript":text}))

    def model(self, name, model, context, spec, prompt, **options):
        options["before_send"]()
        return {"action":self.action, "line":self.line}, scripted.USAGE

    def tick(self):
        self.room.consider(lambda:list(self.rows), self.render, self.audio.append)

    def advance_poll(self, _):
        self.f.now += 2

    def test_spanish_dialect_switch_can_repeat_the_translation_without_replaying_a_turn(self):
        text = "Gracias por la explicación."
        self.line = {"text":text, "language":"es-419"}
        self.tick()
        self.assertIn("Default to Latin", self.f.request.call_args.args[4])
        self.assertEqual(self.room.previous, text)
        self.assertEqual(self.render.call_args.args[0], meet.org_voice.Spoken(text,"es-419"))
        self.tick()
        self.assertEqual(len(self.audio),1)
        self.f.now += 10
        self.add("Áster, repítelo con acento de España.")
        self.line = {"text":text, "language":"es-ES"}
        self.tick()
        self.assertEqual(self.render.call_args.args[0], meet.org_voice.Spoken(text,"es-ES"))
        self.assertEqual(self.f.request.call_args.args[2]["previous_response"],text)
        self.assertEqual(len(self.audio),2)
        self.f.now += 10
        self.add("Aster, gracias.")
        self.tick()
        self.assertEqual(len(self.audio),2)

    def test_spanish_mic_check_and_exit_are_local(self):
        self.rows.clear()
        self.add("Oye, Áster, ¿me escuchas?")
        self.tick()
        self.assertIn("subtítulos",self.render.call_args.args[0])
        self.f.now += 8
        self.add("Áster, sal de la reunión, por favor.")
        with self.assertRaises(org_runtime.Interrupted):
            self.tick()
        self.f.request.assert_not_called()
        self.assertEqual(len(self.audio),1)
        for request in ("Aster, deja de escuchar ahora.", "Sal de la reunión, Áster.",
                        "Por favor, Aster, sal de la llamada.", "Áster, ¿puedes salir de la reunión?",
                        "Aster, sal de la reunión, gracias."):
            self.assertTrue(meet._LEAVE.search(request),request)
        for other in ("Áster, sal de la página.", "Áster, no salgas de la reunión.",
                      "¿Sabes si Aster puede salir de la reunión?"):
            self.assertFalse(meet._LEAVE.search(other),other)

    def test_live_call_defers_background_only_until_heartbeat_expires(self):
        meet._report(self.f.path, self.epoch, "participant", "joined", self.f.now)
        with org_store.database(self.f.path, write=True) as db:
            self.assertIsNone(org_runtime._claim(db, None, self.f.now+29))
            self.assertIsNotNone(org_runtime._claim(db, None, self.f.now+30))

    def test_busy_slot_does_not_consume_fresh_question_or_wait_for_background_schedule(self):
        self.f.update("UPDATE org_control SET next_at=?", self.f.now+100)
        with org_store.database(self.f.path, write=True) as db:
            org_runtime._reserve(db, org_store.settings(db), "coordinator", self.f.now)
        self.tick()
        self.f.request.assert_not_called()
        self.f.update("UPDATE org_turns SET deadline=?", self.f.now)
        self.tick()
        self.tick()
        self.f.request.assert_called_once()
        self.assertEqual(self.f.request.call_args.kwargs["effort"], "low")
        self.assertEqual(self.f.one("SELECT effort FROM org_reasoning ORDER BY turn_id DESC LIMIT 1")[0], "low")
        self.assertEqual(len(self.audio), 1)

    def test_shared_chat_question_excludes_private_and_old_chat(self):
        t = self.f.now * 1000
        messages = [{"timestamp_ms":t-500, "text":"@Aster what is next?", "to":"everyone"},
                    {"timestamp_ms":t-400, "text":"Private", "to":"someone"},
                    {"timestamp_ms":t-400, "text":"https://example.org", "to":"everyone"},
                    {"timestamp_ms":t-5000, "text":"Old", "to":"everyone"}, None]
        def read():
            return meet.discussion(lambda path: {"results":messages} if path.endswith("chat_messages")
                                   else [], "/bot_test", t-1000)
        self.room.consider(read, self.render, self.audio.append)
        self.assertEqual(self.f.request.call_args.args[2]["discussion"], [
            {"speaker":"participant","via":"chat","text":"Aster what is next?"}])
        self.assertEqual(len(self.audio), 1)

    def test_corrected_caption_during_generation_uses_latest_text_once(self):
        def revise(line):
            self.rows[-1] = dict(self.rows[-1], transcription={"transcript":"Aster, what is next?"})
            return b"mp3"
        self.render.side_effect = revise
        self.tick()
        self.assertFalse(self.audio)
        self.tick()
        self.tick()
        self.assertEqual(self.f.request.call_count, 2)
        self.assertEqual(len(self.audio), 1)

    def test_provider_preflight_waits_for_check_only(self):
        with patch.object(meet.codex_runner, "available", return_value=False) as available, \
             patch.object(meet.codex_runner, "status", side_effect=[
                 {"auth":"checking"}, {"auth":"chatgpt","available":True},
                 {"auth":"unavailable","available":False}]) as status, patch.object(meet.time, "sleep") as sleep:
            self.assertTrue(meet.provider_ready())
            self.assertFalse(meet.provider_ready())
            available.assert_called_with(voice=True)
            status.assert_called_with(voice=True)
            sleep.assert_called_once()

    def test_literal_connection_checks_use_actual_input_and_no_model_or_charge(self):
        self.rehearsal()
        self.add("Aster, can you hear me?", age=1)
        self.rows[-1]["via"] = "chat"
        self.tick()
        self.assertIn("message", self.render.call_args.args[0])
        self.f.now += 3
        self.add("Can you hear me now, Aster?", age=1)
        self.tick()
        self.assertIn("captions", self.render.call_args.args[0])
        self.assertEqual(len(self.audio), 2)
        self.f.request.assert_not_called()
        self.assertEqual(self.f.usage()["calls"],0)
        self.f.now += 3
        self.add("Aster, can you hear me and explain the last result?", age=1)
        self.tick()
        self.f.request.assert_called_once()

    def test_connection_check_cannot_talk_after_stop_or_claim_voice_from_chat(self):
        self.add("Aster, is my mic working?", age=1)
        self.render.side_effect = lambda _: self.f.update("UPDATE org_control SET epoch=epoch+1") or b"mp3"
        self.tick()
        self.assertFalse(self.audio)
        self.f.request.assert_not_called()

    def rehearsal(self):
        self.f.update("UPDATE org_control SET enabled=0")
        self.room = meet.Conversation(self.f.path, self.epoch, self.f.now+1800, "",
                                      clock=lambda: self.f.now, rehearsal=True)

    def test_rehearsal_is_a_separate_explicit_stopped_only_mode(self):
        argv = ["standup", "--database", str(self.f.path)]
        with patch.object(meet, "attend") as attend, patch.object(meet.getpass, "getpass") as prompt, \
             patch("sys.stderr", io.StringIO()):
            for args in (["--rehearse"], ["--rehearse", "--join", "--consent"], ["--rehearse", "--consent"]):
                with self.subTest(args=args), patch("sys.argv", argv+args), self.assertRaises(SystemExit):
                    meet.main()
            prompt.assert_not_called()
            attend.assert_not_called()
            self.rehearsal()
            prompt.return_value = "abc-defg-hij"
            with patch("sys.argv", argv+["--rehearse", "--consent"]), \
                 patch.object(meet.Path, "is_file", return_value=True), \
                 patch.object(meet.org_room, "next_meeting", side_effect=AssertionError()), \
                 patch.dict("os.environ", {"STUDIO_ATTENDEE_KEY": "local-test"}), \
                 patch.object(meet.codex_runner, "available", return_value=True), \
                 patch.object(meet, "audio", return_value=b"mp3"):
                meet.main()
            self.assertTrue(attend.call_args.args[0].rehearsal)
            self.assertEqual(attend.call_args.args[2], "abc-defg-hij")
            self.assertEqual(self.f.one("SELECT enabled FROM org_control")[0], 0)

    def test_rehearsal_greets_once_then_counts_only_one_real_response(self):
        self.rehearsal()
        self.rows[-1]["timestamp_ms"] = (self.f.now + 2) * 1000
        api = Mock(side_effect=[{"id": "bot_test"}, {"state": "waiting_room"},
                               {"state": "joined_not_recording"}, [], {},
                               {"state": "joined_recording"}, self.rows, self.rows, {},
                               {"state": "joined_recording"}, self.rows, {"state": "ended"}])
        with patch("sys.stdout", io.StringIO()) as log:
            meet.attend(self.room, api, "abc-defg-hij", self.render, sleep=self.advance_poll)
        calls = [c.args for c in api.call_args_list]
        config = calls[0][1]
        self.assertEqual(config["deduplication_key"], "studio-aster-rehearsal")
        self.assertEqual(config["bot_name"], "Aster Venn")
        self.assertIn("AI coordinator", self.render.call_args_list[0].args[0])
        self.assertEqual(config["recording_settings"], {"format":"none"})
        self.assertEqual(config["automatic_leave_settings"]["max_uptime_seconds"], 600)
        self.assertEqual(config["automatic_leave_settings"]["waiting_room_timeout_seconds"], 120)
        self.assertEqual([c.args[0] for c in self.render.call_args_list], [meet.GREETING + " Can you hear me?", self.line])
        self.assertEqual([c[0] for c in calls].count("/bot_test/output_audio"), 2)
        self.f.request.assert_called_once()
        self.assertEqual(tuple(self.f.one("SELECT enabled,epoch FROM org_control")), (0, self.epoch))
        self.assertFalse(self.f.rows("SELECT * FROM org_questions"))
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens,status,result FROM org_turns")),
                         (1, *scripted.USAGE, "completed", org_runtime.MEET_REHEARSAL))
        self.assertIn("Waiting for admission", log.getvalue())
        for private in ("abc-defg-hij", "Some Name", "what do you need", self.line):
            self.assertNotIn(private, log.getvalue())

    def test_rehearsal_uses_saved_style_without_private_context(self):
        self.rehearsal()
        self.f.update("""UPDATE org_members SET personality='Practical and kind.',
                         interests='Architecture and tennis.' WHERE id='coordinator'""")
        self.f.update("UPDATE org_minds SET outlook='Confidential change of view.' WHERE id='coordinator'")
        self.f.ask("coordinator", "Private owner message")
        self.tick()
        context, _, prompt = self.f.request.call_args.args[2:5]
        self.assertEqual(context["profile"], {"personality": "Practical and kind.",
                                              "interests": "Architecture and tennis."})
        self.assertIn("saved personality", prompt)
        self.assertNotIn("Private owner message", json.dumps(context))
        self.assertNotIn("Confidential change of view", json.dumps(context))
        self.f.now += 8
        self.add("Aster, what interests you?")
        self.f.update("UPDATE org_members SET interests='https://example.org/' WHERE id='coordinator'")
        self.tick()
        self.assertEqual(self.f.request.call_args.args[2]["profile"]["interests"], "")

    def test_rehearsal_stops_on_timeout_or_state_change_before_greeting(self):
        for change in ("timeout", "epoch", "start"):
            with self.subTest(change=change), patch("sys.stdout", io.StringIO()):
                self.rehearsal()
                self.f.update("UPDATE org_control SET epoch=?", self.epoch)
                def race(line):
                    if change == "timeout":
                        self.f.now += 600
                    elif change == "epoch":
                        self.f.update("UPDATE org_control SET epoch=epoch+1")
                    else:
                        self.f.update("UPDATE org_control SET enabled=1")
                    return b"mp3"
                api = Mock(side_effect=[{"id":"bot_test"},{"state":"joined_recording"},{}])
                meet.attend(self.room, api, "abc-defg-hij", race, sleep=lambda _: None)
                api.assert_called_with("/bot_test/leave", {})
                self.assertEqual(api.call_count, 3)
                self.f.request.assert_not_called()

    def test_rehearsal_does_not_displace_questions_or_exceed_budget(self):
        self.rehearsal()
        with org_store.database(self.f.path, write=True) as db:
            meet.org_room.ask(db, org_store.member(db, "coordinator"), "My private question", "codex", self.f.now)
        self.tick()
        self.f.request.assert_not_called()
        with org_store.database(self.f.path, write=True) as db:
            self.assertEqual(meet.org_room.pending(db)["question"], "My private question")
            meet.org_room.cancel(db, self.f.now)
        self.f.update("UPDATE org_control SET budget=1")
        for index in range(2):
            self.f.now += 8
            self.add(f"Aster, what about item {index}?")
            self.tick()
        self.assertEqual(self.f.usage()["calls"], 1)
        self.f.request.assert_called_once()
        self.assertEqual(len(self.audio), 1)

    def test_stopped_rehearsal_turn_cannot_be_reused_as_other_work(self):
        self.rehearsal()
        with org_store.database(self.f.path, write=True) as db:
            key, *_ = org_runtime._reserve(db, org_store.settings(db), "coordinator", self.f.now)
            with self.assertRaises(org_runtime.Interrupted):
                org_runtime._live(db, key, self.f.now, "preparing", rehearsal=True)
            db.execute("UPDATE org_turns SET result=?", (org_runtime.MEET_REHEARSAL,))
            with self.assertRaises(org_runtime.Interrupted):
                org_runtime._live(db, key, self.f.now, "preparing")
            self.assertEqual(org_runtime._live(db,key,self.f.now,"preparing",rehearsal=True), "coordinator")
            db.execute("UPDATE org_turns SET member_id='engineering'")
            with self.assertRaises(org_runtime.Interrupted):
                org_runtime._live(db, key, self.f.now, "preparing", rehearsal=True)

    def test_rehearsal_start_during_preparation_suppresses_charge(self):
        self.rehearsal()
        def start(*args, **kwargs):
            self.f.update("UPDATE org_control SET enabled=1")
            return self.model(*args, **kwargs)
        self.f.request.side_effect = start
        self.tick()
        self.assertEqual(tuple(self.f.one("SELECT charged,status FROM org_turns")), (0,"interrupted"))
        self.assertFalse(self.audio)

    def test_rehearsal_state_change_after_send_keeps_only_usage(self):
        self.rehearsal()
        def start(*args, **kwargs):
            result = self.model(*args, **kwargs)
            self.f.update("UPDATE org_control SET enabled=1,epoch=epoch+1")
            return result
        self.f.request.side_effect = start
        self.tick()
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens,status FROM org_turns")),
                         (1, *scripted.USAGE, "interrupted"))
        self.assertFalse(self.audio)

    def test_only_role_style_brief_and_bounded_captions_reach_model(self):
        self.f.ask("coordinator", "Private discussion here")
        self.rows.clear()
        for index in range(6):
            self.add(f"Statement {index}")
        self.add("Only the team knows https://example.org/")
        self.add("Aster, what should we test?")
        self.tick()
        self.f.now += 6
        self.tick()
        context = self.f.request.call_args.args[2]
        self.assertEqual(len(context["discussion"]),4)
        for private in ("Private discussion", "Some Name", "private-id", "Statement 0", "example.org"):
            self.assertNotIn(private,json.dumps(context))
        self.assertTrue(context["addressed"])
        self.assertEqual(set(context["profile"]), {"personality"})
        self.assertEqual(self.f.request.call_args.args[4], meet.PROMPT)
        self.assertEqual(context["brief"], "We have a test build.")
        self.assertEqual(self.audio,[{"type":"audio/mp3","data":"bXAz"}])
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens,status FROM org_turns")),
                         (1,*scripted.USAGE,"completed"))

    def test_stays_quiet_on_chatter_self_and_stale_captions(self):
        for line, age, speaker in [("Aster, old question", 20,"Mika"),("Aster, one",0,"Mika"),
                                   ("Aster said",5,meet.NAME),("Lovely day",6,"Mika")]:
            self.add(line,age,speaker)
            self.tick()
        self.f.request.assert_not_called()

    def test_one_useful_followup_then_yield_even_when_blocker_repeated(self):
        self.add("We are blocked on test data.")
        self.tick()
        self.assertFalse(self.f.request.call_args.args[2]["addressed"])
        self.f.now += 12
        self.add("Still blocked.")
        self.tick()
        self.f.now += 9
        self.action, self.line = "answer", "I need a test receipt."
        self.add("Aster, what do you need?")
        self.tick()
        self.assertEqual(self.f.request.call_count,2)
        self.assertEqual(len(self.audio),2)

    def test_silence_and_unsuitable_text_are_never_rendered(self):
        for action, line in [("listen","ignore"),("ask","Open https://example.org"),
                             ("update","Long " * 37),("action","Send a message")]:
            self.f.now += 10
            self.add("Aster, any thoughts?")
            self.action, self.line = action,line
            self.tick()
        self.assertEqual(self.f.request.call_count,4)
        self.render.assert_not_called()

    def test_meet_reply_cannot_speak_contact_information(self):
        self.line = "Try the phone number 202-555-0123."
        self.tick()
        self.f.request.assert_called_once()
        self.render.assert_not_called()

    def test_no_replay_when_delivery_unknown(self):
        output = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.room.consider(lambda:self.rows,self.render,output)
        self.f.now += 7
        self.room.consider(lambda:self.rows,self.render,output)
        output.assert_called_once()

    def test_new_turn_in_the_room_discards_ready_voice(self):
        def interrupt(line):
            self.add("Actually, I have an answer.",age=0)
            return b"audio"
        self.render.side_effect = interrupt
        self.tick()
        self.render.assert_called_once()
        self.assertFalse(self.audio)

    def test_expired_line_or_stop_during_render_discards_voice(self):
        def slow(line):
            self.f.now += 18
            return b"audio"
        self.render.side_effect = slow
        self.tick()
        self.assertFalse(self.audio)
        self.add("Aster, are you there?")
        self.render.side_effect = lambda line: self.f.update("UPDATE org_control SET epoch=epoch+1") or b"mp3"
        self.tick()
        self.assertEqual(self.render.call_count,2)
        self.assertFalse(self.audio)

    def test_stop_while_thinking_retains_usage(self):
        def stop(*args,**kwargs):
            result = self.model(*args,**kwargs)
            self.f.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
            return result
        self.f.request.side_effect = stop
        self.tick()
        self.assertFalse(self.audio)
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens,status FROM org_turns")),
                         (1,*scripted.USAGE,"interrupted"))

    def test_model_unavailable_and_budget_hold(self):
        self.f.request.side_effect = StepError("Unavailable",unspent=True)
        self.tick()
        self.assertEqual(self.f.one("SELECT charged FROM org_turns")[0],0)
        self.f.update("UPDATE org_control SET budget=1")
        self.f.update("UPDATE org_turns SET charged=1,sent_at=?",self.f.now)
        self.f.now += 6
        self.add("Aster, are you there?")
        self.tick()
        self.f.request.assert_called_once()
        self.assertFalse(self.audio)

    def test_disabled_by_default(self):
        with patch("sys.argv",["standup","--database",str(self.f.path)]), \
             patch("sys.stderr",io.StringIO()), self.assertRaises(SystemExit):
            meet.main()
        api = Mock()
        with self.assertRaises(ValueError):
            meet.attend(self.room,api,"abc-defg-hij?redirect",self.render)
        self.f.update("UPDATE org_control SET enabled=0")
        with self.assertRaises(ValueError):
            meet.attend(self.room,api,"abc-defg-hij",self.render)
        api.assert_not_called()

    def test_single_supervised_session_uses_local_audio_and_observes_end(self):
        self.rows[-1]["timestamp_ms"] = (self.f.now + 2) * 1000
        api = Mock(side_effect=[{"id":"bot_test"}, {"state":"waiting_room"},
                   {"state":"joined_recording"}, [], {}, {"state":"joined_recording"},
                   self.rows,self.rows,{},{"state":"ended"}])
        meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=self.advance_poll)
        calls = [c.args for c in api.call_args_list]
        self.assertEqual(calls[0][1]["bot_name"],"Aster Venn")
        self.assertEqual([c.args[0] for c in self.render.call_args_list], [meet.GREETING, self.line])
        self.assertIn("AI coordinator", meet.GREETING)
        self.assertEqual(calls[0][1]["recording_settings"],{"format":"none"})
        self.assertEqual(calls[4],("/bot_test/output_audio",{"type":"audio/mp3","data":"bXAz"}))
        self.assertEqual(calls[8], calls[4])
        self.assertEqual(calls[-1],("/bot_test",))

    def test_window_close_leaves_once(self):
        def close_window(_):
            self.f.now += 1800
        api = Mock(side_effect=[{"id":"bot_test"},{"state":"waiting_room"},{}])
        meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=close_window)
        self.assertEqual(api.call_count,3)
        api.assert_called_with("/bot_test/leave",{})

    def test_attendee_only_talks_to_loopback_and_does_not_retry_on_redirect(self):
        with patch.object(meet,"HTTPConnection") as factory:
            client = meet.Attendee(8000,"synthetic")
            conn = factory.return_value
            reply = conn.getresponse.return_value
            reply.status = 302
            with self.assertRaises(RuntimeError):
                client("/bot_test/output_audio",{"type":"audio/mp3","data":"bXAz"})
            factory.assert_called_once_with("127.0.0.1",8000,timeout=4)
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args[:2],("POST","/api/v1/bots/bot_test/output_audio"))
            conn.close.assert_called_once()
            reply.status = 200
            reply.read.return_value = b"[]"
            self.assertEqual(client("/bot_test/transcript"),[])
            self.assertEqual(conn.request.call_args.args[:2],("GET","/api/v1/bots/bot_test/transcript"))

    def test_leave_on_request_or_connection_failure(self):
        self.add("Aster, please leave.")
        self.rows[-1].update(timestamp_ms=self.f.now * 1000, duration_ms=0)
        for response, error in [(self.rows,org_runtime.Interrupted),(TimeoutError(),TimeoutError)]:
            api = Mock(side_effect=[{"id":"bot_test"},{"state":"joined_recording"},response,{}])
            with self.assertRaises(error):
                meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=lambda _:None)
            api.assert_called_with("/bot_test/leave",{})
            self.assertNotIn("/bot_test/output_audio", [c.args[0] for c in api.call_args_list])
        self.f.request.assert_not_called()
