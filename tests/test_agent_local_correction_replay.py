"""Signed correction replay preserves archival text and invalidates old local pins."""
from unittest import TestCase
from studio import agent_messages,agent_observation_turn as attention,agent_store
from tests.borrowed_fixture import setup_fixture
from tests import test_reference_events as fixture


class LocalCorrection(TestCase):
    def setUp(self):
        self.f=fixture.LocalObservations()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.scope=None

    def correction(self,original):
        return self.f.act("message",member_id=self.f.actor,body="Use Cherry instead.",supersedes=original)["event_id"]

    def row(self,key):
        return next(i for i in agent_messages.observations(self.agent,pending=False)["items"] if i["id"]==key)

    def test_signed_later_amendment_invalidates_retained_original_pin(self):
        original=self.f.dm("Use Magnolia.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        with self.agent.store() as db:
            page,=attention._pages(db,self.agent,{"observation_sources":["studio_chat"]})
            pin=attention.pin(page)
            origins={agent_store.digest(pin):pin}
        self.agent.consume_observations([pin["items"][0]["id"]],retain=True)
        with self.agent.store() as db:
            self.assertTrue(attention.origins_current(db,origins,retained=True))
        changed=self.correction(original)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(changed)["supersedes"],original)
        self.assertEqual(self.row(original)["text"],"Use Magnolia.")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        with self.agent.store() as db:
            self.assertFalse(attention.origins_current(db,origins,retained=True))

    def test_out_of_order_inbox_amendment_before_original_then_discard(self):
        original=self.f.dm("Use Magnolia.")
        stale=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertNotIn("superseded_by",stale["events"][0])
        changed=self.correction(original)
        # Current actionable inbox contains only the amendment. Its explicit
        # discard must not erase the receipt that marks the older raw copy.
        inbox=agent_messages.poll(self.agent,self.f.team.exchange,observe=True)
        self.assertEqual([m["id"] for m in inbox["result"]["messages"]],[changed])
        with self.agent.store() as db:
            page,=attention._pages(db,self.agent,{"observation_sources":["studio_chat"]})
            qualified=page["items"][0]["id"]
            self.assertEqual(page["items"][0]["source_id"],changed)
        self.agent.consume_observations([qualified],retain=False)
        with self.agent.store(write=True) as db:
            # Verified earlier response can arrive after the newer inbox.
            agent_messages._store_observations(db,agent_messages._scope(db),stale["events"],replay=True)
            agent_messages._acknowledge_events(db,stale["cursor"])
        self.assertEqual(self.row(original)["superseded_by"],changed)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(original)["text"],"Use Magnolia.")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        self.assertFalse(any(r["id"]==changed for r in agent_messages.observations(self.agent,pending=False)["items"]))

    def test_signed_opaque_marker_never_resurrects_known_replacement_id(self):
        from studio import org_personal
        original=self.f.dm("Use Magnolia.")
        changed=self.correction(original)
        stale=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        with self.f.team.db() as db:
            org_personal.isolate(db,changed,{})
        current=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertTrue(current["events"][0]["superseded"])
        self.assertNotIn("superseded_by",current["events"][0])
        with self.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            agent_messages._store_observations(db,scope,current["events"],replay=True)
            agent_messages._store_observations(db,scope,stale["events"],replay=True)
        item=self.row(original)
        self.assertTrue(item["superseded"])
        self.assertNotIn("superseded_by",item)
        self.assertEqual(item["text"],"Use Magnolia.")
