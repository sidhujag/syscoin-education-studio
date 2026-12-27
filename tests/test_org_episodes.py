"""Current source scope and explicit topic lenses (no hosted private recall)."""
from unittest import TestCase
from studio import org_episodes


class SourceLenses(TestCase):
    def test_current_scope_is_explicit(self):
        for text, expected in (
            ("What did we say in the last Meet?", "previous"),
            ("What did we discuss in the Studio inbox?", "studio"),
            ("What did we agree on?", ""),
            ("What did the team room decide?", "studio"),
        ):
            with self.subTest(text=text):
                self.assertEqual(org_episodes.scope(text),expected)

    def test_explicit_subject_precedes_previous_question(self):
        self.assertEqual(org_episodes.lookup("Where is the picnic?", "What is on the mural?"),
                         "Where is the picnic?")
        self.assertEqual(org_episodes.lookup("How do you know?", "Where is the picnic?"),
                         "Where is the picnic?")
        self.assertIn("picnic",org_episodes._topics("Where is the picnic?"))
        self.assertNotIn("where",org_episodes._topics("Where is the picnic?"))
