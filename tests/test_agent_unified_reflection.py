"""One private insight cache and the original source receipts across local attention."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields

from studio import agent_memory
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_observation_attention
from tests.test_agent_observation_attention import ROUTE


class UnifiedReflection(TestCase):
    def setUp(self):
        self.f=test_agent_observation_attention.Attention()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.agent.memory(enabled=True,profile="I compare evidence before stating a conclusion.")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))

    def lesson(self, text, *, thought, expected=None, retain=True, replace=False):
        self.f.f.dm(text)
        ids=[]
        self.assertEqual(self.f.wake(),"ready")
        def decide(route,prompt,**kw):
            packet=json.loads(prompt)
            row,=packet["local_observations"]
            ids.append(row["id"])
            cards=packet["your_memory"]["reminders"]
            if expected:
                self.assertEqual([card["thought"] for card in cards],[expected])
                self.assertEqual(cards[0]["source_kind"],"reflection")
                self.assertEqual(cards[0]["provenance"],["studio_chat"])
            else:
                self.assertEqual(cards,[])
            draft=dict(topic="Atlas compiler",insight=thought,
                       summary="Compare Atlas checksums.",importance="normal",
                       feeling="",performance=None,replaces=int(replace),used=[1] if expected and not replace else [])
            fields=reflection_fields(kw)
            if replace:
                self.assertIn(1,fields["replaces"]["enum"])
            return self.f.choice("answer","Local consideration complete.",
                consider=[dict(id=row["id"],retain=retain)],
                reflection={k:v for k,v in draft.items() if k in fields})
        self.f.model.side_effect=decide
        self.assertEqual(self.f.wake(),"completed")
        return ids[0]

    def test_retained_native_callback_and_chat_are_recalled_without_standing_wake(self):
        from studio import agent_chat as chat, agent_observation_turn as attention
        worker=self.f.f
        receiver=chat.Client(self.agent,worker.team.exchange)
        responder=chat.Client(worker.team.agent,worker.team.exchange)
        room=receiver.create("Native retained context",operation="memory-room")["group_id"]
        contact,=receiver.contacts(ids=["coordinator"])["items"]
        invite=receiver.invite(receiver.get(room),contact,operation="memory-invite")
        offered=next(i for i in responder.invitations()["items"] if i["id"]==invite["invitation"])
        responder.accept(offered,operation="memory-accept")
        card=dict(title="Build readiness",text="Supply test status.",data={},
                  receiver=worker.actor,expires=worker.team.now+3600,
                  actions=[dict(id="status",label="Send status",inputSchema=dict(type="object",
                    properties={"status":dict(type="string",title="Status",maxLength=80)},
                    required=["status"],additionalProperties=False))])
        key=receiver.interactive(receiver.get(room),card,operation="memory-card")["event_id"]
        responder.respond(responder.card(key),"status",dict(status="Artifact Atlas checked"),
                          operation="memory-callback")
        worker.dm("Juniper warehouse batches are 17.")
        for i in range(18):
            worker.dm(f"Routine unrelated weather {i}.")
        while self.f.catch()=="more":
            pass
        topics=(("Artifact Atlas","Artifact Atlas checked","studio_callbacks","observed"),
                ("Juniper warehouse","Juniper warehouse batches are 17.","studio_chat","incoming"))
        ids=[]
        with self.agent.store() as db:
            for query,value,source,direction in topics:
                item,=attention.observations(db,self.agent,[source],query=query)
                self.assertEqual(item["body"]["direction"],direction)
                ids.append(item["id"])
        self.agent.consume_observations(ids,retain=True)
        self.agent.continuation(False)
        self.assertFalse(self.agent.continuation()["enabled"])
        def ask(query,value,source,direction,op):
            def answer(route,prompt,**kw):
                packet=json.loads(prompt)
                cards=packet["your_memory"]["reminders"]
                self.assertEqual(len(cards),1,cards)
                item=cards[0]
                self.assertEqual((item["source_kind"],item["direction"]),(source,direction))
                self.assertIn(value,item["thought"])
                draft=dict(topic="",insight="",summary="",importance="normal",
                           feeling="",performance=None,replaces=0,used=[])
                props=reflection_fields(kw)
                return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in props})),(40,12)
            self.f.model.side_effect=answer
            fresh=Agent(self.agent.path)
            goal=fresh.goal(query,text="Recall the earlier source if useful.",operation=op)
            self.assertEqual(fresh.run(goal=goal,route=ROUTE)["state"],"completed")
        for i,topic in enumerate(topics):
            ask(*topic,f"native-memory-{i}")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
               observation_sources=["studio_chat"],observation_wake=False))
        ask(*topics[0],"native-memory-narrow")
        self.assertEqual(self.f.model.call_count,3)

    def test_reflection_context_reuses_same_personal_cache_and_derivation(self):
        one="First compare the Atlas compiler checksums."
        two="Compare both Atlas compiler manifests before deciding."
        event=self.lesson("Atlas compiler version 4 checksum checked.",thought=one)
        first,=self.agent.reflections("Atlas compiler")
        self.assertEqual(first["source"],"reflection")
        self.assertEqual(first["provenance"],["studio_chat"])
        self.lesson("Atlas compiler version 4 manifest needs a checksum comparison.",thought=two,expected=one)
        rows=Agent(self.agent.path).reflections("Atlas compiler")
        by_text={r["insight"]:r for r in rows}
        self.assertEqual(by_text[one]["uses"],1)
        self.assertEqual(by_text[two]["parents"],[first["id"]])
        self.assertEqual(by_text[two]["observations"],[dict(source="studio_chat",count=2)])
        # No transcript copied to memories, same 23 day aging cache.
        with self.agent.store(write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memories").fetchone()[0],0)
            future=max(r["last_used"] for r in rows)+23*agent_memory.DAY
            agent_memory.compact(db,future)
        self.assertEqual({r["stage"] for r in self.agent.reflections("Atlas compiler")},{1})
        # Discard a pinned source, including descendants.
        self.agent.consume_observations([event],retain=False)
        self.assertEqual(self.agent.reflections("Atlas compiler"),[])

    def test_explicit_use_only_reflection_survives_unrelated_local_discard(self):
        first="Check the Atlas compiler checksum first."
        self.lesson("Atlas compiler checksum 4.",thought=first)
        self.lesson("Atlas compiler routine update.",thought="",expected=first,retain=False)
        row,=self.agent.reflections("Atlas compiler")
        self.assertEqual((row["insight"],row["uses"]),(first,1))

    def test_unretained_new_source_cannot_commit_a_new_synthesis(self):
        first="Check the Atlas compiler checksum first."
        self.lesson("Atlas compiler checksum 4.",thought=first)
        self.lesson("Atlas compiler checksum is now 5.",thought="Use version 5.",expected=first,retain=False)
        rows=self.agent.reflections("Atlas compiler")
        self.assertEqual([r["insight"] for r in rows],[first])
        self.assertEqual(rows[0]["uses"],0)

    def replacement(self, retain):
        earlier="Check the Atlas compiler checksum first."
        self.lesson("Atlas compiler checksum 4.",thought=earlier)
        event=self.lesson("Atlas compiler checksum is now 5.",thought="Use version 5.",
                          expected=earlier,retain=retain,replace=True)
        cold=Agent(self.agent.path)
        self.assertEqual(bool(cold.open_observations([event])["items"]),retain)
        self.assertEqual(self.f.model.call_count,2)
        with cold.store() as db:
            rows=[tuple(row) for row in db.execute("SELECT insight,revised FROM agent_insights ORDER BY rowid")]
        self.assertEqual(rows,[(earlier,1),("Use version 5.",0)] if retain else [(earlier,0)])

    def test_replacing_a_reminder_does_not_invalidate_its_own_turn(self):
        self.replacement(True)

    def test_discarded_observation_cannot_retire_the_current_reminder(self):
        self.replacement(False)
