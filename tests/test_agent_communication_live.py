"""The shared communication effect on actual signed private and Meet visits."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_communication, agent_inference as ai, agent_iterative, agent_studio_turn
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live as fixture


class LiveCommunication(TestCase):
    def check(self,channel):
        live=setup_fixture(self,fixture.Live())
        agent=live.agent
        child=live.f.invite(live.cfg)
        live.f.place()
        live.f.sweep(live.cfg)
        recipient=wire.receipt(child)["member"]
        route="llama:communication-local"
        with agent.store(write=True) as db:
            ai.grant(db,agent.actor,route=route,private=True,payer="own",calls=12)
        agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0,
            studio_actions=["channels","changes"]))
        with agent.store() as db:
            config=json.loads(agent_iterative._standing(db)["config"])
            self.assertNotIn(live.cfg.live_route,config["routes"])
        call=live.reserve(channel)
        self.assertIn(agent_communication.NAME,{t["name"] for t in call.communication_tools()})
        call.dispatch()
        call.settle({"session_id":"a"*40},final=False)
        live.outside(call.ticket,state="live",seconds=0,channel=channel)
        text="A deliberate current colleague message from "+channel
        args=json.dumps(dict(operation=dict(action="direct",member=recipient,body=text)))
        with patch.object(wire,"https",return_value=live.f.send),patch.object(
                agent_studio_turn,"transport",return_value=live.f.send):
            self.assertTrue(call.observer_current())
            result=call.live_tool(agent_communication.NAME,"one-send",args)
            self.assertEqual(result["result"]["state"],"sent",result)
            self.assertEqual(call.live_tool(agent_communication.NAME,"one-send",args),result)
            outgoing=[r for r in live.f.sent if r["action"]=="post"]
            self.assertEqual(len(outgoing),1)
            self.assertEqual(outgoing[0]["data"]["body"],text)
            agent.continuation(False)
            denied=call.live_tool(agent_communication.NAME,"revoked-send",args)
            self.assertIn("error",denied["result"])
            self.assertEqual(len([r for r in live.f.sent if r["action"]=="post"]),1)
        with agent.store() as db:
            request,=db.execute("SELECT request FROM agent_live_calls WHERE ticket=?",(call.ticket,)).fetchone()
            raw=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0])
            one,=raw["own_effects"]
            self.assertEqual(one["source"],"meet" if channel=="Meet" else "private_call")
            self.assertEqual(one["result"]["state"],"sent")
        call.settle({"seconds":1},final=True)

    def test_private_call_distinct_current_voice_route(self):
        self.check("Studio call")

    def test_meet_distinct_current_voice_route(self):
        self.check("Meet")
