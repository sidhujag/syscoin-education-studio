"""Private local records label their audience without changing source receipts."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_local, agent_memory, agent_recall, agent_store
from studio.agent import Agent


class PrivateAudience(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        self.agent=a=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Hazel")
        self.note=a.remember("Check the orchid inventory.")
        work=a.goal("Which package failed?",text="The orchid package failed.")
        self.assertEqual(a.run(goal=work,steps=5,route="local:extractive")["state"],"completed")
        a.memory(enabled=True,core=[self.note])
        key=agent_store.digest("inventory review")
        with a.store(write=True) as db:
            db.execute("INSERT INTO memories VALUES(?,?,?,?)",
                       ("imported","Review the orchid order.","personal-note:1",agent_local.now()))
            agent_memory._remember(db,key,"personal",dict(topic="Orchid inventory",insight="Check the order.",
                summary="",importance=1,parents=[],origins={"notes":{self.note:agent_store.digest("Check the orchid inventory.")}}),
                agent_local.now())
        self.sources={self.note:"note","imported":"transferred note",work:"work","reflection:"+key:"reflection"}

    def test_private_history_exact_opens_and_reminders_keep_source_provenance(self):
        a=self.agent
        page=a.history(limit=2)["personal"]
        items=page["items"]+a.history(limit=2,cursor=page["cursor"])["personal"]["items"]
        opened=a.open_observations(list(self.sources))["items"]
        for rows in (items,opened):
            self.assertEqual({r["id"]:r["source"] for r in rows},self.sources)
            self.assertEqual({r["audience"] for r in rows},{"agent_private"})
        reflection=next(r for r in opened if r["source"]=="reflection")
        self.assertEqual(reflection["links"],[dict(id=self.note,relation="source")])
        reviewed,=a.reflections("orchid")
        self.assertEqual(reviewed["audience"],"agent_private")
        with a.store() as db:
            frame=agent_memory.conversation(db,dict(message="Orchid inventory"),agent_local.now())
            reminders=frame.projection()["reminders"]
            self.assertEqual({r["source_kind"] for r in reminders},{"note","reflection"})
            self.assertEqual({r["audience"] for r in reminders},{"agent_private"})

    def test_old_and_new_selected_pages_preserve_the_original_view_and_source_pins(self):
        a=self.agent
        for ids in ([],list(self.sources)):
            selector=dict(query="",cursor="",open=ids)
            with self.subTest(exact=bool(ids)),a.store() as db:
                fresh,pin=agent_recall.capture_page(db,a,selector)
                self.assertEqual(pin["labels"],["audience"])
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),fresh)
                self.assertEqual({r["audience"] for r in fresh["items"]},{"agent_private"})
                # Reconstruct the original digests independently, before private
                # records had an audience. Ranked reflections omit exact links.
                def original(record):
                    return {k:v for k,v in record.items() if k!="audience"}
                old=dict(fresh,items=[original(r) for r in fresh["items"]])
                old_rows=[[r["id"],agent_store.digest(original(agent_recall.exact_record(db,r["id"],a)))]
                          for r in old["items"]]
                old_view=agent_store.digest([agent_store.digest(r) for r in old["items"]])
                self.assertEqual((pin["rows"],pin["view"]),(old_rows,old_view))
                prior=dict(pin,labels=[],rows=old_rows,view=old_view)
                self.assertEqual(agent_recall.restore_page(db,a,selector,prior),old)
                prior.pop("labels")
                self.assertEqual(agent_recall.restore_page(db,a,selector,prior),old)
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(self.note,))
        with a.store() as db:
            for saved in (pin,prior):
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,a,selector,saved)


class SharedAudience(TestCase):
    def test_signed_direct_and_group_audiences_remain_bound_on_mixed_history_pages(self):
        from tests.borrowed_fixture import setup_fixture
        from tests.test_agent_unified_experience import UnifiedExperience
        fixture=setup_fixture(self,UnifiedExperience())
        dm,_,group=fixture.seed_shared()
        a=fixture.agent
        note=a.remember("Check workshop notes.")
        with a.store() as db:
            rows=agent_recall.page(db,"",agent=a,limit=20)["items"]
            ids=[next(r["id"] for r in rows if r["id"].startswith(f"studio_chat:{n}:")) for n in (dm,group)]
            selector=dict(query="",cursor="",open=[*ids,note])
            page,pin=agent_recall.capture_page(db,a,selector)
            self.assertEqual([r["audience"] for r in page["items"]],["direct","group","agent_private"])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
            self.assertIn("supersedes",page["items"][1])
            # Removing only the private note's derived audience must not
            # change any part of either shared observation.
            labels=[key for key in pin["labels"] if key!="audience"]
            saved=agent_recall.restore_page(db,a,selector,dict(pin,labels=labels))
            self.assertEqual(saved["items"][:2],page["items"][:2])
            self.assertNotIn("audience",saved["items"][2])
            # A page saved before predecessor links keeps both audiences
            # and its original direction-only display.
            legacy=agent_recall.restore_page(db,a,selector,dict(pin,labels=["direction"]))
            self.assertEqual(legacy["items"],[{k:v for k,v in row.items() if k!="supersedes"}
                                             for row in saved["items"]])
            for row in page["items"][:2]:
                self.assertNotEqual(agent_recall._record_stamp(row),
                                    agent_recall._record_stamp(dict(row,audience="agent_private")))
