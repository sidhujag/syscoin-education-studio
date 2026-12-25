"""Shared card validation before a model-authored reply or portal submission."""
from unittest import TestCase

from studio import client_cards


class Cards(TestCase):
    def test_private_invitation_never_becomes_card_content(self):
        invite = "join1_" + "A" * 107
        body = dict(title="Current checks", text="Ready", data={"count": 1})
        for replacement in (dict(title=invite), dict(text=invite),
                            dict(data={"items": [invite]}), dict(data={invite: "value"})):
            with self.subTest(field=next(iter(replacement))):
                with self.assertRaisesRegex(ValueError, "Keep invitations out"):
                    client_cards.read_only(dict(body, **replacement), "member", 0)
        self.assertEqual(client_cards.display(client_cards.read_only(body, "member", 0)), body)

    def test_form_values_keep_exact_non_invitation_text(self):
        field = {"type": "string", "maxLength": 200}
        client_cards._value(field, "  Ordinary technical invitation instructions.  ")
        with self.assertRaisesRegex(ValueError, "Keep invitations out"):
            client_cards._value(field, "A private reference: join1_" + "A" * 107)
