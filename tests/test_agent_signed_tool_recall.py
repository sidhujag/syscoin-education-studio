"""Actor-local signed Studio tool receipts belong to the same private recall history."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from studio import (agent_arrival as wire,agent_context,agent_inference,agent_models,
                    agent_recall,agent_store,agent_studio_turn,app_meet)
from studio.agent import Agent


class SignedToolRecall(TestCase):
    def exercise(self, attendance):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        root=Path(self.enterContext(TemporaryDirectory()))
        actor=Agent.create(root/("attendance" if attendance else "catalog"),"Synthetic reviewer")
        signer=Ed25519PrivateKey.generate()
        scope=(wire._public(signer),"a"*32,"worker")
        origin="https://studio.example.org"
        route="llama:private-meet"
        reference="a"*20
        with actor.store(write=True) as db:
            wire.seed(db)
            db.execute("UPDATE arrival_link SET workspace=?,reference=?,origin=?,id=1,state='placed',member=?",
                       (scope[0],scope[1],origin,scope[2]))
            agent_inference.grant(db,actor.actor,route=route,private=True,calls=12,payer="own")
        actor.prefer(route)
        actor.memory(enabled=True)
        config=dict(route=route,effort="low",steps=6,budget_micros=0)
        if not attendance:
            config["studio_actions"]=["apps"]
        actor.continuation(config)
        tool=app_meet.own_attendance_tool().describe()
        app=app_meet.APP.profile()
        calls=[]
        wanted="I requested to join. Admission is pending." if attendance else app["description"]
        query="Admission pending" if attendance else "Calendar and Meet"
        def transport(packet):
            request=wire._verify(packet["public_key"],b"request",packet)
            self.assertEqual((request["workspace"],request["reference"]),scope[:2])
            self.assertEqual(request["action"],"apps")
            data=request["data"]
            action=data["action"]
            if action=="catalog":
                calls.append(data)
                result=dict(items=[dict(app,enabled=True,permissions=dict(invoke=True))],next=None)
            elif action=="tools":
                result=dict(items=[tool],next=None)
            elif action=="describe":
                result=dict(item=tool)
            elif action=="call":
                calls.append(data)
                self.assertEqual(data["arguments"],dict(reference=reference,intent="join"))
                result=dict(item=dict(state="succeeded",app=data["app"],revision=data["revision"],
                    tool=data["tool"],version=data["version"],request_id=data["request_id"],present=False,
                    data=dict(accepted=True,status=wanted)))
            else:
                self.fail(data)
            return wire._signed(signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=scope[2],result=result))
        transport.studio_origin=origin
        narration="I chose to join the current synthetic meeting." if attendance else "I chose to inspect the signed app catalog."
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            choice,=[k for k,v in packet["methods"].items() if v["name"]==("attend" if attendance else "catalog")]
            return agent_models.NativeTurn(narration,dict(id="native-observation",name="work_tool",
                arguments=dict(choice=choice,text=dict(reference=reference,intent="join") if attendance else "",next="keep"))),(30,8)
        goal=actor.goal("Review own attendance" if attendance else "Review available app catalog")
        with patch.object(agent_models,"complete",side_effect=model) as provider, \
             patch.object(agent_studio_turn,"transport",return_value=transport), \
             patch.object(wire,"https",return_value=transport):
            result=actor.run(goal=goal,steps=1)
            self.assertEqual(result["state"],"ready",result)
            self.assertEqual(actor.run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(len(calls),1)
            self.assertEqual(provider.call_count,1)
        cold=Agent(actor.path)
        with cold.store() as db:
            step,=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='iterate_tool'",(goal,)).fetchone()
            result,=db.execute("SELECT value FROM agent_studio_turn WHERE goal=? AND state='completed'",(goal,)).fetchone()
            self.assertIn(wanted,result)
            ident=agent_recall.work_observation_id(goal,step)
            page=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[ident]))
            item,=page["items"]
            self.assertEqual(item["id"],ident)
            self.assertEqual(item["source_kind"],"tool_result")
            self.assertEqual(item["audience"],"agent_private")
            self.assertIn(wanted,item["text"])
            pin=agent_context.recall_pin(db,cold,["work"],item)
            self.assertTrue(pin)  # same exact local pin used for eligible live recall
            self.assertEqual(agent_context.families({ident:pin}),{"work"})
            reopened,=agent_context.open_ids(db,cold,["work"],[ident])
            self.assertEqual(reopened["body_stamp"],pin)
        hits=cold.history(query)["personal"]["items"]
        self.assertTrue(any(i["id"]==ident and wanted in i["text"] for i in hits),hits)
        self.assertEqual(len(calls),1)  # reopening history never reexecutes the operation

    def test_signed_own_attendance_observation(self):
        self.exercise(True)

    def test_signed_catalog_read_observation(self):
        self.exercise(False)
