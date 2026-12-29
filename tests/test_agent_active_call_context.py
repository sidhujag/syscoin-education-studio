"""One actor's in-progress local call and ordinary signed communication turns."""
import asyncio
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_anam_account, agent_arrival_mail, agent_call_memory as calls
from studio import agent_live, agent_live_sdk, agent_models, client_live
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_anam_account import profile
from tests import test_agent_unified_experience as experience


class ActiveCallContext(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,experience.UnifiedExperience())
        self.agent=self.f.agent

    def meeting(self):
        media=profile(0)
        agent_anam_account.configure(self.agent,"renderer","test-org",value="synthetic-local-renderer-key",media=media)
        packet=dict(type="session.start",session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=self.f.live.record(channel="Meet",content=digest(packet))
        call=agent_live.reserve(self.f.team.fleet,self.f.live.cfg,record,packet=packet)
        call.dispatch()
        call.settle({"session_id":"active-meeting"},final=False)
        return call

    def test_completed_phrase_and_interrupted_draft_reach_next_dm_group_and_private_work(self):
        call=self.meeting()
        sid="active-meeting"
        call.begin_observer(sid)
        phrase="The lilac shipment will arrive Friday."
        draft="I can check the delivery time."
        async def capture():
            relay=agent_live_sdk._Relay(call,None,None,set(),sid)
            for kind,event,text in ((calls.INPUT_PARTIAL,"phrase","The lilac"),
                                    (calls.INPUT_COMPLETE,"phrase",phrase),
                                    (calls.OUTPUT_PROVIDER,"reply",draft),
                                    (calls.OUTPUT_INTERRUPTED,"reply",draft)):
                await relay._caption(dict(type=kind,event_id=event,start_ms=0,end_ms=0,delta=text))
            await relay.captions.put(None)
            await relay._remember()
        asyncio.run(capture())

        def decide(route,prompt,**kwargs):
            self.assertTrue(call.current())
            body=json.loads(prompt)
            records=[r for r in body["your_memory"]["recent_observations"] if r["source"]=="meet_calls"]
            self.assertEqual([r["text"] for r in records],[phrase,draft])
            received,spoken=records
            self.assertEqual((received["audience"],received["direction"],received["speech"]),
                             ("meeting","incoming","complete"))
            self.assertEqual((spoken["direction"],spoken["speech"],spoken["delivery"]),
                             ("outgoing","playback_unconfirmed","interrupted"))
            self.assertNotIn(call.ticket,prompt)
            self.assertNotIn(sid,prompt)
            result=dict(action="answer",text="I will review it.")
            if "next" in kwargs["schema"]["properties"]:
                result["next"]="keep"
            return json.dumps(result),(40,12)

        with patch.object(agent_models,"complete",side_effect=decide) as model:
            self.f.owner("message",member_id="coordinator",body="Can you review the receipt?")
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True),"completed")
            room=self.f.owner("create_group",title="Logistics",members=["coordinator"])["group_id"]
            self.f.owner("group_message",group_id=room,revision=1,body=f"@{self.agent.name} Can you review the order?")
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True),"completed")
            goal=self.agent.goal("Review the order.",loop=dict(route=experience.ROUTE,effort="low",steps=2,budget_micros=0))
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            self.assertEqual(model.call_count,3)
        self.assertFalse(any(s in str(self.f.team.sent) for s in (phrase,draft,sid)))
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
