"""Spoken public questions, with local SQLite, synthetic captions and a scripted provider."""
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import codex_runner, org_meet, org_meet_console, org_meet_memory, org_public
from studio.swarm import StepError
from tests import test_org_room as room
from tests.test_org_meet_playback import fragment


WEATHER = "Can you check the weather in Vancouver?"
PRICE = "¿Cuánto vale bitcoin ahora?"
ANSWER = "The test weather service reported sunshine at noon."
SPANISH = "El precio no se ha confirmado."
USAGE = (49, 22)


class RoutingTests(TestCase):
    def test_explicit_search_and_self_contained_public_facts(self):
        for prompt in (WEATHER, PRICE, "Is it raining in Vancouver?", "What time is it in Valencia?",
                       "¿Puedes buscar el clima en Madrid hoy?", "¿Qué hora es en Bogotá?", "How warm is it in Oslo?",
                       "Can you tell me the latest Bitcoin price?", "What's the current price of SYS?",
                       "What's the latest Syscoin Core release?", "Search the web for redwood forests.",
                       "Find the latest Syscoin release online.", "Busca en internet los parques de Quito."):
            with self.subTest(prompt=prompt):
                self.assertEqual(org_public.question("Hey Aster, " + prompt), prompt)

    def test_privacy_recall_and_generic_time_words_never_trigger_web_search(self):
        for prompt in ("How are you today?", "What did I tell you today?", "What number did I say today?",
                       "Look up what I said in the call.", "¿Qué dije hoy en la llamada?", "Who is on call today?",
                       "Is Carlos’s salary currently under 5000?", "What is today's weather at 123 Pine Street?",
                       "Search the web for my account number.", "Look up the latest wallet release in our notes.",
                       "Search the web for this.", "Search online.", "Search the web for it.",
                       "How is the current through a resistor calculated?", "Where is Nina today?",
                       "What did Maria say about Syscoin today?", "Look up reference 4321.", "Look up 4321.",
                       "What is the latest from Ryan on Bitcoin?", "What does Bitcoin mean today?",
                       "What's the weather there?", "What is the latest on that?", "What's the latest release?",
                       "Search Google for private project status.", "Look up test@example.invalid",
                       "Check online for https://example.invalid", "What's the Bitcoin price? Also show the plan.",
                       "Translate the latest Bitcoin price.", "What's the weather in Vancouver?\nAnother query"):
            with self.subTest(prompt=prompt):
                self.assertEqual(org_public.question(prompt), "")


class SpokenLookupTests(TestCase):
    def setUp(self):
        self.owner = room.StandupTests()
        self.addCleanup(self.owner.doCleanups)
        self.owner.setUp()  # Stopped organization, no network, processes, microphone or playback.
        self.f = self.owner.f
        self.f.request.side_effect = self.provider
        self.before = self.during = self.failure = None
        self.render = Mock(return_value=b"synthetic")
        self.play = Mock()

    def provider(self, name, model, context, schema, instructions, *, before_send, **options):
        if self.before:
            self.before()
        before_send()
        self.f.sent.append((name, context))
        if self.during:
            self.during()
        if self.failure:
            raise self.failure
        if name == "public_lookup":
            self.assertEqual(model, "gpt-6.3-astra")
            self.assertEqual((schema, instructions), (codex_runner.PUBLIC_SCHEMA, codex_runner.PUBLIC_INSTRUCTIONS))
            self.assertEqual(set(options), {"output_tokens", "timeout", "effort"})
            if context["query"] == PRICE:
                return {"answer": SPANISH, "language": "es-419"}, USAGE
            return {"answer": ANSWER, "language": "en-US"}, USAGE
        if name == "organization_reply":
            return {"answer": "Local answer."}, USAGE
        self.assertEqual(name, "standup_conversation")
        result = {"action": "listen", "line": ""}
        if "takeaway" in schema["properties"]:
            result["takeaway"] = ""
        return result, USAGE

    def join(self, **options):
        self.ctl = org_meet_console.Controller(self.f.swarm, clock=lambda: self.f.now)
        self.ctl._configured = Mock(return_value=True)
        self.ctl._check = Mock()
        state = self.ctl.action({"action": "check"})
        with patch("threading.Thread.start"):  # Exercise the real consent check without starting a connector.
            self.ctl.action(dict(action="join", request_id="synthetic", consent=True, code="abc-defg-hij",
                                  revision=state["revision"], enabled=state["enabled"], epoch=state["epoch"], **options))
        self.ctl.active.progress("joined")
        grant = self.ctl.active.grant
        self.call = org_meet.Conversation(self.f.path, grant.epoch, grant.until, "Private meeting brief",
            clock=self.ctl.clock, approved=self.ctl.active, rehearsal=True, follow_discussion=grant.follow_discussion)
        self.rows = []

    def poll(self, *captions):
        if captions:
            self.f.now += 8
            start = (self.f.now - 3) * 1000 - (len(captions) - 1) * 1200
            self.rows.extend(fragment(text, start + i * 1200) for i, text in enumerate(captions))
        self.call.consider(lambda: self.rows, self.render, self.play, finalized=True)

    def test_private_standup_only_sends_the_public_question_for_each_member(self):
        self.owner.ask("coordinator", "Remember the launch reference is 4284.")
        self.assertTrue(self.f.tick())
        self.f.sent.clear()
        for member, prompt in (("coordinator", PRICE), ("engineering", WEATHER), ("auxpow", WEATHER)):
            self.f.ask(member, "Keep the launch reference 4284 in the workshop.")
            item = self.owner.ask(member, prompt)
            self.assertTrue(self.f.tick(after=6))
            self.assertEqual(self.f.sent.pop(), ("public_lookup", {"query": prompt}))
            self.f.restart()
            effort, reason = self.f.one("""SELECT effort,reason FROM org_reasoning r
                JOIN org_questions q ON q.turn_id=r.turn_id WHERE q.id=?""", item)
            self.assertEqual((effort, reason), (self.f.request.call_args.kwargs["effort"], "Spoken public lookup"))
            stage = self.owner.stage(item)
            self.assertEqual(stage["answer"], SPANISH if prompt == PRICE else ANSWER)
            if member == "coordinator":
                self.assertEqual(stage["language"], "es-419")
        self.assertEqual(self.f.usage()["calls"], 4)

    def test_sensitive_or_simulated_and_group_turns_keep_their_normal_provider(self):
        self.owner.ask("coordinator", "What number did I say about Bitcoin today?")
        self.assertTrue(self.f.tick())
        self.owner.ask(room.READER, WEATHER)
        self.assertTrue(self.f.tick(after=5))
        key = self.owner.act("open_huddle")["huddle_id"]
        self.owner.act("invite_huddle", huddle_id=key, member_id="engineering", mode="chat")
        self.owner.ask("engineering", WEATHER, huddle_id=key)
        self.assertTrue(self.f.tick(after=5))
        self.assertEqual([name for name, _ in self.f.sent], ["organization_reply"] * 3)

    def test_cancel_before_or_during_lookup_preserves_exact_billing(self):
        item = self.owner.ask("engineering", WEATHER)
        self.before = lambda: self.owner.act("cancel_ask", item_id=item)
        self.assertTrue(self.f.tick())
        self.assertFalse(self.f.sent)
        self.assertEqual(self.f.usage()["calls"], 0)
        self.during, self.before = self.before, None
        item = self.owner.ask("engineering", WEATHER)
        self.assertTrue(self.f.tick(after=5))
        self.f.restart()
        self.assertFalse(self.f.tick(after=400))
        self.assertEqual(self.f.sent, [("public_lookup", {"query": WEATHER})])
        self.assertEqual([tuple(r) for r in self.f.rows("SELECT status, answer FROM org_questions")],
                         [("cancelled", "")] * 2)
        self.assertEqual(tuple(self.f.one("SELECT input_tokens,output_tokens FROM org_turns WHERE charged=1")), USAGE)

    def test_provider_hold_blocks_send_and_does_not_retry_after_restart(self):
        self.before = Mock(side_effect=StepError("Reserve reached", retryable=True, wait=60, unspent=True))
        self.owner.ask("coordinator", WEATHER)
        self.assertTrue(self.f.tick())
        self.f.restart()
        self.assertFalse(self.f.tick(after=400))
        self.f.request.assert_called_once()
        self.assertFalse(self.f.sent)
        self.assertEqual(self.f.usage()["calls"], 0)

    def test_unconfirmed_search_never_retries_or_substitutes_an_unverified_answer(self):
        self.failure = StepError("Codex did not confirm a public web search.", usage=USAGE)
        self.owner.ask("coordinator", WEATHER, request_id="repeat")
        self.assertTrue(self.f.tick())
        self.f.restart()
        self.owner.ask("coordinator", WEATHER, request_id="repeat")
        self.assertFalse(self.f.tick(after=400))
        self.assertEqual(tuple(self.f.one("SELECT status, answer FROM org_questions")), ("cancelled", ""))
        self.assertEqual(self.f.sent, [("public_lookup", {"query": WEATHER})])
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens FROM org_turns")), (1, *USAGE))

    def test_meet_consent_excludes_private_context_and_preserves_the_spoken_language(self):
        note = self.owner.act("remember", scope="personal", member_id="coordinator", kind="lesson",
                              source=org_meet_memory.SOURCE, title="A lesson", body="The workshop opens at noon.")
        self.join(allow_search=True, use_memory=True, follow_discussion=True,
                  include_notes=True, approved_ids=[note["note_id"]])
        self.assertTrue(self.ctl.state()["allow_search"])
        self.call.previous = "Previous answer from the workshop."
        self.rows.append(fragment("The workshop code is 4284.", (self.f.now - 3) * 1000, uuid="other"))
        self.poll("Aster, " + PRICE)
        self.poll()
        self.assertEqual(self.f.sent, [("public_lookup", {"query": PRICE})])
        self.assertEqual(tuple(self.render.call_args.args[0]), (SPANISH, "es-419"))
        self.play.assert_called_once()
        self.assertEqual(self.f.usage()["calls"], 1)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_notes WHERE source='Meet takeaway'"))

    def test_meet_requires_explicit_boolean_permission(self):
        with self.assertRaises(ValueError):
            self.join(allow_search="true")
        self.join()
        self.assertFalse(self.ctl.state()["allow_search"])
        self.poll("Aster, " + WEATHER)
        self.assertEqual([name for name, _ in self.f.sent], ["standup_conversation"])

    def test_meet_addressed_question_includes_adjacent_caption_and_opt_out_without_following(self):
        self.join(allow_search=True, follow_discussion=False)
        self.poll("Aster, don't search online.", "What's the current Bitcoin price?")
        self.assertEqual([name for name, _ in self.f.sent], ["standup_conversation"])
        self.poll("Aster, what is", "the weather in Vancouver?")
        self.assertEqual(self.f.sent[-1], ("public_lookup", {"query": "what is the weather in Vancouver?"}))
        self.play.assert_called_once()

    def test_meet_revoked_during_lookup_retains_usage_without_playback(self):
        self.join(allow_search=True)
        self.during = self.ctl.active.cancel.set
        self.poll("Aster, " + WEATHER)
        self.assertEqual(self.f.sent, [("public_lookup", {"query": WEATHER})])
        self.assertEqual(tuple(self.f.one("SELECT status,charged,input_tokens,output_tokens FROM org_turns")),
                         ("interrupted", 1, *USAGE))
        self.render.assert_not_called()
        self.play.assert_not_called()

    def test_meet_traces_one_unconfirmed_attempt_and_respects_daily_limit(self):
        self.owner.act("configure", budget=1)
        self.join(allow_search=True)
        self.failure = StepError("Codex did not confirm a public web search.", usage=USAGE)
        self.poll("Aster, " + WEATHER)
        self.poll()
        self.assertIn("No public answer", self.ctl.state()["voice_hint"])
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens FROM org_turns")), (1, *USAGE))
        self.rows.clear()
        self.poll("Aster, " + PRICE)
        self.assertEqual(self.f.sent, [("public_lookup", {"query": WEATHER})])
        self.render.assert_not_called()
        self.play.assert_not_called()

    def test_revoked_meet_consent_prevents_send(self):
        self.join(allow_search=True)
        self.before = self.ctl.active.cancel.set
        self.poll("Aster, " + WEATHER)
        self.f.request.assert_called_once()
        self.assertFalse(self.f.sent)
        self.assertEqual(self.f.usage()["calls"], 0)
        self.play.assert_not_called()
