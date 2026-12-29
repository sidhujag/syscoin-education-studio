"""Actual signed group events, source-scoped actor-owned call context."""
from unittest import TestCase
from studio import agent_call_memory, agent_inference
from tests.borrowed_fixture import setup_fixture
from tests import test_live_context_private as signed


class Context(TestCase):
    def setUp(self):
        visit=setup_fixture(self,signed.Context())
        self.f,self.agent,self.grant,self.route=visit.f,visit.agent,visit.grant,visit.route

    def test_signed_current_group_context_and_authority(self):
        room=self.f.room()
        self.f.post(room,"Group source Atlas readiness.")
        self.f.dm("Owner source Walnut decision.")
        context=agent_call_memory.live_context(self.grant,"Atlas")
        self.assertIn("Group source Atlas readiness.",context)
        self.assertIn("Owner source Walnut decision.",context) # signed ordinary actor-local stream
        self.assertIn('"audience":"group"',context)
        self.assertNotIn("Group source Atlas readiness.",str(self.f.team.sent)) # signed requests, no content
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        self.assertNotIn("Group source Atlas readiness.",agent_call_memory.live_context(self.grant,"Atlas"))
        self.f.act("add_group",members=[self.f.actor],group_id=room,revision=2)
        self.assertNotIn("Group source Atlas readiness.",agent_call_memory.live_context(self.grant,"Atlas"))
        self.f.act("group_message",group_id=room,revision=3,body="Current group source Juniper.")
        self.assertIn("Current group source Juniper.",agent_call_memory.live_context(self.grant,"Juniper"))
        self.grant.observer_current=lambda:False
        self.assertEqual(agent_call_memory.live_context(self.grant,"Juniper"),"")

    def test_revoked_personal_memory_or_route_cannot_read_private_context(self):
        room=self.f.room()
        self.f.post(room,"Group source Cedar readiness.")
        self.assertIn("Group source Cedar readiness.",agent_call_memory.live_context(self.grant,"Cedar"))
        self.agent.continuation(False)
        self.assertIn("Group source Cedar readiness.",agent_call_memory.live_context(self.grant,"Cedar"))
        self.agent.memory(enabled=False)
        self.assertEqual(agent_call_memory.live_context(self.grant,"Cedar"),"")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,self.route)
        self.assertEqual(agent_call_memory.live_context(self.grant,"Cedar"),"")
