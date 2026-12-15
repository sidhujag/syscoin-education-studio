"""Offline provider regressions. Neither the network nor a model is used."""
from email.utils import formatdate
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_public, org_weather as weather, org_web as web
from studio.swarm import StepError
from tests.test_org_weather import DIRECTORY, NOW, metars


def item(title, detail, link="https://example.org/info", age=0):
    return (f"<item><title>{title}</title><description>{detail}</description><link>{link}</link>"
            f"<pubDate>{formatdate(NOW-age, usegmt=True)}</pubDate></item>")


def feed(*items):
    return ("<rss><channel>"+"".join(items)+"</channel></rss>").encode()


class Providers(TestCase):
    def setUp(self):
        self.before = Mock()
        self.request = self.enterContext(patch.object(web.codex_runner,"request"))
        self.conn = self.enterContext(patch.object(web,"HTTPSConnection"))
        self.response = self.conn.return_value.getresponse.return_value
        self.response.status = 200
        self.enterContext(patch.object(weather,"HTTPSConnection",side_effect=AssertionError("Network")))
        self.enterContext(patch.object(weather.time,"time",return_value=NOW))
        self.enterContext(patch.dict(weather._CACHE,clear=True))
        self.data = self.enterContext(patch.object(weather,"_download",side_effect=[
            DIRECTORY, metars(("CYVR",7,8),("KVUO",18,11))]))

    def lookup(self, prompt):
        query = org_public.question(prompt)
        self.assertTrue(query)
        return web.lookup(query,"fixture",self.before,timeout=14)

    def test_spoken_and_explicit_temperature_questions_stay_on_the_no_query_path(self):
        for prompt in ("What temperature is it in Vancouver today?",
                       "What's the temperature outside in Vancouver, B C?",
                       "Check the temperature in Vancouver BC, Canada.",
                       "Temperature in Vancouver British Columbia Canada",
                       "What’s the temperature in Vancouver BC Canada, right now?",
                       "Can you search the web for the temperature in Vancouver, BC?",
                       "Look up the current temperature in Vancouver British Columbia",
                       "¿Qué temperatura hace en Vancouver hoy?"):
            with self.subTest(prompt=prompt):
                result,usage = self.lookup(prompt)
                self.assertEqual(usage,(0,0))
                self.assertIn("CYVR",result["text"])
                self.assertIn("8 ",result["text"])
        self.assertIn("KVUO",self.lookup("Temperature in Vancouver Washington United States")[0]["text"])
        for place in ("Vancouver BC United States","Vancouver, WA Canada"):
            self.assertIsNone(weather.lookup("Temperature in "+place))
        self.assertEqual(self.data.call_count,2)
        self.request.assert_not_called()
        self.conn.assert_not_called()

    def test_bad_row_does_not_invalidate_the_whole_station_catalog(self):
        source = [None,{},dict(siteType=1),dict(siteType=["METAR"],icaoId="CYVR",site=12)]
        source.extend(json.loads(DIRECTORY))
        self.data.side_effect = [json.dumps(source).encode(),metars(("CYVR",6,8))]
        self.assertIn("CYVR",self.lookup("Temperature in Vancouver BC")[0]["text"])

    def test_fahrenheit_and_singular_units_are_spoken_at_the_station(self):
        self.data.side_effect = [DIRECTORY,metars(("CYVR",6,1))]
        self.assertIn("1 degree Celsius",self.lookup("Temperature in Vancouver, BC")[0]["text"])
        self.assertIn("1 grado Celsius",self.lookup("Temperatura en Vancouver")[0]["text"])
        spoken,_ = self.lookup("Temperature in Vancouver BC today in degrees Fahrenheit")
        self.assertIn("33.8 degrees Fahrenheit",spoken["text"])

    def test_a_failed_refresh_only_keeps_readings_within_the_existing_freshness_limit(self):
        self.data.side_effect = [DIRECTORY,metars(("CYVR",88,8)),TimeoutError(),TimeoutError()]
        with patch.object(weather.time,"monotonic",return_value=100) as clock:
            self.assertIn("CYVR",self.lookup("Temperature in Vancouver BC")[0]["text"])
            clock.return_value += 65
            weather.time.time.return_value += 65
            self.assertIn("89 minutes ago",self.lookup("Temperature in Vancouver BC")[0]["text"])
            clock.return_value += 65
            weather.time.time.return_value += 65
            with self.assertRaises(StepError) as error:
                self.lookup("Temperature in Vancouver BC")
            self.assertTrue(error.exception.unspent)
        self.conn.assert_not_called()
        self.request.assert_not_called()

    def test_irrelevant_hits_switch_bing_feed_before_a_single_summary(self):
        self.response.read.side_effect = [
            feed(item("Canadian Tire","Canada's automotive retailer")),
            feed(item("Bad link","Canadian telescopes",link="https://[broken"),
                 item("Canadian space telescopes","An observatory in orbit.",
                      link="http://www.bing.com/news/apiclick.aspx?ref=Rss&amp;url=https%3A%2F%2Fscience.example.org%2Fnews"))]
        self.request.return_value = dict(source=1,answer="An observatory.",language="en-US"),(11,7)
        self.assertEqual(self.lookup("Search the web for Canadian space telescopes")[1],(11,7))
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.args[0],"public_summary")
        result, = self.request.call_args.args[2]["results"]
        self.assertEqual(result["publisher"],"science.example.org")
        self.assertEqual(result["number"],1)
        self.assertNotIn("http",json.dumps(result))
        self.assertEqual([c.args for c in self.conn.call_args_list],[("www.bing.com",)]*2)
        self.assertEqual([c.args[1].split("?")[0] for c in self.conn.return_value.request.call_args_list],
                         ["/search","/news/search"])

    def test_recent_news_has_dated_items_and_no_index_time_substitution(self):
        self.response.read.return_value = feed(
            item("NASA missions","Old.",age=9*86400), item("NASA lunar","Recent.",age=3600),
            item("NASA funding","Future.",age=-35), item("NASA update","Latest.",age=60))
        with patch.object(web.time,"time",return_value=NOW):
            rows = web._results("What is the latest NASA news?",3)
        self.assertEqual([r["excerpt"] for r in rows],["Latest.","Recent."])
        self.assertEqual([r["number"] for r in rows],[1,2])
        self.assertIn("published",rows[0])
        self.response.read.return_value = feed(item("NASA","Old",age=9*86400))
        with self.assertRaises(StepError) as error:
            self.lookup("What is the latest NASA news?")
        self.assertTrue(error.exception.unspent)
        self.request.assert_not_called()

    def test_unrelated_results_from_both_feeds_and_timeouts_skip_the_model(self):
        self.response.read.return_value = feed(item("Account sign-in","Banking page"))
        with self.assertRaises(StepError) as error:
            self.lookup("Look up redwood forests")
        self.assertTrue(error.exception.unspent)
        self.assertEqual(self.conn.call_count,2)
        self.conn.return_value.getresponse.side_effect = TimeoutError()
        with self.assertRaises(StepError) as error:
            self.lookup("Look up redwood forests")
        self.assertTrue(error.exception.unspent)
        self.request.assert_not_called()
        self.before.assert_not_called()

    def test_deadline_covers_both_feeds_and_never_starts_a_late_summary(self):
        self.response.read.return_value = feed(item("Account sign-in","Banking page"))
        with patch.object(web.time,"monotonic",side_effect=[0,.2,.3,4]):
            self.assertEqual(web._results("Look up redwood forests",3),[])
        self.assertEqual(self.conn.call_count,1)
        self.assertEqual(web._topic("Look up the orbital period of the moon"),"moon orbital period")
        with patch.object(web,"_results",return_value=[dict(number=1)]), \
                patch.object(web.time,"monotonic",side_effect=[0,14]):
            with self.assertRaises(StepError) as error:
                self.lookup("Look up redwood forests")
        self.assertTrue(error.exception.unspent)
        self.request.assert_not_called()

    def test_original_lookup_gate_still_runs_before_retrieving_anything(self):
        for query in ("Look up the temperature in my office","Search the web for private messages"):
            with self.assertRaises(StepError):
                web.lookup(query,"fixture",self.before,timeout=14)
        self.data.assert_not_called()
        self.conn.assert_not_called()
        self.request.assert_not_called()
