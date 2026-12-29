"""Natural aging is not deliberate erasure of learned experience."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory as memory, agent_recall
from studio.agent import Agent


class ReflectionDecay(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only")))

    def test_aged_low_detail_does_not_erase_high_abstraction_used_or_offered(self):
        for used in (False,True):
            with self.subTest(used=used):
                agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
                agent.memory(enabled=True)
                first=agent.remember("Compiler experiment one.")
                second=agent.remember("Independent second experiment.")
                now=1800000000
                with agent.store(write=True) as db:
                    def origins(key):
                        return dict(notes={key:memory.digest(memory._seed(db,key))})
                    memory._remember(db,"parent","personal",dict(topic="Compiler",insight="A low detail.",
                        summary="",importance=0,origins=origins(first),parents=[]),now)
                    card=memory._card(db,db.execute("SELECT * FROM agent_insights WHERE id='parent'").fetchone())
                    context=memory.Context(1,"personal","",cards=(card,),source=memory.encode(origins(second)))
                    draft=context.candidate(db,dict(topic="Compiler method",insight="Retain stable invariants.",
                        summary="Stable invariants.",importance="high",parents=[],used=[1] if used else []))
                    memory._remember(db,"child","personal",draft,now+6*memory.DAY)
                    self.assertIn("parent",db.execute("SELECT parents FROM agent_insights WHERE id='child'").fetchone()[0])
                    age=now+(27 if used else 21)*memory.DAY+1
                    memory.maintain(db,age)
                    self.assertIsNone(agent_recall.exact_record(db,"reflection:parent"))
                    learned=agent_recall.exact_record(db,"reflection:child")
                    self.assertIn("Retain stable invariants.",learned["text"])
                    self.assertEqual({r["id"] for r in learned["links"]},{first,second,"reflection:parent"})
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_insights").fetchone()[0],1)
                # Old ancestry can still be deliberately forgotten.
                self.assertEqual(agent.forget_reflection("parent"),1)
                self.assertEqual(agent.reflections(),[])

    def test_summary_replaces_original_detail_without_erasing_learned_concept(self):
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
        agent.memory(enabled=True)
        note=agent.remember("Compiler original event.")
        now=1800000000
        with agent.store(write=True) as db:
            origin=dict(notes={note:memory.digest(memory._seed(db,note))})
            memory._remember(db,"parent","personal",dict(topic="Compiler",
                insight="Original detailed result. "*20,summary="Retain the essential measurement.",
                importance=0,origins=origin,parents=[]),now)
            original=agent_recall.record_pin(db,"reflection:parent")
            memory._remember(db,"child","personal",dict(topic="Compiler method",
                insight="An enduring concept.",summary="",importance=2,parents=[],
                origins=dict(local_records={"reflection:parent":original})),now+6*memory.DAY)
            memory.maintain(db,now+7*memory.DAY+1)
            parent=agent_recall.exact_record(db,"reflection:parent")
            self.assertIn("Retain the essential measurement.",parent["text"])
            self.assertNotIn("Original detailed result.",parent["text"])
            self.assertNotEqual(agent_recall.record_pin(db,"reflection:parent"),original)
            self.assertIsNotNone(agent_recall.exact_record(db,"reflection:child"))
        self.assertEqual(agent.forget_reflection("parent"),2)
