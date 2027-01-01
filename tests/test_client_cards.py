"""Shared card validation before a model-authored reply or portal submission."""
import json
from unittest import TestCase

from studio import client_cards


class Cards(TestCase):
    def test_native_card_envelope_and_nested_values_are_lossless(self):
        from studio import agent_models
        from studio.agent_mail_context import _Mail
        form = dict(type="object", properties={}, required=[], additionalProperties=False)
        action = dict(id="confirm", label="Confirm", input_schema_json=json.dumps(form))
        fields = dict(title="Review", text="", data_json='{"results":[-1,true,null]}')
        display = dict(title="Review", text="", data={"results":[-1,True,None]})
        for channel in (False, True):
            offer = _Mail({}, {}, {}, 0, 0, "", card="a"*64, channel=channel)
            args = fields if channel else dict(fields, actions=[])

            def unpack(values, validate=True):
                call = dict(id="card", name="reply_card", arguments=values)
                turn = (agent_models.native_turn("", call, offer.native_contract()) if validate
                        else agent_models.NativeTurn("", call))
                return offer.native_unpack(turn)[1]["attachment"]

            self.assertEqual(unpack(json.dumps(args)), display)
            self.assertEqual(client_cards.display(client_cards.reply_attachment(display, "me", 0)), display)
            invalid = [dict(args, data=0), dict(args, data_json='{"a":[{"v":1,"v":2}]}')]
            if channel:
                invalid.extend([dict(args, actions=[]), dict(args, actions=[action])])
            else:
                self.assertEqual(unpack(dict(args, actions=[action])),
                    dict(display, actions=[dict(id="confirm", label="Confirm", inputSchema=form)]))
                duplicate = json.dumps(form).replace('"properties": {}',
                    '"properties": {"agree":{"type":"integer","type":"boolean"}}')
                invalid.extend([fields, dict(args, actions=[dict(action, extra=True)]),
                                dict(args, actions=[dict(action, input_schema_json=duplicate)])])
                invalid.extend(dict(args, actions=value) for value in (None, False, 0, {}, [None]))
            for row in invalid:
                for validate in (True, False):
                    with self.subTest(channel=channel, row=row, validate=validate), self.assertRaises(ValueError):
                        unpack(row, validate)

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
