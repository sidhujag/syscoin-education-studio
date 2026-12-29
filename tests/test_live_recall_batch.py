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

    def test_exact_long_memory_uses_common_cursor_through_live_grant(self):
        body="Private beginning. "+"Neutral background sentence. "*330+"Private conclusion."
        note=self.agent.remember(body)
        sibling=self.agent.remember("Private sibling.")
        args=dict(query="",cursor="",open=[note,sibling])
        pieces=[]
        relay=self.relay()
        for index in range(2):
            raw=self.grant.local_recall(json.dumps(args))
            value=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
            self.assertEqual(value,raw["result"])
            self.assertTrue(value["items"])
            relay.remember_recall(f"part{index}",value,raw)
            pieces.extend(value["items"])
            args["cursor"]=value.get("cursor","")
        self.assertFalse(args["cursor"])
        self.assertEqual("".join(row["text"] for row in pieces if row["id"]==note),body)
        self.assertEqual([row["text"] for row in pieces if row["id"]==sibling],["Private sibling."])
        self.assertEqual(relay.current_tool_results({"part0","part1"}),{"part0","part1"})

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
            self.assertEqual([p["action"] for p in self.signed],["events"])
            observer.assert_called_once()
            self.assertEqual(relay.current_tool_results(calls),calls)
            self.assertEqual([p["action"] for p in self.signed],["events"]*2)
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
        with patch.object(self.grant,"observer_current",return_value=True) as observer, \
                patch.object(self.grant,"recall_current",wraps=self.grant.recall_current) as local:
            self.assertEqual(relay.current_tool_results({"first","last"}),{"first","last"})
            self.assertEqual([p["action"] for p in self.signed],["events"])
            observer.assert_called_once()
            self.assertEqual(local.call_count,2)

    def test_sparse_distinct_sources_share_exact_signed_final_snapshot(self):
        room=self.f.room()
        first=self.f.post(room,"A sparse exact group source.")
        between=[self.f.dm(f"Separate intermediary source {i}.") for i in range(30)]
        second=self.f.dm("Later independent exact owner source.")
        hidden=self.f.act("message",member_id="coordinator",body="Not in this seat.")["event_id"]
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        with self.agent.store() as db:
            ids={i["source_id"]:i["id"] for i in attention.observations(db,self.agent,["studio_chat"],limit=128)}
        self.assertGreater(second-first,20)
        cursor=agent_messages.observations(self.agent)["acknowledged"]
        relay=self.relay()
        for call,event in (("a",first),("b",second)):
            self.capture(relay,call,ids=[ids[event]])
        # The generic exact read is not an event cursor, exposes no raw
        # additional bodies, and ignores other audiences even by exact ID.
        self.signed.clear()
        stamps=agent_messages.event_stamps(self.agent,self.f.team.exchange,[first,second,hidden])
        self.assertEqual(set(stamps),{first,second})
        self.assertEqual(set(agent_messages.event_stamps(self.agent,self.f.team.exchange,
                                                        [first,*between,second,hidden])),{first,second,*between})
        for bad in ([first,first],[0],[True],list(range(1,642))):
            with self.assertRaises(ValueError):
                agent_messages.event_stamps(self.agent,self.f.team.exchange,bad)
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],cursor)
        phase=False
        final=[]
        def observer():
            nonlocal phase
            phase=True
            return True
        def exchange(packet):
            if phase and packet["action"]=="events":
                final.append(packet["data"])
                self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
            reply=self.f.team.exchange(packet)
            if packet["action"]=="events":
                self.assertEqual(set(reply["result"]),{"stamps"})
            return reply
        from studio import agent_arrival
        with patch.object(self.grant,"observer_current",side_effect=observer), \
                patch.object(agent_arrival,"https",return_value=exchange):
            self.assertEqual(relay.current_tool_results({"a","b"}),{"b"})
        self.assertEqual(final,[{"ids":[first,second]}])
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],cursor)
        self.assertIn("A sparse exact group source.",str(self.agent.history("A sparse exact group source")))
