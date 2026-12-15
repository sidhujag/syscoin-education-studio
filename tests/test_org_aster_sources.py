"""Synthetic owner messages and Standup statements. No connector or inference."""

from unittest import TestCase

from studio import org_aster_context as recall
from tests import test_org_aster_context as fixture


class PersonalSources(TestCase):
    def setUp(self):
        f = fixture.PersonalHistory()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.dm, self.room, self.get = f.dm, f.question, f.get

    def test_studio_messages_can_mean_either_channel(self):
        self.dm("The number is 6873.", fixture.NOW-90)
        self.room("Please remember that the new number is 1295.")
        for question in (
            "Astra what was the number I gave you in Studio messages",
            "Can you see my Studio messages and what was the number I gave you?",
            "Esther what number did I send you in Studio",
            "What number did I give you in the Studio chat?",
            "What was the number I told you a few minutes ago?",
            "What was the last code I gave you", "What code did I give you",
            "Astor can you remember the code", "Where did you get that number?",
            "Where did the number come from?", "¿Qué número te di en los mensajes de Studio?",
            "¿Recuerdas el último código que te envié?", "¿De dónde sacaste ese número?",
        ):
            with self.subTest(question=question):
                self.assertTrue(recall.reference_request(question))
                self.assertEqual(recall.reference_topics(question), set())
                self.assertEqual(self.get(question), [dict(at=fixture.NOW-30, via="private Standup",
                    text="Please remember that the new number is 1295.")])
        self.dm("The number is 6597.")
        self.assertEqual(self.get("What number did I give you in Studio messages?")[0]["via"], "Studio")

    def test_named_source_never_substitutes_other_channel(self):
        self.dm("The demo code is 4743.")
        self.assertEqual(self.get("What was the demo number from private Standup?"), [])
        self.room("The demo number is 1572.", fixture.NOW-10)
        for query in ("What demo number did I send you in a direct message?",
                      "What demo number did I give you in our DMs?",
                      "¿Qué número de la demo te di en un mensaje directo?"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query)[0]["text"], "The demo code is 4743.")
        self.dm("The demo code is 2711.", fixture.NOW-2)
        for query in ("What demo number did I give you in private Standup?",
                      "¿Qué número de la demo te di en Standup privado?"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query)[0]["text"], "The demo number is 1572.")
        self.assertEqual(self.get("Where did you get the number 4743?")[0]["text"], "The demo code is 4743.")
        self.assertEqual(self.get("Where did you get the demo number 9107?"), [])

    def test_reference_needs_a_value_and_must_match_the_subject(self):
        self.dm("The demo reference is 3905.", fixture.NOW-90)
        self.dm("The courier ticket number is 3690.", fixture.NOW-50)
        self.room("Remember the demo number I gave you", answer="It was 1490.")
        self.dm("The demo number is not 1490.")
        self.dm("Did I tell you the demo number was 6679?", fixture.NOW-6)
        self.assertEqual(self.get("What was my demo number?")[0]["text"], "The demo reference is 3905.")
        self.assertEqual(self.get("What was my courier number?")[0]["text"], "The courier ticket number is 3690.")
        self.assertEqual(self.get("What was the rehearsal number?"), [])

    def test_short_correction_inherits_only_the_nearby_owner_subject(self):
        self.dm("The demo number is 8369.", fixture.NOW-90)
        self.dm("Correction. Use 4152 instead.", fixture.NOW-30)
        self.dm("The courier ticket is 1234.", fixture.NOW-25)
        self.dm("Quise decir 6528.", fixture.NOW-20)
        self.assertEqual(self.get("What demo number did I give you?")[0]["text"], "Correction. Use 4152 instead.")
        self.assertEqual(self.get("What was the courier number?")[0]["text"], "Quise decir 6528.")
        self.assertEqual(self.get("Where did you get the demo number 8369?")[0]["text"], "The demo number is 8369.")
        self.assertFalse(recall.shareable("Use 4152 instead."))

    def test_unrelated_private_or_delayed_followups_cannot_supply_an_answer(self):
        self.dm("The demo number is 6839.", fixture.NOW-600)
        self.dm("Actually 1734.", fixture.NOW-60)
        self.dm("The demo number is 5512.", fixture.NOW-50)
        self.room("Correction. Use 4162 instead.", fixture.NOW-49)
        self.dm("My password is changing.", fixture.NOW-48)
        self.dm("1928", fixture.NOW-47)
        self.dm("Remember the demo number.", fixture.NOW-46)
        self.dm("Confidential. Use 5124 instead.", fixture.NOW-45)
        self.dm("The demo number is 3341. Do not share.", fixture.NOW-44)
        self.dm("The demo number is 5512.", fixture.NOW-43)
        self.dm("x"*300, fixture.NOW-42)
        self.dm("Actually 8831.", fixture.NOW-41)
        self.assertEqual(self.get("What demo number did I give you?")[0]["text"], "The demo number is 5512.")
        self.assertEqual(self.get("What number did I give you in private Standup?"), [])

    def test_remember_and_spoken_digit_phrases(self):
        for i, text in enumerate(("Remember 5982.", "Aster, please remember this 1376.",
                                  "I want you to remember 8420 for later.",
                                  "The number is four one nine six.", "Recuerda que el número es tres dos uno.")):
            with self.subTest(statement=text):
                self.room(text, fixture.NOW-30+i)
                self.assertEqual(self.get("What code did I give you")[0]["text"], text)

    def test_same_second_across_channels_retains_both_sources(self):
        self.dm("The number is 2917.", fixture.NOW-10)
        self.dm("The number is 7319.", fixture.NOW-10)
        self.room("The number is 6137.", fixture.NOW-10)
        choices = self.get("What number did I give you in Studio?")
        self.assertEqual({i["via"]:i["text"] for i in choices},
                         {"Studio":"The number is 7319.", "private Standup":"The number is 6137."})

    def test_no_reference_lookup_for_capabilities_programming_or_sensitive_queries(self):
        self.dm("The code is 9690.")
        self.room("I can see messages.")
        for question in ("Can you see my Studio messages?", "Can you remember a number?",
                         "What code did you review?", "Review the source code.", "What number of calls?",
                         "What is the block number?", "Generate a random number", "What is the number plus 5?",
                         "¿Cuál es el número de los artículos?", "What was my verification code?",
                         "What is my mobile number?", "Where did you get my private code?",
                         "What's the number of posts I sent?", "Where did you get that?"):
            with self.subTest(question=question):
                self.assertFalse(recall.reference_request(question))
                self.assertEqual(self.get(question), [])

    def test_open_topics_and_recent_owner_statement_in_either_direction(self):
        self.dm("We chose Cedar for the project name.", fixture.NOW-85)
        self.room("I prefer green tea after lunch.", fixture.NOW-40)
        self.room("What did I tell you in Studio?", fixture.NOW-39, answer="I think it was coffee.")
        self.dm("Thanks.", fixture.NOW-38)
        self.dm("This is confidential. We renamed the project.", fixture.NOW-37)
        self.room("What else do you know?", fixture.NOW-36, answer="A different project name.")
        for query in ("What did I tell you in Studio?", "What was the last thing I told you in Studio messages?",
                      "What did I say in private Standup?", "What did I tell you in Studio about tea?",
                      "What do I prefer after lunch?", "¿Qué fue lo último que te dije en Studio?"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query), [dict(at=fixture.NOW-40, via="private Standup",
                                 text="I prefer green tea after lunch.")])
        for query in ("What did I tell you in Studio about the project?",
                      "What did I say about the project name?", "What was my last direct message?",
                      "What did I tell you in my DM?", "¿Qué te dije sobre el proyecto?"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query), [dict(at=fixture.NOW-85, via="Studio",
                                 text="We chose Cedar for the project name.")])
        self.dm("We reserved two seats for the solstice.", fixture.NOW-5)
        self.assertEqual(self.get("What did I tell you in Studio?")[0]["text"],
                         "We reserved two seats for the solstice.")
        self.assertEqual(self.get("What did I tell you in Studio about the thistle?"), [])
        self.assertEqual(self.get("Can you read my messages in Studio?"), [])
        self.assertEqual(self.get("What did I tell you in confidence?"), [])

    def test_topic_overlap_then_newest_and_no_unrelated_generic_fallback(self):
        self.dm("We chose the north veranda for the solstice.", fixture.NOW-40)
        self.dm("We chose the east veranda for the solstice.", fixture.NOW-30)
        self.dm("We moved the chairs to the veranda.", fixture.NOW-20)
        self.dm("The foyer is closed.", fixture.NOW-10)
        hits = self.get("What did I tell you in Studio messages about the solstice veranda?")
        self.assertEqual([hit["at"] for hit in hits], [fixture.NOW-30,fixture.NOW-40,fixture.NOW-20])
        self.assertEqual(self.get("What did I say about the courtyard?"), [])
