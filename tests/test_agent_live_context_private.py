"""Actual signed group events, source-scoped actor-owned call context."""
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from studio import agent_call_memory,agent_inference,agent_arrival,agent_messages,agent_model_pool
from tests.borrowed_fixture import setup_fixture
from tests import test_reference_events as fixture, test_agent_operator_accounts as accounts
from tests.test_agent_live import TERMS


class Context(TestCase):
    def setUp(self):
        self.f=fixture.LocalObservations()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.route=accounts.MODEL
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
                          AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        grant=dict(TERMS,private=True)
        label=grant.pop("pool")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,key_env=agent_model_pool.reference(label),**grant)
        self.agent.prefer(self.route)
        self.agent.memory(enabled=True)
        self.assertFalse(self.agent.continuation()["enabled"])
        self.grant=SimpleNamespace(context="private",media=True,_agent=self.agent,
            _cfg=SimpleNamespace(live_route=self.route,origin="",voice=True),
            _record=dict(member=self.f.actor),api_key=accounts.KEYS[0],anam_account=None,
            observer_current=lambda:True,current=lambda:True)
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.f.team.exchange))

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
