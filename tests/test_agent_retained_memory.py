"""Signed actor-local history is cognition, not standing scheduling permission."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio.agent import Agent
from studio import (agent_arrival as wire, agent_inference as ai, agent_messages as messages,
                    agent_models, agent_observation_turn as attention, agent_recall, agent_store)


ROUTE = "llama:attention"
TOPICS = (("Artifact Atlas", "Artifact Atlas checked", "studio_callbacks", "observed"),
          ("Juniper warehouse", "Juniper warehouse batches are 17.", "studio_chat", "incoming"))


class RetainedMemory(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = a = Agent.create(root/"slot", "Rae")
        self.signer = Ed25519PrivateKey.generate()
        self.scope = (wire._public(self.signer), "a"*32, "worker")
        with a.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',id=1,
                state='placed',member=?""", self.scope)
            ai.grant(db,a.actor,route=ROUTE,private=True,calls=30,payer="own")
        a.prefer(ROUTE)
        a.memory(enabled=True,profile="I preserve source-labelled experience.")
        self.requests=[]
        self.turn=0
        self.model=self.enterContext(patch.object(agent_models,"complete",side_effect=self.answer))
        self.rows = [self.event(1,"coordination","card:101","colleague","Colleague",
            "Coordination update","card response",coordination=dict(type="card.response",
                object="card:101",revision=1,facts=dict(button="status",
                values=dict(status=TOPICS[0][1])),expires=0)),
            self.event(2,"message","dm:worker","owner","Owner","Direct message",TOPICS[1][1])]
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Routine unrelated weather {i}.") for i in range(3,25))
        self.assertEqual(messages.catch_up(a,self.send),"caught_up")
        self.ids=[attention.qualify(topic[2],i,self.scope,self.rows[i-1])
                  for i,topic in enumerate(TOPICS,1)]
        a.consume_observations(self.ids,retain=True)
        self.assertEqual([r["pending"] for r in a.open_observations(self.ids)["items"]],[False,False])
        self.assertEqual(self.model.call_count,0)

    @staticmethod
    def event(i,kind,thread,sender,name,title,text,**extra):
        return dict(id=i,at=1800000000+i,kind=kind,thread=thread,sender=sender,
                    name=name,title=title,text=text,**extra)

    def send(self,packet):
        """Synthetic remote store, actual signed replay/leave receipt validation."""
        req=wire._verify(packet["public_key"],b"request",packet)
        self.assertEqual((req["workspace"],req["reference"]),self.scope[:2])
        self.requests.append(req)
        if req["action"]=="leave":
            result={}
            state="left"
        else:
            self.assertEqual(req["action"],"events")
            data=req["data"]
            start=(data["after"] if "after" in data else
                   messages.event_cursor(data["cursor"],*self.scope)["through"])
            tail=[r for r in self.rows if r["id"]>start]
            selected=tail[:data["limit"]]
            through=selected[-1]["id"] if selected else start
            result=dict(events=selected,cursor=messages.issue_event_cursor(
                self.signer,*self.scope[1:],start,through,selected),more=len(tail)>len(selected))
            state="placed"
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),
            id=1,state=state,member=self.scope[2],result=result))

    def answer(self, route, prompt, **kw):
        self.assertEqual(route,ROUTE)
        self.prompt=prompt
        schema=kw.get("schema")
        if not schema or "reflection" not in schema["properties"]:
            return "I considered earlier context.",(30,10)
        props=schema["properties"]["reflection"]["properties"]
        draft=dict(topic="",insight="",summary="",importance="normal",aspect="lesson",
                   feeling="",performance=None,replaces=0,parents=[],used=[])
        if self.reflect:
            draft.update(topic="Artifact Atlas",insight="Keep the Atlas artifact check in mind.",
                         summary="A colleague reported the checked artifact.",used=[1])
        return json.dumps(dict(text="I considered earlier context.",
            reflection={k:v for k,v in draft.items() if k in props})),(30,10)

    def standing(self,sources):
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
                         observation_sources=sources,observation_wake=False))

    def ask(self,topic,*,reflect=False):
        self.reflect=reflect
        self.turn+=1
        fresh=Agent(self.agent.path)
        goal=fresh.goal(topic,text="Recall the earlier source if useful.",
                        operation=f"recall-{self.turn}")
        result=fresh.run(goal=goal,route=ROUTE)
        self.assertEqual(result["state"],"completed",result)
        return self.prompt

    def assert_recalled(self,topic,*,reflect=False):
        query,value,source,direction=topic
        packet=json.loads(self.ask(query,reflect=reflect))
        cards=packet["your_memory"]["reminders"]
        self.assertEqual(len(cards),1,cards)
        card=cards[0]
        self.assertEqual((card["source_kind"],card["direction"]),(source,direction))
        self.assertIn(value,card["thought"])
        other=next(t[1] for t in TOPICS if t!=topic)
        self.assertNotIn(other,str(packet["your_memory"]))
        return card

    def test_retained_sources_with_no_optional_scheduler_and_reflection(self):
        self.assertFalse(self.agent.continuation()["enabled"])
        with self.agent.store() as db:
            for query,value,source,_ in TOPICS:
                page,_=agent_recall.capture_page(db,self.agent,dict(query=query,cursor="",open=[]))
                self.assertEqual([r["source"] for r in page["items"]],[source])
                self.assertIn(value,str(page))
        self.assert_recalled(TOPICS[0])
        self.assert_recalled(TOPICS[1])
        self.assert_recalled(TOPICS[0],reflect=True)
        lesson,=self.agent.reflections("Artifact Atlas")
        self.assertEqual(lesson["provenance"],["studio_callbacks","work"])
        self.assertIn("Keep the Atlas artifact",lesson["insight"])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len(self.requests),2)

    def test_narrower_and_revoked_scheduler_does_not_erase_retained_memory(self):
        self.standing(["studio_chat"])
        self.assertEqual(self.model.call_count,0)
        self.assert_recalled(TOPICS[0])
        self.assert_recalled(TOPICS[1])
        self.agent.continuation(False)
        self.assertFalse(self.agent.continuation()["enabled"])
        self.assert_recalled(TOPICS[0])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len(self.requests),2)

    def test_disabled_memory_current_placement_and_private_model_authority(self):
        self.assert_recalled(TOPICS[0])
        self.agent.memory(enabled=False)
        for _,value,_,_ in TOPICS:
            self.assertNotIn(value,self.ask("Artifact Atlas and Juniper warehouse"))
        self.assertEqual(len(self.agent.open_observations(self.ids)["items"]),2)
        self.agent.memory(enabled=True)
        wire.call(self.agent,"leave",{},self.send)
        self.assertEqual(self.agent.open_observations(self.ids)["items"],[])
        for _,value,_,_ in TOPICS:
            self.assertNotIn(value,self.ask("Artifact Atlas and Juniper warehouse"))
        count=self.model.call_count
        with self.agent.store(write=True) as db:
            ai.revoke(db,self.agent.actor,ROUTE)
        goal=self.agent.goal("Artifact Atlas",operation="revoked-private-route")
        self.assertNotEqual(self.agent.run(goal=goal,route=ROUTE)["state"],"completed")
        self.assertEqual(self.model.call_count,count)
        self.assertEqual(len(self.requests),3)
