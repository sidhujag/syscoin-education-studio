"""Natural model choices use the existing signed own Meet operation."""
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_inference, agent_local, agent_messages, agent_models, agent_studio_turn
from studio.agent import Agent
from tests import test_voluntary_meet
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions

ROUTE="llama:private-meet-choice"


def labelled(packet, kind):
    if isinstance(packet,dict):
        if packet.get("coordination",{}).get("type")==kind:
            yield packet
        for value in packet.values():
            yield from labelled(value,kind)
    elif isinstance(packet,list):
        for value in packet:
            yield from labelled(value,kind)


class NaturalMeetChoice(TestCase):
    def setUp(self):
        from tests.test_peer_placement import Placement
        # Pin the synthetic connection before signing the original placement.
        self.enterContext(patch.object(Placement.exchange,"studio_origin","https://studio.example.org",create=True))
        self.fixture=f=test_voluntary_meet.VoluntaryMeet()
        setup_fixture(self,f)
        self.agent=f.agent
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=12,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=6,budget_micros=0,
            observation_sources=["studio_chat"]))
        transport=f.f.team.exchange
        self.wire=self.enterContext(patch.object(agent_studio_turn,"transport",return_value=transport))
        self.enterContext(patch.object(agent_arrival,"https",return_value=transport))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))

    def step(self,goal,decision=None):
        if decision is not None:
            self.model.side_effect=decision
        return Agent(self.agent.path).run(goal=goal,steps=1)

    def test_working_invitation_then_later_natural_own_join(self):
        f=self.fixture; clock=f.f
        upcoming=replace(f.invite,start=clock.now+20,end=clock.now+900)
        goal=self.agent.goal("Finish the current private work")
        # Starting a calendar occurrence never interrupts this existing work.
        clock.now=upcoming.start
        self.assertFalse(f.sync({f.actor:upcoming}))
        started,=f.observations()
        self.assertEqual(started["coordination"]["type"],"meet.started")
        ref=started["coordination"]["object"].removeprefix("meet:")
        self.assertEqual(agent_messages.catch_up(self.agent,clock.team.exchange),"caught_up")
        self.assertEqual(f.call("my_visit")["meet"]["state"],"offered")
        def working(route,prompt,**kw):
            packet=json.loads(prompt)
            rows=list(labelled(packet,"meet.started"))
            self.assertTrue(any(row.get("source")=="studio_chat" and row.get("audience")=="direct" for row in rows),rows)
            self.assertIn(ref,str(rows))
            from studio.agent_context import SELF_GUIDANCE
            self.assertIn(SELF_GUIDANCE,kw["instructions"])
            # Model decides to finish current objective without an attendance effect.
            return agent_models.NativeTurn("I will finish this work first."),(30,8)
        self.assertEqual(self.step(goal,working)["state"],"completed")
        with f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
        self.assertEqual(f.call("my_visit")["meet"]["state"],"offered")
        later=self.agent.goal("Continue with the next useful private operation")
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            rows=list(labelled(packet,"meet.started"))
            self.assertTrue(any(row.get("source")=="studio_chat" and row.get("audience")=="direct" for row in rows),rows)
            self.assertIn(ref,str(rows))
            key,= [key for key,value in packet["methods"].items() if value["name"]=="attend"]
            self.assertIn("work_tool",actual_functions(kw))
            return json.dumps(dict(action=key,text=dict(reference=ref,intent="join"),next="keep")),(30,8)
        self.assertEqual(self.step(later,choose)["state"],"ready")
        # Original effect commits, but this worker loses its acknowledgement.
        sent=clock.team.sent
        def lost(packet):
            reply=clock.team.exchange(packet)
            if packet["action"]=="apps" and packet["data"]["action"]=="call":
                raise TimeoutError("Lost original own attendance receipt")
            return reply
        lost.studio_origin=getattr(clock.team.exchange,"studio_origin",clock.service.config.origin)
        self.wire.return_value=lost
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            result=self.step(later)
        self.assertEqual((result["state"],result["retry_at"]),("ready",now+30))
        self.wire.return_value=clock.team.exchange
        before=self.model.call_count
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(self.step(later)["state"],"ready")
        self.assertEqual(self.model.call_count,before)
        actual=[p["data"] for p in sent if p["action"]=="apps" and p["data"].get("action")=="call"
                and p["data"].get("tool")=="attend"]
        self.assertEqual(len(actual),1)
        self.assertEqual(actual[0]["arguments"],{"reference":ref,"intent":"join"})
        with self.agent.store() as db:
            row=db.execute("SELECT state,plan,value FROM agent_studio_turn WHERE goal=?",(later,)).fetchone()
            self.assertEqual(row["state"],"completed")
            self.assertEqual(json.loads(row["plan"])["arguments"],{"reference":ref,"intent":"join"})
            self.assertEqual(json.loads(row["value"])["request_id"],actual[0]["request_id"])
        self.assertIn(f.actor,f.sync({f.actor:upcoming}))
        with f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
