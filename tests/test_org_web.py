"""Isolated tests of the app's public provider. No network, real call or model."""
from unittest import TestCase
from unittest.mock import Mock,patch

from studio import org_web as web, org_public, org_voice, org_meet
from studio.swarm import StepError
from tests import test_org_public_lookup as spoken


class Search(TestCase):
    def setUp(self):
        self.before = Mock()
        self.conn = self.enterContext(patch.object(web,"HTTPSConnection")).return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b"""<rss><channel>
            <item><link>file:///example</link><description>Bad link</description></item>
            <item><link>https://example.org/article</link><title>Forests</title>
            <description>Redwoods are trees.</description></item></channel></rss>"""
        self.model = self.enterContext(patch.object(web.codex_runner,"request"))
        self.model.return_value = dict(source=1,answer="Redwoods are trees.",language="en-US"), (10,5)

    def test_topic_keeps_subject_and_strips_command(self):
        self.assertEqual(web._topic("Search the web for the height of Mount Everest."),"mount everest height")
        self.assertEqual(web._topic("Find redwood forests online"),"redwood forests")

    def test_public_material_is_only_search_evidence(self):
        self.assertEqual(web.lookup("Search the web for redwood forests", "astra",self.before,timeout=14)[1],(10,5))
        self.assertEqual(self.conn.request.call_args.args[0],"GET")
        self.assertIn("q=redwood+forests",self.conn.request.call_args.args[1])
        name, _, context, *_ = self.model.call_args.args
        self.assertEqual(name,"public_summary")
        self.assertEqual(set(context),{"query","as_of","results"})
        self.assertEqual(len(context["results"]),1)
        self.assertEqual(context["results"][0]["publisher"],"example.org")
        self.assertIs(self.model.call_args.kwargs["before_send"],self.before)
        self.conn.close.assert_called_once()

    def test_no_action_on_private_or_malformed_data(self):
        with self.assertRaises(StepError):
            web.lookup("Tell me my private code", "astra", self.before,timeout=10)
        self.conn.request.assert_not_called()
        for status, data in [(301,b"redirect"),(200,b"<rss>"),(200,b"<!DOCTYPE rss><rss/>"),(200,b"a"*262145)]:
            self.response.status, self.response.read.return_value = status, data
            with self.assertRaises(StepError):
                web.lookup("Look up redwood forests","astra",self.before,timeout=10)
        self.model.assert_not_called()
        self.before.assert_not_called()

    def test_rejects_unattributed_claim(self):
        self.model.return_value[0]["source"] = 2
        with self.assertRaises(StepError):
            web.lookup("Look up redwood forests","astra",self.before,timeout=10)

    def test_temperature_no_model_or_search_query(self):
        for words in ("Aster, what's the temp in Vancouver?", "whats the temp in Vancouver", "¿Qué temperatura hace en Lima?"):
            q=org_public.question(words)
            self.assertTrue(q)
            with patch.object(web.org_weather,"lookup",return_value={"text":"Eight degrees.","language":"en-US"}):
                answer,usage=web.lookup(q,"astra",self.before,timeout=14)
                self.assertEqual(usage,(0,0))
        self.assertEqual(self.before.call_count,3)
        self.model.assert_not_called()
        self.conn.request.assert_not_called()


class InMeet(TestCase):
    def setUp(self):
        self.room=spoken.SpokenLookupTests()
        self.addCleanup(self.room.doCleanups)
        self.room.setUp()
        self.r=self.room
        self.r.f.swarm.public_search=web.lookup

    def test_fresh_spoken_answer_without_model_call(self):
        self.r.join(allow_search=True)
        line = {"text":"NOAA reported eight degrees Celsius at Vancouver airport.","language":"en-US"}
        with patch.object(web.org_weather,"lookup",return_value=line) as get:
            self.r.poll("Aster, what is the temp in Vancouver?")
            self.r.poll()
        get.assert_called_once()
        self.r.render.assert_called_once_with(org_voice.Spoken(line["text"],"en-US"))
        self.r.play.assert_called_once()
        self.assertFalse(self.r.f.sent)
        self.assertEqual(self.r.f.usage()["calls"],0)

    def test_failure_is_spoken_once_without_guessing(self):
        self.r.join(allow_search=True)
        with patch.object(web.org_weather,"lookup",return_value=None):
            self.r.poll("Aster, what's the temperature in Vancouver?")
            self.r.poll()
        self.r.render.assert_called_once_with(org_voice.Spoken("I couldn’t verify that just now.","en-US"))
        self.r.play.assert_called_once()
        self.assertEqual(self.r.f.usage()["calls"],0)

    def test_cancellation_suppresses_fallback_and_result(self):
        self.r.join(allow_search=True)
        def end_call(*args,**kwargs):
            self.r.ctl.active.cancel.set()
            return None
        with patch.object(web.org_weather,"lookup",side_effect=end_call):
            self.r.poll("Aster, what's the temp in Vancouver?")
        self.r.render.assert_not_called()
        self.r.play.assert_not_called()

    def test_no_search_without_session_opt_in(self):
        self.r.join(allow_search=False)
        with patch.object(web.org_weather,"lookup") as get:
            self.r.poll("Aster, what's the temp in Vancouver?")
        get.assert_not_called()
        self.assertEqual(self.r.f.sent[0][0],"standup_conversation")
