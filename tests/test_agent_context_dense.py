"""Bounded private context across signed Studio events and local call receipts."""
import asyncio
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_context, agent_live_sdk, agent_observation_turn as attention, agent_recall, agent_reflection
from tests import test_agent_unified_experience as experience
from tests.borrowed_fixture import setup_fixture


class DenseContext(TestCase):
    def test_oversized_captions_leave_the_next_complete_observation_available(self):
        f=setup_fixture(self,experience.UnifiedExperience())
        meeting=f.live.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"past"},final=False)
        note="Livraison reportée à jeudi."
        # Even when the text fits by itself, its source and receipt must fit too.
        words=["บันทึก"*195,"ref-"*875]
        captions=[note]+[str(i)+words[i%2] for i in range(12)]
        meeting.remember_captions("past",[dict(type="session.input_transcript.delta",
            event_id=f"part-{i}",start_ms=i*10,end_ms=i*10+9,delta=text) for i,text in enumerate(captions)])
        meeting.settle({"seconds":1},final=True)
        with f.agent.store() as db:
            rows=attention.observations(db,f.agent,["meet_calls"],limit=24)
            self.assertEqual([r["body"]["text"] for r in rows],captions[::-1])
            records,pins,partial=agent_reflection._recent(db,experience.ROUTE)
            self.assertTrue(partial)
            expected=rows[-1]
            self.assertEqual(records,(agent_context.payload(expected),))
            key=expected["id"]
            self.assertEqual(pins,{key:agent_recall.record_pin(db,key,f.agent)})

        call=f.live.reserve()
        call.dispatch()
        call.settle({"session_id":"current"},final=False)
        call.begin_observer("current")
        frames=[]
        async def append(event):
            self.assertEqual(event["type"],"session.thinking.append")
            frames.append(event["content"])
        relay=agent_live_sdk._Relay(call,SimpleNamespace(send=append),None,set(),"fixture")
        with patch.object(agent_arrival,"https",return_value=f.transport), \
             patch.object(type(call),"observer_current",return_value=True):
            asyncio.run(relay.refresh_context())
            output="".join(frames)
            asyncio.run(relay.refresh_context())
        self.assertEqual("".join(frames),output)
        self.assertIn(agent_context.HISTORY_HINT,output)
        self.assertEqual(json.loads(output[output.index("[{"):]),list(records))
        self.assertEqual(relay.context_seen,{key:expected["body_stamp"]})

    def test_fresh_agent_has_no_history_hint(self):
        f=setup_fixture(self,experience.UnifiedExperience())
        with f.agent.store() as db:
            self.assertEqual(agent_context.recent(db,f.agent,attention.SOURCES),([],False))
            self.assertIsNone(agent_reflection._recent(db,experience.ROUTE))

    def populate(self, *, callback=False):
        f=setup_fixture(self,experience.UnifiedExperience())
        self.agent=f.agent
        if callback:
            f.seed_callback()
        f.live.now+=1
        meeting=f.live.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"quiet-meeting"},final=False)
        meeting.remember_captions("quiet-meeting",[dict(type="session.input_transcript.delta",
            event_id="caption",start_ms=1,end_ms=10,delta="Attended meeting note.")])
        meeting.settle({"seconds":1},final=True)
        room=f.owner("create_group",title="Busy workshop",members=["coordinator"])["group_id"]
        events=[f.owner("group_message",group_id=room,revision=1,body=f"Group update {i}.")["event_id"]
                for i in range(32)]
        f.catch()
        return meeting.ticket,events

    def test_busy_signed_group_leaves_room_for_pending_meet_and_callback(self):
        ticket,events=self.populate(callback=True)
        sources=["studio_chat","meet_calls","studio_callbacks"]
        with self.agent.store() as db:
            # Plain history still means the newest N observations overall.
            page=attention.observations(db,self.agent,sources,limit=24)
            self.assertEqual([r["source_id"] for r in page],events[::-1][:24])
            rows,omitted=agent_context.recent(db,self.agent,sources)
            self.assertEqual(len(rows),12)
            self.assertTrue(omitted)
            self.assertEqual({r["source"] for r in rows[:3]},set(sources))
            self.assertTrue(all(r["pending"] for r in rows))
            self.assertEqual([r["source_id"] for r in rows if r["source"]=="studio_chat"],events[::-1][:10])
            records,pins,partial=agent_reflection._recent(db,experience.ROUTE)
            self.assertTrue(partial)
            self.assertEqual({r["source"] for r in records},set(sources))
            self.assertEqual(pins,{r["id"]:agent_recall.record_pin(db,r["id"],self.agent) for r in records})
            # Never expand approvals or reintroduce the current ticket.
            restricted,_=agent_context.recent(db,self.agent,sources[:2],exclude_ticket=ticket)
            self.assertEqual([r["source_id"] for r in restricted],events[::-1][:12])

    def test_superseded_page_can_hide_an_older_signed_dm(self):
        f=setup_fixture(self,experience.UnifiedExperience())
        older=f.owner("message",member_id="coordinator",body="Move the workshop to Monday.")["event_id"]
        room=f.owner("create_group",title="Workshop",members=["coordinator"])["group_id"]
        events=[f.owner("group_message",group_id=room,revision=1,body=f"Earlier schedule {i}.")["event_id"]
                for i in range(25)]
        f.catch()
        with f.agent.store(write=True) as db:
            # Change only the local eligibility markers on signed receipts.
            for event in events:
                db.execute("UPDATE arrival_observations SET payload=json_set(payload,'$.superseded_by',?) WHERE event=?",
                           (event+1,event))
            rows=attention.observations(db,f.agent,["studio_chat"],limit=24)
            self.assertEqual([r["source_id"] for r in rows],events[::-1][:24])
            self.assertTrue(all(r["body"].get("superseded") for r in rows))
            match,=attention.observations(db,f.agent,["studio_chat"],query="Monday")
            self.assertEqual(match["source_id"],older)
            self.assertEqual(agent_context.recent(db,f.agent,["studio_chat"]),([],True))
            self.assertEqual(agent_reflection._recent(db,experience.ROUTE),((),{},True))

    def test_filtered_group_markers_cannot_erase_the_only_eligible_source(self):
        _,events=self.populate()
        with self.agent.store(write=True) as db:
            # Vary only local eligibility on the signed group receipts.
            for i,event in enumerate(events):
                field,value=("superseded_by",event+1) if i%2 else ("text","password: synthetic fixture")
                db.execute("UPDATE arrival_observations SET payload=json_set(payload,?,?) WHERE event=?",
                           ("$."+field,value,event))
            sources=["studio_chat","meet_calls"]
            page=attention.observations(db,self.agent,sources,limit=24)
            self.assertEqual(sum(bool(r["body"].get("withheld")) for r in page),12)
            self.assertEqual(sum(bool(r["body"].get("superseded")) for r in page),12)
            meet,=attention.observations(db,self.agent,["meet_calls"])
            self.assertNotIn("position",attention.pin_item(meet))
            self.assertEqual(attention.open_observation(db,self.agent,attention.pin_item(meet)),meet)
            # A full chat page still leaves older history uncertain. Only
            # the eligible Meet observation can supply evidence or a pin.
            self.assertEqual(agent_context.recent(db,self.agent,sources),([meet],True))
            self.assertEqual(agent_reflection._recent(db,experience.ROUTE),
                             ((agent_context.payload(meet),),{meet["id"]:agent_recall.record_pin(db,meet["id"],self.agent)},True))
