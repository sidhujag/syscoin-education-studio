"""Identical raw recall exposures share checks only at one renderer boundary."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_live_sdk, agent_messages, agent_observation_turn as attention
from tests import test_live_recall_sources as fixture


class RecallBatch(TestCase):
    def setUp(self):
        fixture.RecallSources.setUp(self)

    def relay(self):
        return agent_live_sdk._Relay(self.grant, None, None, set(), "fixture", worker=object())

    def capture(self, relay, call, *, ids=(), query=""):
        raw=self.grant.local_recall(json.dumps(dict(query=query,cursor="",open=list(ids))))
        value=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
        self.assertTrue(value["items"])
        relay.remember_recall(call,value,raw)
        return value

    def test_identical_pages_share_only_one_boundary(self):
        _,_,key,_=fixture.RecallSources.shared(self)
        relay=self.relay()
        calls={f"r{i}" for i in range(24)}
        for call in sorted(calls):
            self.capture(relay,call,ids=[key])
        self.assertNotIn("Original private group source.",str(relay.recall_results))
        self.signed.clear()
        with patch.object(self.grant,"observer_current",return_value=True) as observer:
            self.assertEqual(relay.current_tool_results(calls),calls)
            self.assertEqual([p["action"] for p in self.signed],["events","events"])
            observer.assert_called_once()
            self.assertEqual(relay.current_tool_results(calls),calls)
            self.assertEqual([p["action"] for p in self.signed],["events"]*4)
            self.assertEqual(observer.call_count,2)
        self.agent.consume_observations([key],retain=False)
        self.assertEqual(relay.current_tool_results(calls),set())

    def test_distinct_ordered_pages_share_voice_check_and_recheck_all_sources(self):
        room,_,key,other=fixture.RecallSources.shared(self)
        relay=self.relay()
        self.capture(relay,"first",ids=[key])
        self.capture(relay,"later",ids=[other])
        self.capture(relay,"both",ids=[key,other])
        self.signed.clear()
        def revoke():
            self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
            return True
        # Revoke the first group after all initial reads. No subsequent
        # observer may reintroduce a race between independently checked pages.
        with patch.object(self.grant,"observer_current",side_effect=revoke) as observer:
            self.assertEqual(relay.current_tool_results({"first","later","both"}),{"later"})
            observer.assert_called_once()
        self.assertIn("Original private group source.",str(self.agent.history("Original private")))
        # Retaining another still-current private-only source never needs
        # the signed shared-audience or observer round trips.
        note=self.agent.remember("Independent local-only notebook.")
        self.capture(relay,"local",ids=[note])
        self.signed.clear()
        with patch.object(self.grant,"observer_current",side_effect=AssertionError("No shared source")):
            self.assertEqual(relay.current_tool_results({"local"}),{"local"})
        self.assertEqual(self.signed,[])

    def test_distinct_excerpts_of_same_source_do_not_share_projection(self):
        room=self.f.room()
        event=self.f.post(room,"Birch begins. "+"Neutral material. "*63+"Cedar concludes.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        with self.agent.store() as db:
            key=next(i["id"] for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==event)
        relay=self.relay()
        first=self.capture(relay,"first",query="Birch")
        second=self.capture(relay,"last",query="Cedar")
        self.assertEqual([i["id"] for i in first["items"]],[key])
        self.assertEqual([i["id"] for i in second["items"]],[key])
        self.assertNotEqual(first,second)
        self.assertEqual(relay.recall_results["first"][:3],relay.recall_results["last"][:3])
        self.signed.clear()
        with patch.object(self.grant,"observer_current",return_value=True) as observer:
            self.assertEqual(relay.current_tool_results({"first","last"}),{"first","last"})
            self.assertEqual([p["action"] for p in self.signed],["events"]*4)
            observer.assert_called_once()
