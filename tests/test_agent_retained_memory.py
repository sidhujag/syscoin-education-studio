"""Signed actor-local history is cognition, not standing scheduling permission."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions,reflection_fields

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
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=self.answer))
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
        if ("remember_reflection" not in actual_functions(kw) and
                "reflection" not in (kw.get("schema") or {}).get("properties",{})):
            return "I considered earlier context.",(30,10)
        props=reflection_fields(kw)
        draft=dict(topic="",insight="",summary="",importance="normal",
                   feeling="",performance=None,replaces=0,used=[])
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

    def test_old_pending_sources_are_relevant_without_an_attention_decision(self):
        topics = (("Silver Atlas", "Silver Atlas inventory is 17.", "studio_callbacks", "observed"),
                  ("Juniper orchard", "Juniper orchard count is 29.", "studio_chat", "incoming"))
        self.rows.append(self.event(25,"coordination","card:101","colleague","Colleague",
            "Coordination update","card response",coordination=dict(type="card.response",object="card:101",revision=1,
                facts=dict(button="status",values=dict(status=topics[0][1])),expires=0)))
        self.rows.append(self.event(26,"message","dm:worker","owner","Owner","Direct message",topics[1][1]))
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Routine unrelated weather {i}.") for i in range(27,50))
        self.assertFalse(self.agent.continuation()["enabled"])
        self.assertEqual(messages.catch_up(self.agent,self.send),"caught_up")
        self.assertEqual(self.model.call_count,0)
        ids=[]
        pins={}
        with self.agent.store() as db:
            for query,value,source,_ in topics:
                page,_=agent_recall.capture_page(db,self.agent,dict(query=query,cursor="",open=[]))
                record,=[r for r in page["items"] if r["source"]==source and value in r["text"]]
                self.assertIn(value,record["text"])
                self.assertTrue(record["pending"])
                ids.append(record["id"])
                pins[record["id"]]=agent_recall.record_pin(db,record["id"],self.agent)
        def recalled(pending):
            for (query,value,source,direction),ident in zip(topics,ids):
                packet=json.loads(self.ask(query))["your_memory"]
                cards=[c for c in packet["reminders"] if c.get("source_id")==ident]
                self.assertEqual(len(cards),1,cards)
                card=cards[0]
                self.assertEqual((card["source_kind"],card["direction"],card["pending"]),(source,direction,pending))
                self.assertIn(value,card["thought"])
                self.assertNotIn("Routine unrelated weather",str(packet["reminders"]))
                self.assertNotIn(ident,[c["id"] for c in packet.get("recent_observations",[])])
            self.assertEqual([r["pending"] for r in self.agent.open_observations(ids)["items"]],[pending,pending])
        recalled(True)
        self.assertEqual(self.model.call_count,2)
        self.agent.consume_observations(ids,retain=True)
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Routine unrelated weather {i}.") for i in range(50,73))
        self.assertEqual(messages.catch_up(self.agent,self.send),"caught_up")
        self.assertEqual(self.model.call_count,2)
        with self.agent.store() as db:
            self.assertEqual({i:agent_recall.record_pin(db,i,self.agent) for i in ids},pins)
        recalled(False)
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(json.loads(self.ask("unrelated planet"))["your_memory"]["reminders"],[])
        self.agent.consume_observations(ids,retain=False)
        with self.agent.store() as db:
            self.assertEqual([agent_recall.record_pin(db,i,self.agent) for i in ids],[None,None])
        self.assertNotIn(topics[0][1],self.ask(topics[0][0]))
        self.assertEqual(self.model.call_count,6)

    def test_latest_matches_once_and_pending_does_not_consume_retained_page_capacity(self):
        from studio import agent_memory, agent_reflection
        latest=self.event(25,"message","dm:worker","owner","Owner","Latest update","Galaxy ledger count 17.")
        self.rows.append(latest)
        self.assertEqual(messages.catch_up(self.agent,self.send),"caught_up")
        ident=attention.qualify("studio_chat",25,self.scope,latest)
        for pending in (True,False):
            # The source genuinely qualifies for both recent and topic recall.
            # The ordinary paid request should contain it exactly once.
            with self.agent.store() as db:
                recent,_,_=agent_reflection._recent(db,ROUTE)
                self.assertIn(ident,[r["id"] for r in recent])
            packet=json.loads(self.ask("Galaxy ledger"))["your_memory"]
            reminders=[c for c in packet["reminders"] if c.get("source_id")==ident]
            self.assertEqual(len(reminders),1)
            self.assertEqual(reminders[0]["pending"],pending)
            self.assertNotIn(ident,[r["id"] for r in packet.get("recent_observations",[])])
            if pending:
                self.agent.consume_observations([ident],retain=True)
        with self.agent.store() as db:
            rows=list(attention.iter_observations(db,self.agent,attention.SOURCES))
        self.agent.consume_observations([r["id"] for r in rows if r["source_id"] in (3,4)],retain=True)
        new=[self.event(i,"message","dm:worker","owner","Owner","Current update",
                  f"Crimson comet calibration uses {i}.") for i in (26,27,28)]
        self.rows.extend(new)
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Routine unrelated grass {i}.") for i in range(29,52))
        self.assertEqual(messages.catch_up(self.agent,self.send),"caught_up")
        ids=[attention.qualify("studio_chat",r["id"],self.scope,r) for r in new]
        self.agent.consume_observations([ids[-1]],retain=True)
        self.assertEqual(self.model.call_count,2)
        with self.agent.store() as db:
            rows=list(attention.iter_observations(db,self.agent,attention.SOURCES))
            pages={}
            for item in rows:
                if item["source_id"] in (1,2,3,4):
                    self.assertFalse(item["pending"])
                    page=dict(source="mixed",scope=list(self.scope),items=[attention.pin_item(item)])
                    pages[agent_store.digest(page)]=page
            self.assertEqual(len(pages),agent_memory.OBSERVATION_PAGES)
            self.assertTrue(attention.origins_current(db,pages,retained=True))
            terms=agent_recall._terms("Crimson comet")
            def matches(pages):
                return agent_memory._matched_sources(db,"Crimson comet",terms,set(),terms,
                    dict(observations=pages),2)
            # A full previous retained lineage does not prevent using the same
            # ordinary current source pins already used by recent context.
            cards=matches(pages)
            self.assertEqual({c["view"]["source_id"] for c in cards},set(ids[:2]))
            self.assertTrue(all(c["view"]["pending"] for c in cards))
            self.assertTrue(all(agent_memory._valid(db,c["origins"]) for c in cards))
            one_page_left=dict(list(pages.items())[:-1])
            cards=matches(one_page_left)
            self.assertEqual([c["view"]["source_id"] for c in cards],[ids[2],ids[1]])
            self.assertEqual([c["view"]["pending"] for c in cards],[False,True])
            self.assertTrue(all(agent_memory._valid(db,c["origins"]) for c in cards))
        self.assertEqual(self.model.call_count,2)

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
