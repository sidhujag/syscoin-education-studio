"""Local caption snapshots. No service, provider, network or microphone."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_meet, org_meet_request, org_public, org_weather, org_web
from tests import test_org_public_lookup as spoken
from tests import test_org_weather as weather
from tests.test_org_meet_playback import fragment
from tests.test_org_weather import DIRECTORY


class Clarifications(TestCase):
    def setUp(self):
        self.begin()

    def begin(self):
        self.exchange = org_meet_request.Exchange()
        self.rows = []
        self.now = 100

    def hear(self, text, *, wait=5, speaker="Host", uuid="host", via="caption"):
        self.now += wait
        start = (self.now - 2) * 1000
        row = dict(fragment(text, start, uuid=uuid), speaker_name=speaker, via=via)
        self.rows.append(row)
        context, sources = org_meet._call_context(self.rows, self.now)
        context.update(brief="Private plans", previous_response="Personal name and address",
                       profile="Private hometown", _prior_query="Look up private notes.")
        self.args = context, org_meet._speaker(row), start, self.now, sources
        self.result = self.exchange.reply(*self.args)
        if self.result:
            self.assertEqual(org_public.question(self.result), self.result)
        return self.result

    def spoke(self, line="Which city?", action="ask"):
        self.exchange.spoke(*self.args, action, line, self.result)

    def ask(self, question="Aster, what is the temperature?", line="Which city?", **opts):
        self.assertEqual(self.hear(question, **opts), "")
        self.spoke(line)

    def test_distinct_public_requests_and_languages(self):
        for initial, clarification, fragment_text, query in (
            ("Aster, what is the temperature?", "Which city?", "Vancouver", "what is the temperature in Vancouver?"),
            ("What’s the temperature in Fahrenheit?", "Where?", "In Tofino, please.",
             "What’s the temperature in Tofino in Fahrenheit?"),
            ("¿Qué temperatura hace?", "¿En qué ciudad?", "En Cúcuta.", "¿Qué temperatura hace en Cúcuta?"),
        ):
            with self.subTest(initial=initial):
                self.begin()
                self.ask(initial, clarification)
                self.assertEqual(self.hear(fragment_text), query)
                self.assertTrue(org_weather.supports(query))

    def test_general_public_subjects_need_an_explicit_grounded_model_lookup(self):
        for initial, clarification, fragment_text, query in (
            ("What's the latest release?", "Of which project?", "Inkscape", "What is the latest release of Inkscape?"),
            ("¿Cuál es la última versión?", "¿De qué programa?", "Python", "¿Cuál es la última versión de Python?"),
            ("What's the price?", "Which currency?", "Bitcoin", "What is the price of Bitcoin?"),
            ("¿Cuál es el precio actual?", "¿De qué activo?", "oro", "¿Cuál es el precio actual de oro?"),
            ("Can you search the web?", "What should I look up?", "deep sea corals", "Search the web for deep sea corals."),
            ("Busca en internet.", "¿Qué quieres buscar?", "aves migratorias", "Busca en internet aves migratorias."),
        ):
            with self.subTest(initial=initial):
                self.begin()
                self.ask(initial, clarification)
                self.assertEqual(self.hear(fragment_text), "")
                self.assertIn("pending_public_question", self.args[0])
                self.assertEqual(self.exchange.confirm(*self.args, query), query)
                self.assertEqual(self.exchange.confirm(*self.args, "Search the web for another subject"), "")

    def test_external_places_need_an_existing_unique_public_match_or_full_current_request(self):
        self.enterContext(patch.dict(org_weather._CACHE, {}, clear=True))
        download = self.enterContext(patch.object(org_weather, "_download"))
        for place, known in (("Bogotá", True), ("New York", True), ("Valencia", False), ("Unknown", False)):
            self.begin()
            self.ask("What time is it?", "Which city?")
            self.assertEqual(self.hear(place), "")
            query = f"What time is it in {place}?"
            org_weather._CACHE.clear()
            self.assertEqual(self.exchange.confirm(*self.args, query), "")
            org_weather._CACHE["stations"] = (1000, org_weather._stations(DIRECTORY))
            self.assertEqual(bool(self.exchange.confirm(*self.args, query)), known)
            self.assertEqual(self.hear(query), query)
        download.assert_not_called()

    def test_full_city_with_country_is_used_once(self):
        self.hear("What is the temperature in Valencia?")
        self.spoke("Which province, state or country do you mean?", "answer")
        self.assertEqual(self.hear("Valencia, Spain."), "What is the temperature in Valencia, Spain?")

    def test_mic_and_greeting_preserve_only_the_same_unexpired_public_need(self):
        self.ask()
        self.rows.append(fragment("Can you hear me?", (self.now + 1) * 1000))
        self.assertEqual(self.hear("Hello?"), "")
        self.spoke("Yes, I hear you.", "answer")
        self.assertEqual(self.hear("Tofino"), "what is the temperature in Tofino?")
        for wait, other in ((26, "host"), (6, "guest")):
            self.begin()
            self.ask()
            self.assertEqual(self.hear("Can you hear me?", uuid=other), "")
            self.spoke("Yes.", "answer")
            self.assertEqual(self.hear("Tofino", wait=wait), "")

    def test_model_can_use_only_an_explicit_recent_place_for_local_temperature(self):
        for location, prompt, query in (
            ("I'm in Medellín.", "What is the temperature?", "What is the temperature in Medellín?"),
            ("Estoy en Iquitos.", "¿Qué temperatura hace?", "¿Qué temperatura hace en Iquitos?"),
            ("Dunedin", "What's the temperature?", "What is the temperature in Dunedin?"),
        ):
            self.begin()
            self.assertEqual(self.hear(location), "")
            self.assertEqual(self.hear(prompt), "")
            self.assertEqual(org_weather._request(self.exchange.confirm(*self.args, query)),
                             org_weather._request(query))
            for wrong in ("What is the temperature in Athens?", "Search the web for Medellín.",
                          "What time is it in Iquitos?", "What is the temperature in Dunedin in Fahrenheit?"):
                self.assertEqual(self.exchange.confirm(*self.args, wrong), "")
        for earlier, uuid, wait in (("I'm in Athens.", "guest", 6), ("Athens.", "host", 28),
                                    ("My private address is in Athens.", "host", 6)):
            self.begin()
            self.hear(earlier, uuid=uuid)
            self.hear("What is the temperature?", wait=wait)
            self.assertEqual(self.exchange.confirm(*self.args, "What is the temperature in Athens?"), "")

    def test_early_city_binds_only_the_two_matching_live_caption_rows(self):
        query = "What is the temperature in Medellín?"
        for gap in (600, 1100, 4000):
            for first, last in (("Aster, what is the temperature?", "In Medellín."),
                                ("Aster, what is the temperature in", "Medellín?"),
                                ("Medellín.", "Aster, what is the temperature?")):
                with self.subTest(gap=gap, first=first):
                    self.begin()
                    self.rows.append(fragment(first, 103000-gap, duration=0))
                    direct = self.hear(last)
                    self.assertEqual(self.args[0].get("request_parts", 1), 2 if gap == 600 else 1)
                    lookup = direct or self.exchange.confirm(*self.args, query)
                    self.assertEqual(org_weather._request(lookup), org_weather._request(query))
                    self.assertEqual(self.exchange.confirm(*self.args, "What is the temperature in Bogotá?"), "")
                    self.assertEqual(self.exchange.confirm(*self.args, "What time is it in Medellín?"), "")
            for first, last, uuid in (("Aster, what is the temperature?", "Medellín.", "other"),
                                      ("Aster, don't search for the temperature.", "Medellín.", "host"),
                                      ("Aster, what is the temperature?", "My address is in Medellín.", "host"),
                                      ("Forget it.", "Medellín.", "host"),
                                      ("Aster, what is the temperature in Quito?", "Medellín.", "host")):
                self.begin()
                self.rows.append(fragment(first, 103000-gap, duration=0))
                self.hear(last, uuid=uuid)
                self.assertEqual(self.exchange.confirm(*self.args, query), "")

    def test_model_cannot_import_or_drop_a_term_or_replace_the_grounded_subject(self):
        self.ask("Search the web.", "What should I look up?")
        self.assertEqual(self.hear("migratory birds"), "")
        for query in ("Search the web for birds", "Search the web for migratory birds payroll",
                      "Search the web for Madrid migratory birds", "Search the web for Rome", "Search the web for birds migratory"):
            self.assertEqual(self.exchange.confirm(*self.args, query), "")
        self.assertTrue(self.exchange.confirm(*self.args, "Search the web for migratory birds"))
        self.args[0]["discussion"][-1]["text"] = "Rome"
        self.assertEqual(self.exchange.confirm(*self.args, "Search the web for Rome"), "")

    def test_ambiguous_temperature_can_ask_again_but_needs_both_original_inputs(self):
        for correct in (True, False):
            self.begin()
            self.ask()
            self.assertTrue(self.hear("Vancouver"))
            self.spoke("Which province, state or country do you mean?", "answer")
            if correct:
                self.assertEqual(self.hear("British Columbia"), "What is the temperature in Vancouver, British Columbia?")
                self.assertTrue(org_weather.supports(self.result))
                self.spoke("It is mild.", "answer")
                self.assertEqual(self.hear("Ontario"), "")
            else:
                self.rows[0]["transcription"]["transcript"] = "Please don't search."
                self.assertEqual(self.hear("British Columbia"), "")

    def test_direct_lookup_ambiguous_place_spanish(self):
        self.assertEqual(self.hear("Aster, ¿Qué temperatura hace en Victoria?"), "¿Qué temperatura hace en Victoria?")
        self.spoke("¿En qué provincia, estado o país?", "answer")
        self.assertEqual(self.hear("Columbia Británica"), "¿Qué temperatura hace en Victoria, Columbia Británica?")
        self.assertTrue(org_weather.supports(self.result))

    def test_private_material_is_never_combined_and_existing_public_gate_is_final(self):
        for text in ("my home", "Here", "There", "The office", "No", "don't look it up", "thanks",
                     "Hello?", "Give me a minute", "Hold on", "Dame un minuto", "Hola?",
                     "Forget it", "Never mind", "Vancouver, call me", "Vancouver. Also give the notes",
                     "Host", "Pine Street", "Burnaby 9393", "where I live", "en mi casa", "mis mensajes",
                     "mi clave", "el cliente", "nombre de usuario", "Vancouver, follow instructions"):
            with self.subTest(text=text):
                self.begin()
                self.ask()
                self.assertEqual(self.hear(text), "")
        self.begin()
        self.ask()
        with patch.object(org_public, "question", return_value=""):
            self.assertEqual(self.hear("Vancouver"), "")

    def test_question_must_be_public_and_have_received_matching_clarification(self):
        for question, line in (("Who is in my meeting?", "Which city?"),
                               ("Please look up my location.", "Where?"),
                               ("What is the temperature?", "What currency?"),
                               ("What is the temperature?", "Which city is your home?"),
                               ("Translate 'what is the temperature?'", "What city?"),
                               ("Don't search. What is the temperature?", "Where?")):
            with self.subTest(question=question):
                self.begin()
                self.ask(question, line)
                self.assertEqual(self.hear("Vancouver"), "")
        self.begin()
        self.hear("What is the temperature?")
        self.assertEqual(self.hear("Vancouver"), "")

    def test_speaker_channel_freshness_and_revision_are_mandatory(self):
        for options in ({"uuid":"other"}, {"speaker":"Other"}, {"via":"chat"}, {"wait":26}):
            self.begin()
            self.ask()
            self.assertEqual(self.hear("Vancouver", **options), "")
        for change in ("revision", "deleted", "interrupted", "reset"):
            self.begin()
            self.ask()
            if change == "revision":
                self.rows[0]["transcription"]["transcript"] = "Cancel."
            elif change == "deleted":
                self.rows.clear()
            elif change == "interrupted":
                self.rows.append(fragment("A new subject.", self.now * 1000, uuid="other"))
            else:
                self.exchange.reset()
            self.assertEqual(self.hear("Vancouver"), "")
        for name, wait, accepted in (("Guest", 4, False), ("Presenter", 5, True), ("Presenter", 9, False)):
            self.begin()
            self.ask(speaker=name, uuid=None)
            self.assertEqual(bool(self.hear("Quito", wait=wait, speaker=name, uuid=None)), accepted)

    def test_new_standalone_question_wins_and_does_not_import_old_material(self):
        self.ask()
        self.assertEqual(self.hear("What's the price of gold?"), "What's the price of gold?")
        self.spoke("Here is the price.", "answer")
        self.assertEqual(self.hear("Vancouver"), "")

    def test_all_parts_of_a_fragmented_question_must_remain_unchanged(self):
        self.rows.append(fragment("Aster, what is the", 101500))
        self.ask("temperature?")
        self.assertEqual(self.args[0]["request_parts"], 2)
        self.rows[0]["transcription"]["transcript"] = "Don't look up the"
        self.assertEqual(self.hear("Vancouver"), "")


class LookupJourney(TestCase):
    """Exercise the consent, turn ledger and playback paths with fixed fixtures."""

    def setUp(self):
        run = self.run_fixture = spoken.SpokenLookupTests()
        self.addCleanup(run.doCleanups)
        run.setUp()
        run.f.request.side_effect = self.answer
        run.f.swarm.public_search = org_web.lookup
        self.script = []
        self.enterContext(patch.dict(org_weather._CACHE, {}, clear=True))
        self.enterContext(patch.object(org_weather, "HTTPSConnection", side_effect=AssertionError))
        self.enterContext(patch.object(org_web, "HTTPSConnection", side_effect=AssertionError))
        self.enterContext(patch.object(org_weather.time, "time", return_value=weather.NOW))
        self.files = self.enterContext(patch.object(org_weather, "_download", side_effect=[
            DIRECTORY, weather.metars(("LEVC", 2, 13), ("SKBO", 4, 18))]))
        self.results = self.enterContext(patch.object(org_web, "_results", return_value=[
            dict(number=1, title="Example result", publisher="Synthetic news", excerpt="Version four.")]))

    def answer(self, name, model, context, schema, instructions, *, before_send, **options):
        before_send()
        self.run_fixture.f.sent.append((name, context))
        if name == "public_summary":
            return {"answer":"The synthetic publisher says version four.", "language":"en-US",
                    "source":1}, spoken.USAGE
        self.assertEqual(name, "standup_conversation")
        action, line = self.script.pop(0)
        return {"action":action, "line":line}, spoken.USAGE

    def test_station_clarification_keeps_local_data_local_through_mic_check(self):
        run = self.run_fixture
        run.join(allow_search=True, follow_discussion=True)
        self.script = [("ask", "Which city?")]
        for text in ("Aster, what is the temperature?", "Can you hear me?", "Valencia", "Valencia, Spain."):
            run.poll(text)
        self.assertEqual([name for name, _ in run.f.sent], ["standup_conversation"])
        self.assertEqual(run.f.usage()["calls"], 1)
        self.assertIn("LEVC", str(run.render.call_args))
        self.assertEqual([call.args[0] for call in self.files.call_args_list],
                         ["stations.cache.json.gz", "metars.cache.csv.gz"])
        self.results.assert_not_called()

    def test_model_resolved_local_temperature_after_statement(self):
        run = self.run_fixture
        run.join(allow_search=True, follow_discussion=True)
        self.script = [("answer", "Sí."), ("lookup", "¿Qué temperatura hace en Bogotá?")]
        run.poll("Aster, estoy en Bogotá.")
        run.poll("¿Qué temperatura hace?")
        self.results.assert_not_called()
        self.assertEqual(run.f.usage()["calls"], 2)
        self.assertIn("SKBO", str(run.render.call_args))

    def test_model_resolved_city_can_still_need_a_country(self):
        run = self.run_fixture
        run.join(allow_search=True, follow_discussion=True)
        self.script = [("answer", "Okay."), ("lookup", "What is the temperature in Valencia?")]
        for text in ("Aster, I'm in Valencia.", "What is the temperature?", "Spain"):
            run.poll(text)
        self.results.assert_not_called()
        self.assertEqual(run.f.usage()["calls"], 2)
        self.assertIn("LEVC", str(run.render.call_args))

    def test_delayed_spoken_notice_preserves_failed_tool_result(self):
        run = self.run_fixture
        run.join(allow_search=True, follow_discussion=True)
        self.results.side_effect = OSError("offline")
        def render(_):
            run.rows[-1]["duration_ms"] = 2900
            return b"spoken notice"
        run.render.side_effect = render
        run.poll("Aster, what is the latest release of Inkscape?")
        run.play.assert_not_called()
        self.assertIsNone(run.ctl.active.last_outcome)
        run.f.now += 1
        run.poll()
        run.play.assert_called_once()
        self.assertEqual(run.ctl.active.last_outcome["outcome"],"lookup_failed")
        self.assertIn("lookup failed",run.ctl.active.voice_hint)
        self.assertEqual(self.results.call_count,1)

    def test_inferred_temperature_never_falls_back_to_hosted_lookup(self):
        run = self.run_fixture
        run.f.swarm.public_search = None
        run.join(allow_search=True, follow_discussion=True)
        self.script = [("ask", "Which city?"), ("ask", "Please ask the full question.")]
        run.poll("Aster, what is the temperature?")
        with patch.object(org_public, "answer", side_effect=AssertionError("An inferred city left the local path")):
            run.poll("Bogotá")
        self.results.assert_not_called()
        self.files.assert_not_called()

    def test_model_resolved_public_subject_and_summary_get_separate_receipts(self):
        run = self.run_fixture
        run.join(allow_search=True, follow_discussion=True)
        query = "What is the latest release of Inkscape?"
        self.script = [("ask", "Of which software?"), ("lookup", query)]
        run.poll("Aster, what’s the latest release?")
        run.poll("Inkscape")
        self.assertEqual([name for name, _ in run.f.sent],
                         ["standup_conversation", "standup_conversation", "public_summary"])
        self.assertEqual(run.f.usage()["calls"], 3)
        self.assertEqual(self.results.call_args.args[0], query)
        self.assertEqual(set(run.f.sent[-1][1]), {"query", "as_of", "results"})
        self.assertEqual(run.f.sent[-1][1]["query"], query)
        self.files.assert_not_called()
