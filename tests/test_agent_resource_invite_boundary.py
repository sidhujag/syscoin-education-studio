"""Only an explicitly supplied exact ASCII recipient authorizes an owner invite."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_inference, agent_memory_mail, agent_models, agent_resource_turn, agent_shared, client_invites
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_owner_unified as owner

ROUTE = owner.ROUTE


ADDRESS = "Case@kiosk.example.invalid"


class RecipientBoundary(TestCase):
    def decision(self, text, allowed):
        f = setup_fixture(self,owner.OwnerUnified())
        # Use the actual signed owner message and actual local model receipt.
        f.question = f.msg["body"] = text
        f.rows[-1]["text"] = text
        request = f.begin_tool("resources")
        key = request.split(":",1)[1]
        operation_request = "mail-tool:"+key
        entry = dict(kind="email",method="invite",key="fixture-email",
                     description="Send one invitation.")
        args = dict(email=ADDRESS,note="Review the build.")

        def current(db,destination=None):
            selected = agent_inference.choose(db,f.agent.actor,objective="owner-calibration",route=ROUTE,
                    context="private",match_structure=True)
            return (selected["available"] and selected["structured"] and destination in (None,ROUTE)
                    and agent_memory_mail.current(db,request))

        def verify():
            with f.agent.store() as db:
                self.assertTrue(agent_memory_mail.current(db,request))

        def choose(route,prompt,**kw):
            self.assertEqual(route,ROUTE)
            self.assertEqual(json.loads(prompt)["message"],text)
            return agent_models.NativeTurn("",dict(id="fixture-invite",name="use_resource",
                arguments=dict(choice=entry["key"],purpose="Review the build.",arguments_json=json.dumps(args)))),(30,10)

        f.model.side_effect=choose
        # No invitation or external dispatch is ever performed.
        send = Mock(side_effect=AssertionError("No resource transport"))
        with patch.object(agent_shared,"menu",return_value=[entry]), \
                patch.object(agent_shared,"use",return_value=dict(state="queued")) as use:
            for attempt in range(2):
                result = agent_resource_turn.advance(f.agent,send,dict(subject="Invitation",message=text,page={}),
                    dict(route=ROUTE,effort="low"),dict(objective="owner-calibration"),operation_request,
                    current=current,verify=verify,answer=lambda x:x,frame=agent_memory_mail.resume(f.agent,f.msg,request))
                self.assertEqual(result["state"],"waiting" if allowed else "held")
                with f.agent.store() as db:
                    receipt=agent_inference.receipt(db,f.agent.actor,operation_request)
                self.assertEqual(receipt["state"],"completed")
                self.assertEqual(receipt["proposal"]["arguments"],args)
                self.assertEqual(use.call_count,attempt+1 if allowed else 0)
            if allowed:
                first, second = use.call_args_list
                self.assertEqual(first.args[5],second.args[5])
                self.assertEqual(first.args[4],args)
                self.assertTrue(first.kwargs["owner"])
        self.assertEqual(f.model.call_count,2)
        send.assert_not_called()
        self.assertFalse(f.delivered)

    def test_exact_recipient_not_unicode_alias_or_partial_token(self):
        self.assertEqual(client_invites.normalize(ADDRESS),ADDRESS)
        for text, allowed in (
                ("Invite "+ADDRESS+".",True),
                ("Invite <Case@KIOSK.EXAMPLE.INVALID>.",True),
                ("Invite ("+ADDRESS+"), please.",True),
                ("Invite "+ADDRESS.lower()+".",False),
                ("Invite "+ADDRESS+".example.",False),
                ("Invite "+ADDRESS+"\u0301.",False),
                ("Invite e\u0301"+ADDRESS+".",False),
                ("Invite "+ADDRESS+"\u20dd.",False),
                ("Invite Case@\u212aiosk.example.invalid.",False),
                ("Invite Case@kio\u017fk.example.invalid.",False),
                ("Invite Case@kiosk.example.\u0131nvalid.",False),
                ("Invite Case@kiosk.example.\u0130nvalid.",False),
                ("Not "+ADDRESS+"\u0301; invite "+ADDRESS+".",True),
        ):
            with self.subTest(text=text):
                self.decision(text,allowed)
