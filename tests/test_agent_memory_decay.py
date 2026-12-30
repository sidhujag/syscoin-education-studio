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

    def test_same_learned_conclusion_retains_distinct_parent_derivations(self):
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
        agent.memory(enabled=True)
        note=agent.remember("Compiler calibration experiment.")
        now=1800000000
        with agent.store(write=True) as db:
            direct=dict(notes={note:memory.digest(memory._seed(db,note))})
            def learn(key, insight, origins, at=now):
                memory._remember(db,key,"personal",dict(topic="Compiler",insight=insight,
                    summary="",importance=2,origins=origins,parents=[]),at)
            learn("parent-a","Calibration observation A.",direct)
            learn("parent-b","Calibration observation B.",direct)
            def derived(*keys):
                links={"reflection:"+key:agent_recall.record_pin(db,"reflection:"+key) for key in keys}
                self.assertTrue(all(links.values()))
                return dict(local_records=links)
            conclusion="Retain the validated calibration."
            learn("child-a",conclusion,derived("parent-a"))
            learn("child-b",conclusion,derived("parent-b"))
            rows=list(db.execute("SELECT id,parents,origins FROM agent_insights WHERE insight=? ORDER BY id",(conclusion,)))
            self.assertEqual([r["id"] for r in rows],["child-a","child-b"])
            self.assertEqual(rows[0]["origins"],rows[1]["origins"])
            self.assertEqual([r["parents"] for r in rows],['["parent-a"]','["parent-b"]'])
            self.assertEqual(agent_recall.exact_record(db,"reflection:child-b")["links"],
                [dict(id="reflection:parent-b",relation="parent"),dict(id=note,relation="source")])
            learn("child-a-repeat",conclusion,derived("parent-a"),now+1)
            self.assertEqual(db.execute("SELECT last_used FROM agent_insights WHERE id='child-a'").fetchone()[0],now+1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id='child-a-repeat'").fetchone())
        cold=Agent(agent.path)
        self.assertEqual(cold.forget_reflection("parent-a"),2)
        with cold.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,"reflection:child-a"))
            self.assertIn(conclusion,agent_recall.exact_record(db,"reflection:child-b")["text"])
            self.assertIsNotNone(agent_recall.exact_record(db,"reflection:parent-b"))
            self.assertIsNotNone(agent_recall.exact_record(db,note))

    def test_same_parent_set_reinforces_without_reordering_links(self):
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
        agent.memory(enabled=True)
        note=agent.remember("Compiler calibration experiment.")
        now=1800000000
        with agent.store(write=True) as db:
            direct=dict(notes={note:memory.digest(memory._seed(db,note))})
            def learn(key, insight, origins, at=now, parents=()):
                memory._remember(db,key,"personal",dict(topic="Compiler",insight=insight,
                    summary="",importance=2,origins=origins,parents=list(parents)),at)
            learn("parent-a","Observation A.",direct)
            learn("parent-b","Observation B.",direct)
            pins={key:agent_recall.record_pin(db,"reflection:"+key) for key in ("parent-a","parent-b")}
            self.assertTrue(all(pins.values()))
            def origins(order):
                return dict(local_records={"reflection:"+key:pins[key] for key in order})
            learn("child","One conclusion.",origins(("parent-b","parent-a")),parents=("parent-b","parent-a"))
            learn("child-repeat","One conclusion.",origins(("parent-a","parent-b")),now+1,parents=("parent-a","parent-b"))
            row,=db.execute("SELECT id,parents,last_used FROM agent_insights WHERE insight='One conclusion.'")
            self.assertEqual(tuple(row),("child",'["parent-b","parent-a"]',now+1))
            links=agent_recall.exact_record(db,"reflection:child")["links"]
            self.assertEqual([r["id"] for r in links],["reflection:parent-b","reflection:parent-a",note])
            learn("direct","Unlinked conclusion.",direct)
            learn("direct-repeat","Unlinked conclusion.",direct,now+2)
            row,=db.execute("SELECT id,parents,last_used FROM agent_insights WHERE insight='Unlinked conclusion.'")
            self.assertEqual(tuple(row),("direct","[]",now+2))
