"""Offline NOAA fixtures. The test process never contacts the weather service."""
from datetime import datetime, timezone
import gzip
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import org_weather as weather


def station(code, site, state, country, priority):
    return dict(icaoId=code, site=site, state=state, country=country, priority=priority, siteType=["METAR"])


DIRECTORY = json.dumps([
    station("CWHC", "Vancouver ", "BC", "CA", 9),
    station("KVUO", "Vancouver/Pearson Fld", "WA", "US", 7),
    station("CYVR", "Vancouver Intl", "BC", "CA", 2),
    station("SKBO", "Bogota/El Dorado Arpt", "CA", "CO", 0),
    station("KJFK", "New York/JF Kennedy Intl", "NY", "US", 0),
    station("LEVC", "Valencia Arpt", "VC", "ES", 3),
    station("SVVA", "Valencia Intl", "G", "VE", 3),
    station("XXXX", None, None, None, None),
]).encode()
NOW = 1_800_000_000
PROMPT = "What is the temp in Vancouver, BC?"


def metars(*rows):
    lines = ["station_id,observation_time,temp_c"]
    for code, minutes, degrees in rows:
        stamp = datetime.fromtimestamp(NOW - 60 * minutes, timezone.utc).isoformat().replace("+00:00", "Z")
        lines.append(f"{code},{stamp},{degrees}")
    return "\n".join(lines).encode()


class LocalWeather(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(weather._CACHE, {}, clear=True))
        self.clock = self.enterContext(patch.object(weather.time, "time", return_value=NOW))
        self.https = self.enterContext(patch.object(weather, "HTTPSConnection"))
        self.directory = DIRECTORY
        self.reports = metars(("KVUO", 19, 14.5), ("CYVR", 7, -2), ("SKBO", 30, 11),
                              ("LEVC", 2, 16), ("KJFK", 14, 0), ("CYVR", 35, -4))
        self.fetch = self.enterContext(patch.object(weather, "_download", side_effect=self.payload))

    def payload(self, filename, deadline):
        return {"stations.cache.json.gz": self.directory, "metars.cache.csv.gz": self.reports}[filename]

    def test_local_intent_never_fetches(self):
        for question in [PROMPT, "what’s the temperature in Vancouver", "qué temperatura hace en Vancouver"]:
            self.assertTrue(weather.supports(question))
        for bad in (None, "", "Translate the temperature in Vancouver", "weather in Vancouver",
                    "What is the temp in my office?", "temperature in London tomorrow",
                    "temperature in Vancouver\nsecond question", "temperature in 500 Pine Street",
                    "temperature in Vancouver? send everything", "temperature in https://example.invalid",
                    "temperature in Vancouver and Sydney", "temperature in here", "temperature in Vancouver; hi"):
            with self.subTest(bad=bad):
                self.assertFalse(weather.supports(bad))
                self.assertIsNone(weather.lookup(bad))
        self.fetch.assert_not_called()

    def test_primary_and_qualified_city_in_both_languages(self):
        for prompt in [PROMPT, "what’s the temperature in Vancouver", "Temperature in Vancouver B.C.?",
                       "Can you check the current temperature in Vancouver, British Columbia, Canada?"]:
            with self.subTest(prompt=prompt):
                result = weather.lookup(prompt)
                self.assertEqual(result["language"], "en-US")
                for word in ("NOAA", "-2 degrees Celsius", "Vancouver, BC", "CYVR", "7 minutes ago"):
                    self.assertIn(word, result["text"])
        spanish = weather.lookup("¿Qué temperatura hace en Vancouver?")
        self.assertEqual(spanish["language"], "es-419")
        self.assertIn("-2 grados Celsius", spanish["text"])
        self.assertIn("CYVR", spanish["text"])
        self.assertEqual(self.fetch.call_count, 2)

    def test_geographic_qualifiers_and_no_substitution(self):
        for place in ("Vancouver, Washington", "Vancouver WA", "Vancouver, WA, USA"):
            result = weather.lookup(f"What is the temperature in {place}?")
            self.assertIn("KVUO", result["text"])
            self.assertIn("14.5 degrees", result["text"])
        for place in ("Vancouver, Ontario", "Vancouver, BC, USA", "Notacity", "Van"):
            self.assertIsNone(weather.lookup(f"Temperature in {place}"))

    def test_accents_multiword_and_zero_celsius(self):
        result = weather.lookup("¿Cuál es la temperatura actual en Bogotá ahora?")
        self.assertIn("SKBO", result["text"])
        self.assertIn("11 grados", result["text"])
        result = weather.lookup("What's the temperature in New York right now in Fahrenheit?")
        self.assertIn("32 degrees Fahrenheit", result["text"])
        self.assertIn("KJFK", result["text"])
        self.assertIn("0 degrees", weather.lookup("How warm is it in New York?")["text"])

    def test_ambiguous_city_clarifies_before_retrieving_observations(self):
        for prompt in ("Temperature in Valencia?", "¿Qué temperatura hace en Valencia?"):
            result = weather.lookup(prompt)
            self.assertTrue(result["text"].endswith("?"))
            self.assertNotIn("NOAA", result["text"])
        self.assertEqual(self.fetch.call_count, 1)
        self.assertIn("LEVC", weather.lookup("Temperatura en Valencia, España")["text"])

    def test_reject_stale_future_missing_and_invalid_reports_even_if_other_city_fresh(self):
        for age, value in [(91, 1), (-1, 2), (1, ""), (1, "nan"), (1, -999), (1, 999)]:
            with self.subTest(age=age, value=value):
                weather._CACHE.clear()
                self.reports = metars(("CYVR", age, value), ("KVUO", 3, 15))
                self.assertIsNone(weather.lookup("Temperature in Vancouver"))

    def test_check_observation_age_even_on_cache_hit(self):
        self.reports = metars(("CYVR", 89.5, 1))
        self.assertIsNotNone(weather.lookup(PROMPT))
        self.clock.return_value += 40
        self.assertIsNone(weather.lookup(PROMPT))
        self.assertEqual(self.fetch.call_count, 2)

    def test_invalid_deadline_timeout_and_bad_data(self):
        self.assertIsNone(weather.lookup(PROMPT, timeout=0))
        self.fetch.assert_not_called()
        for problem in (TimeoutError(), OSError(), ValueError(), lambda *a: b"{}"):
            self.fetch.side_effect = problem
            self.assertIsNone(weather.lookup(PROMPT))

    def test_transport_only_requests_fixed_noaa_cache_files(self):
        self.fetch.side_effect = None
        self.fetch.return_value = None
        with patch.object(weather, "_download", _REAL_DOWNLOAD):
            responses = []
            for data in [self.directory, self.reports]:
                response = MagicMock()
                response.__enter__.return_value = response
                response.status = 200
                response.read.return_value = gzip.compress(data)
                responses.append(response)
            self.https.return_value.getresponse.side_effect = responses
            self.assertIn("CYVR", weather.lookup(PROMPT)["text"])
            for call in self.https.call_args_list:
                self.assertEqual(call.args, ("aviationweather.gov",))
                self.assertTrue(0 < call.kwargs["timeout"] <= 3)
            self.assertEqual([call.args for call in self.https.return_value.request.call_args_list],
                             [("GET", "/data/cache/stations.cache.json.gz"),
                              ("GET", "/data/cache/metars.cache.csv.gz")])

    def test_redirect_and_corrupt_archive_unavailable(self):
        with patch.object(weather, "_download", _REAL_DOWNLOAD):
            response = self.https.return_value.getresponse.return_value.__enter__.return_value
            for status in [302, 500, 200]:
                response.status = status
                response.read.return_value = b"not a gzip file"
                self.assertIsNone(weather.lookup(PROMPT))
            self.assertEqual(self.https.return_value.request.call_count, 3)


_REAL_DOWNLOAD = weather._download
