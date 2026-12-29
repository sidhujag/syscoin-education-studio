"""Signed call context when unrelated traffic separates visible events."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_call_memory, agent_context, agent_messages
from tests import test_live_context_private as fixture


class SparseContext(TestCase):
    def setUp(self):
        fixture.Context.setUp(self)
        self.room=self.f.room()
        self.f.post(self.room,"The workshop is on the calendar.")
        self.group=self.f.post(self.room,"Move the workshop to Monday.")
        for i in range(27):
            self.f.act("message",member_id="coordinator",body=f"Another member's schedule {i}.")
        latest=self.f.dm("Please confirm the workshop.")
        self.assertGreater(latest-self.group,20)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")

    def read(self,seen,*,lose_older=False):
        pages=[]
        def send(request):
            reply=self.f.team.exchange(request)
            if request["action"]=="events":
                pages.append(request["data"])
                if lose_older and request["data"]["after"]<self.group:
                    raise OSError("Lost signed group page")
            return reply
        with patch.object(agent_arrival,"https",return_value=send):
            text=agent_call_memory.live_context(self.grant,seen=seen)
        self.assertLessEqual(len(pages),3)  # One replay and at most two rechecks.
        self.assertNotIn("Another member's schedule",text)
        return text

    def test_sparse_current_group_and_dm_are_both_reopened(self):
        seen={}
        text=self.read(seen)
        self.assertIn("The workshop is on the calendar.",text)
        self.assertIn("Move the workshop to Monday.",text)
        self.assertIn("Please confirm the workshop.",text)
        self.assertNotIn(agent_context.HISTORY_HINT,text)
        self.assertEqual(len(seen),3)
        self.assertEqual(self.read(seen),"")

    def test_lost_sparse_page_marks_partial_input_then_recovers_without_repeating_dm(self):
        seen=agent_call_memory.ContextPins()
        partial=self.read(seen,lose_older=True)
        self.assertIn("Please confirm the workshop.",partial)
        self.assertNotIn("Monday",partial)
        self.assertIn(agent_context.HISTORY_HINT,partial)
        self.assertEqual(len(seen),1)
        recovered=self.read(seen)
        self.assertIn("Move the workshop to Monday.",recovered)
        self.assertNotIn("Please confirm the workshop.",recovered)
        self.assertNotIn(agent_context.HISTORY_HINT,recovered)

        self.f.act("remove_group",members=[self.f.actor],group_id=self.room,revision=1)
        self.assertEqual(self.read(seen,lose_older=True),"")
        self.assertTrue(seen.incomplete)
        self.assertNotIn("withdrawn",seen.values())
        notice=self.read(seen)
        self.assertIn("corrected or withdrawn",notice)
        self.assertNotIn("Monday",notice)
        self.assertEqual(self.read(seen),"")
