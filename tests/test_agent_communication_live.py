"""The shared communication effect on actual signed private and Meet visits."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_communication, agent_inference as ai, agent_iterative, agent_studio_turn
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live as fixture


class LiveCommunication(TestCase):
    def start(self,channel):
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
        return live,agent,child,call,recipient

    def check(self,channel):
        live,agent,child,call,recipient=self.start(channel)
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

    def test_same_live_group_call_recovers_only_original_receipt(self):
        from studio import agent_chat,agent_local_effects
        live,agent,child,call,recipient=self.start("Studio call")
        a=agent_chat.Client(agent,live.f.send)
        b=agent_chat.Client(child,live.f.send)
        room=a.create("Live original group",operation="live-room")
        view=a.get(room["group_id"])
        contact=a.contacts(ids=[recipient])["items"][0]
        a.invite(view,contact,operation="live-invite")
        b.accept(b.invitations()["items"][0],operation="live-accept")
        view=a.get(room["group_id"])
        body="Original signed live group message."
        args=json.dumps(dict(operation=dict(action="post",body=body,
            **{k:view[k] for k in ("group_id","revision","audience")})))
        with patch.object(wire,"https",return_value=live.f.send),patch.object(
                agent_studio_turn,"transport",return_value=live.f.send):
            with patch.object(agent_local_effects,"finish_file",side_effect=SystemExit("Interrupted settlement")):
                with self.assertRaises(SystemExit):
                    call.live_tool(agent_communication.NAME,"same-live-group",args)
            with live.f.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(body,)).fetchone()[0],1)
            before=len([r for r in live.f.sent if r["action"]=="chat" and r["data"].get("action")=="post"])
            self.assertEqual(before,1)
            result=call.live_tool(agent_communication.NAME,"same-live-group",args)
            self.assertEqual(result["result"]["state"],"sent",result)
            self.assertEqual(len([r for r in live.f.sent if r["action"]=="chat" and r["data"].get("action")=="post"]),1)
            self.assertEqual(len([r for r in live.f.sent if r["action"]=="chat" and r["data"].get("action")=="receipt"]),1)
        call.settle({"seconds":1},final=True)

    def test_live_private_result_is_rechecked_for_fresh_renderer_request(self):
        from types import SimpleNamespace
        from studio import agent_chat,agent_live_sdk
        live,agent,child,call,recipient=self.start("Studio call")
        a=agent_chat.Client(agent,live.f.send)
        b=agent_chat.Client(child,live.f.send)
        room=a.create("Current live audience",operation="live-current-room")
        a.invite(a.get(room["group_id"]),a.contacts(ids=[recipient])["items"][0],operation="live-current-invite")
        b.accept(b.invitations()["items"][0],operation="live-current-accept")
        with patch.object(wire,"https",return_value=live.f.send),patch.object(
                agent_studio_turn,"transport",return_value=live.f.send):
            value=call.live_tool(agent_communication.NAME,"current-read",
                json.dumps(dict(operation=dict(action="group",group_id=room["group_id"]))))["result"]
            self.assertEqual(value["state"],"read",value)
            relay=agent_live_sdk._Relay(call,SimpleNamespace(),None,{"studio_message"},"current-read")
            _,_,admit=relay.current_renderer_context("",{"current-read"},outputs={"current-read":json.dumps(value)})
            self.assertIn("current-read",admit()[1])
            b.leave(b.get(room["group_id"]),operation="live-current-leave")
            _,_,admit=relay.current_renderer_context("",{"current-read"},outputs={"current-read":json.dumps(value)})
            self.assertNotIn("current-read",admit()[1])
            with agent.store() as db:
                original=call.communication_records({"current-read"},db=db)["current-read"]
                self.assertEqual(original["visible"],value)
        call.settle({"seconds":1},final=True)

    def test_private_call_distinct_current_voice_route(self):
        self.check("Studio call")

    def test_meet_distinct_current_voice_route(self):
        self.check("Meet")
