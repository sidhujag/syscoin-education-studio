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

    def test_only_brief_and_bounded_captions_reach_model(self):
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
        api = Mock(side_effect=[{"id":"bot_test"}, {"state":"waiting_room"},
                   {"state":"joined_recording"}, self.rows,self.rows,{},{"state":"ended"}])
        meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=lambda _:None)
        calls = [c.args for c in api.call_args_list]
        self.assertEqual(calls[0][1]["bot_name"],"Aster Venn (AI)")
        self.assertEqual(calls[0][1]["recording_settings"],{"format":"none"})
        self.assertEqual(calls[5],("/bot_test/output_audio",{"type":"audio/mp3","data":"bXAz"}))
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
        for response, error in [(self.rows,org_runtime.Interrupted),(TimeoutError(),TimeoutError)]:
            api = Mock(side_effect=[{"id":"bot_test"},{"state":"joined_recording"},response,{}])
            with self.assertRaises(error):
                meet.attend(self.room,api,"abc-defg-hij",self.render,sleep=lambda _:None)
            api.assert_called_with("/bot_test/leave",{})
        self.f.request.assert_not_called()
