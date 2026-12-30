"""Complete ordered memory source associations use the existing source cursor."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory as memory, agent_recall, agent_store
from studio.agent import Agent


class AssociationPaging(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
        self.agent.memory(enabled=True)

    def test_many_exact_links_and_unicode_text_keep_order_and_sibling(self):
        agent=self.agent
        note=agent.remember("An original note.")
        sibling=agent.remember("Unicode long note. "+"界✨"*1400+" terminal")
        with agent.store(write=True) as db:
            origins=dict(notes={note:memory.digest(memory._seed(db,note))})
            parents=[]
            for i in range(96):
                key=memory.digest(["source",i])
                parents.append(key)
                memory._remember(db,key,"personal",dict(topic=f"Source {i}",insight="A separate detail.",
                    summary="",importance=2,parents=[],origins=origins),1)
            memory._remember(db,"child","personal",dict(topic="界"*46,insight="雪"*210,
                summary="",importance=2,parents=parents,origins=origins),2)
            reflection="reflection:child"
            expected=agent_recall.exact_record(db,reflection,agent)
            self.assertEqual(len(expected["links"]),97)
            self.assertGreater(len(agent_store.encode(expected).encode()),agent_recall._BUDGET)
        for ids in ([reflection],[reflection,sibling],[sibling,reflection]):
            with self.subTest(ids=ids):
                selector=dict(query="",cursor="",open=ids)
                rows={key:[] for key in ids}
                with agent.store() as db:
                    originals={key:agent_recall.exact_record(db,key,agent) for key in ids}
                    for _ in range(6):
                        found,pin=agent_recall.capture_page(db,agent,selector)
                        self.assertLessEqual(len(agent_store.encode(found).encode()),agent_recall._BUDGET)
                        self.assertEqual(agent_recall.restore_page(db,agent,selector,pin),found)
                        for item in found["items"]:
                            rows[item["id"]].append(item)
                        if not found.get("cursor"):
                            break
                        selector["cursor"]=found["cursor"]
                self.assertFalse(found.get("cursor"))
                for key in ids:
                    source=originals[key]
                    self.assertEqual("".join(item["text"] for item in rows[key]),source["text"])
                    self.assertEqual([link for item in rows[key] for link in item.get("links",[])],
                                     source.get("links",[]))
                    previous=0
                    for item in rows[key]:
                        self.assertEqual(item["source"],source["source"])
                        if len(rows[key])>1:
                            self.assertEqual(item["range"][0],previous)
                            previous=item["range"][1]
                    if len(rows[key])>1:
                        self.assertEqual(previous,len(source["text"])+len(source.get("links",[])))
        # An actual change to the ordered associations changes the original
        # source, not only its displayed text. Neither cursor nor pin may
        # silently switch to the different source.
        first_selector=dict(query="",cursor="",open=[reflection])
        with agent.store() as db:
            first,pin=agent_recall.capture_page(db,agent,first_selector)
            self.assertTrue(first.get("cursor"))
        with agent.store(write=True) as db:
            db.execute("UPDATE agent_insights SET parents=? WHERE id='child'",
                       (memory.encode(parents[::-1]),))
        with agent.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.model_page(db,agent,dict(first_selector,cursor=first["cursor"]))
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,agent,first_selector,pin)

    def test_capacity_eviction_can_expand_associations_without_hiding_high_conclusion(self):
        agent=self.agent
        note=agent.remember("Original source remains.")
        with agent.store(write=True) as db:
            origins=dict(notes={note:memory.digest(memory._seed(db,note))})
            previous=None
            for i in range(96):
                key=memory.digest(["ancestor",i])
                memory._remember(db,key,"personal",dict(topic=f"Detail {i}",insight="Prior detail.",
                    summary="",importance=0,parents=[previous] if previous else [],origins=origins),1)
                previous=key
            memory._remember(db,"child","personal",dict(topic="Combined",insight="High abstraction.",
                summary="",importance=2,parents=[previous],origins=origins),2)
            with patch.object(memory,"CAPACITY",1):
                memory.compact(db,2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_insights").fetchone()[0],1)
            expected=agent_recall.exact_record(db,"reflection:child",agent)
            self.assertEqual(len(expected["links"]),97)
            selector=dict(query="",cursor="",open=["reflection:child"])
            recovered=[]
            for _ in range(6):
                found,pin=agent_recall.capture_page(db,agent,selector)
                self.assertEqual(agent_recall.restore_page(db,agent,selector,pin),found)
                recovered.extend(link for row in found["items"] for link in row["links"])
                if not found.get("cursor"):
                    break
                selector["cursor"]=found["cursor"]
            self.assertFalse(found.get("cursor"))
            self.assertEqual(recovered,expected["links"])
        self.assertEqual(agent.forget_reflection(memory.digest(["ancestor",0])),1)
        self.assertEqual(agent.reflections(),[])
