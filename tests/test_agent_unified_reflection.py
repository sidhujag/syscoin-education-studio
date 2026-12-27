"""One private insight cache and the original source receipts across local attention."""
import json
from unittest import TestCase
from unittest.mock import patch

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

    def lesson(self, text, *, thought, expected=None, retain=True):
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
                       summary="Compare Atlas checksums.",importance="normal",aspect="lesson",
                       feeling="",performance=None,replaces=0,parents=[],used=[1] if expected else [])
            fields=kw["schema"]["properties"]["reflection"]["properties"]
            return self.f.choice("answer","Local consideration complete.",
                consider=[dict(id=row["id"],retain=retain)],
                reflection={k:v for k,v in draft.items() if k in fields})
        self.f.model.side_effect=decide
        self.assertEqual(self.f.wake(),"completed")
        return ids[0]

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

    def test_unretained_new_source_cannot_commit_a_new_synthesis(self):
        first="Check the Atlas compiler checksum first."
        self.lesson("Atlas compiler checksum 4.",thought=first)
        self.lesson("Atlas compiler checksum is now 5.",thought="Use version 5.",expected=first,retain=False)
        rows=self.agent.reflections("Atlas compiler")
        self.assertEqual([r["insight"] for r in rows],[first])
        self.assertEqual(rows[0]["uses"],0)
