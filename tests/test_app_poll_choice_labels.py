"""Exact raw labels from the live poll projection, without a workspace or provider."""
from unittest import TestCase

from studio import org_app_chat as chat


class PollChoiceLabels(TestCase):
    def test_raw_distinct_poll_labels_preserve_exact_order(self):
        for labels in (["Approve now", "Approve  now", "Ordinary"],
                       ["Café", "Cafe\u0301", "Café · Option 1"],
                       ["\u2800", "Proceed", "Option 1"]):
            self.assertEqual(chat._choices(dict(options=labels)), labels)
