"""The real signed event stream is the only source of shared text in a call."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival
from tests import test_live_recall_sources as calls


class VoiceWindow(TestCase):
    def exercise(self, channel):
        session=calls.RemoteConsent()
        self.addCleanup(session.doCleanups)
        grant,send,_=session.fixture(channel)
        def ask(body,**fields):
            return session.action("message",member_id="coordinator",body=body,**fields)["event_id"]
        with patch.object(agent_arrival,"https",return_value=send):
            self.assertTrue(grant.observer_current())
            seen={}
            initial=grant.live_context("",seen)
            self.assertIn("Group source with remote voice authority.",initial)
            self.assertIn('"audience":"group"',initial)
            first=ask("First draft uses Juniper.")
            notes=[f"Check the release number {i}." for i in range(11)]
            for text in notes:
                ask(text)
            ask("Choose Cedar instead.",reply_to=first)
            # A reply after a burst stays current. Older signed records
            # continue through the ordinary window, without a call queue.
            context=grant.live_context("",seen)
            self.assertIn("Choose Cedar instead.",context)
            self.assertIn('"audience":"direct"',context)
            context+=grant.live_context("",seen)
            for line in ["First draft uses Juniper.",*notes,"Choose Cedar instead."]:
                self.assertEqual(context.count(line),1,line)
            self.assertFalse(grant.live_context("",seen))
            self.assertNotIn("Choose Cedar instead.",str(session.requests))
            session.withdraw_voice(grant,send)
            ask("Another change after the visit.")
            self.assertFalse(grant.live_context("",seen))

    def test_studio_call(self):
        self.exercise("Studio call")

    def test_meet(self):
        self.exercise("Meet")
