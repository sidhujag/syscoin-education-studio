"""The same source projection ranks native callbacks and authored displays."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio.agent import Agent
from studio import (agent_arrival as wire, agent_chat, agent_inference as ai,
                    agent_messages as messages, agent_models, agent_observation_turn as attention,
                    agent_recall, agent_store, client_cards)

ROUTE="llama:attention"
CALLBACK="Artifact Atlas checked"
DISPLAY={"thermometer": {"reading":318,"unit":"kelvin"}}


class CanonicalRelevance(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.agent=a=Agent.create(root/"slot","Rae")
        self.signer=Ed25519PrivateKey.generate()
        self.scope=(wire._public(self.signer),"a"*32,"worker")
        with a.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',id=1,
                       state='placed',member=?""",self.scope)
            ai.grant(db,a.actor,route=ROUTE,private=True,calls=30,payer="own")
        a.prefer(ROUTE)
        a.memory(enabled=True)
        # Keep scheduling approved but dormant; this test independently checks
        # relevance under the original explicit observation source policy.
        a.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
                   observation_sources=["studio_chat","studio_callbacks"],observation_wake=False))
        self.requests=[]
        self.rows=[]
        self.turn=0
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=self.answer))
        card=dict(title="Build overview",text="Routine display.",data=DISPLAY,
                  receiver=self.scope[2],expires=1800003600,actions=[])
        result=agent_chat.Client(a,self.send).interactive(
            dict(group_id=1,revision=1,audience="b"*64),card,operation="own-card")
        self.assertEqual(result["event_id"],1)
        # The actual authored ACK already committed this display data. Replay
        # sends only the attachment pointer, not a second authored record.
        own=a.observations()["items"]
        self.assertFalse(own)
        self.rows.append(self.event(2,"coordination","card:1","colleague","Colleague",
            "Coordination update","card response",coordination=dict(type="card.response",
                object="card:1",revision=1,facts=dict(button="status",values=dict(status=CALLBACK)),expires=0)))
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Unrelated weather bulletin {i}.") for i in range(3,25))
        self.assertEqual(messages.catch_up(a,self.send),"caught_up")
        self.ids=[attention.qualify("studio_chat" if i==1 else "studio_callbacks",i,self.scope,self.rows[i-1])
                  for i in (1,2)]
        # Qualifying IDs depend on scope, native ID, ticket and event, not the
        # optional card display payload that is available only in our ACK.
        a.consume_observations([self.ids[1]],retain=True)
        opened=a.open_observations(self.ids)["items"]
        self.assertEqual([(i["direction"],i["pending"]) for i in opened],
                         [("outgoing",False),("observed",False)])
        self.assertEqual(opened[0]["card_data"],DISPLAY)
        self.assertEqual(opened[1]["coordination"]["facts"]["values"],{"status":CALLBACK})
        self.assertEqual(self.model.call_count,0)

    @staticmethod
    def event(i,kind,thread,sender,name,title,text,**extra):
        return dict(id=i,at=1800000000+i,kind=kind,thread=thread,sender=sender,name=name,
                    title=title,text=text,**extra)

    def send(self,packet):
        req=wire._verify(packet["public_key"],b"request",packet)
        self.assertEqual((req["workspace"],req["reference"]),self.scope[:2])
        self.requests.append(req)
        data=req["data"]
        state="placed"
        if req["action"]=="chat":
            self.assertEqual(data["action"],"post")
            self.assertEqual(data["body"],client_cards.BODY)
            self.assertEqual(data["attachment"]["data"],DISPLAY)
            item=self.event(1,"group","group:1",self.scope[2],"Rae","",client_cards.BODY,
                attachment=dict(type="interactive",event=1,revision="c"*64))
            self.rows.append(item)
            result=dict(event_id=1,observation=dict(item,card_content=client_cards.display(data["attachment"])))
        elif req["action"]=="leave":
            result={};state="left"
        else:
            self.assertEqual(req["action"],"events")
            start=(data["after"] if "after" in data else
                   messages.event_cursor(data["cursor"],*self.scope)["through"])
            tail=[r for r in self.rows if r["id"]>start]
            selected=tail[:data["limit"]]
            result=dict(events=selected,cursor=messages.issue_event_cursor(self.signer,*self.scope[1:],
                start,selected[-1]["id"] if selected else start,selected),more=len(tail)>len(selected))
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
            state=state,member=self.scope[2],result=result))

    def answer(self,route,prompt,**kw):
        self.assertEqual(route,ROUTE)
        self.prompt=prompt
        schema=kw.get("schema")
        if not schema or "reflection" not in schema["properties"]:
            return "Reviewed.",(30,10)
        props=schema["properties"]["reflection"]["properties"]
        draft=dict(topic="",insight="",summary="",importance="normal",
                   feeling="",performance=None,replaces=0,used=[])
        return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in props})),(30,10)

    def ask(self,query):
        self.turn+=1
        a=Agent(self.agent.path)
        goal=a.goal(query,text="Recall the earlier source if useful.",operation=f"query-{self.turn}")
        self.assertEqual(a.run(goal=goal,route=ROUTE)["state"],"completed")
        return self.prompt

    def test_key_only_and_value_lookup_use_exact_same_source_records(self):
        cases=(("status",1,CALLBACK),("Artifact Atlas",1,CALLBACK),
               ("thermometer",0,"318"),("kelvin",0,"318"),("318",0,"318"))
        for query,index,value in cases:
            with self.subTest(query=query):
                with self.agent.store() as db:
                    page,_=agent_recall.capture_page(db,self.agent,dict(query=query,cursor="",open=[]))
                    self.assertEqual(page["items"][0]["id"],self.ids[index])
                    items=attention.retained_observations(db,self.agent,["studio_chat","studio_callbacks"],query=query)
                body=json.loads(self.ask(query))
                cards=body["your_memory"]["reminders"]
                self.assertEqual(len(cards),1,cards)
                self.assertEqual(cards[0]["source_id"],self.ids[index])
                self.assertIn(value,cards[0]["thought"])
                self.assertEqual([i["id"] for i in items],[self.ids[index]])
        body=json.loads(self.ask("unrelated orchard"))
        self.assertEqual(body["your_memory"]["reminders"],[])
        self.assertEqual(self.model.call_count,6)
        self.assertEqual([req["action"] for req in self.requests],["chat","events","events"])

    def test_pending_typed_field_recalls_prior_ordinary_reflection(self):
        from studio import agent_memory, agent_local
        # The old raw callback is discarded before learning a new ordinary
        # lesson, so only the typed field name can reconnect these experiences.
        self.agent.consume_observations([self.ids[1]],retain=False)
        def seed(route,prompt,**kw):
            props=reflection_fields(kw)
            draft=dict(topic="status",insight="Track status explicitly before deciding.",
                       summary="Keep a status lesson.",importance="high",
                       feeling="",performance=None,replaces=0,used=[])
            return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in props})),(30,10)
        self.model.side_effect=seed
        goal=self.agent.goal("status",text="Review status requirements.",operation="seed-lesson")
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE)["state"],"completed")
        prior,=self.agent.reflections("status")
        self.assertEqual(prior["provenance"],["work"])
        self.rows.append(self.event(25,"coordination","card:1","colleague","Colleague",
            "Coordination update","card response",coordination=dict(type="card.response",
                object="card:1",revision=1,facts=dict(button="status",
                values=dict(status="Weatherless")),expires=0)))
        self.assertEqual(messages.catch_up(self.agent,self.send),"caught_up")
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["studio_callbacks"],query="Weatherless")
            self.assertTrue(item["pending"])
            page=dict(source="mixed",scope=list(self.scope),items=[attention.pin_item(item)])
            frame=agent_memory.observation(db,page,dict(local_observations=[item["body"]]),agent_local.now())
            self.assertIn(prior["insight"],[c["view"].get("thought") for c in frame.cards])
        self.assertEqual(self.model.call_count,1)

    def test_source_and_model_authority_remain_unchanged(self):
        self.agent.memory(enabled=False)
        self.assertNotIn(CALLBACK,self.ask("status"))
        self.assertNotIn("thermometer",self.ask("kelvin"))
        self.agent.memory(enabled=True)
        wire.call(self.agent,"leave",{},self.send)
        self.assertEqual(self.agent.open_observations(self.ids)["items"],[])
        self.assertNotIn(CALLBACK,self.ask("status"))
        count=self.model.call_count
        with self.agent.store(write=True) as db:
            ai.revoke(db,self.agent.actor,ROUTE)
        goal=self.agent.goal("status",operation="revoked")
        self.assertNotEqual(self.agent.run(goal=goal,route=ROUTE)["state"],"completed")
        self.assertEqual(self.model.call_count,count)

    def test_claimed_sender_stays_attribution_not_source_text_or_action(self):
        item=dict(body=dict(title="Original note",text="Routine report",claimed_sender="Claims reviewer",
                            direction="incoming",source="personal_mail"))
        canonical=agent_recall.observation_text(item)
        self.assertEqual(canonical,"Original note\nRoutine report")
        self.assertEqual(agent_recall.observation_search_text(item),"Claims reviewer\n"+canonical)
        self.assertEqual(agent_recall.observation_search_text(dict(body=dict(item["body"],withheld=True))),"")
        self.assertEqual(agent_recall.observation_search_text(
            dict(body=dict(item["body"],title="",text=""))),"Claims reviewer")
