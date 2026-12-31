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
        other=a.remember("Review the orchid order.")
        with a.store(write=True) as db:
            agent_memory._remember(db,key,"personal",dict(topic="Orchid inventory",insight="Check the order.",
                summary="",importance=1,parents=[],origins={"notes":{self.note:agent_store.digest("Check the orchid inventory.")}}),
                agent_local.now())
        self.sources={self.note:"note",other:"note",work:"work","reflection:"+key:"reflection"}

    def test_current_transfer_preserves_personal_identity_and_core_selection(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        before=self.agent.open_observations([self.note])["items"]
        self.agent.export(root/"transfer")
        restored=Agent.restore(root/"worker",root/"transfer")
        self.assertEqual(restored.open_observations([self.note])["items"],before)
        self.assertEqual(restored.memory(enabled=True,core=[self.note])["core"],[self.note])
        with restored.store() as db:
            reminders=agent_memory.conversation_query(db,"Orchid inventory",agent_local.now()).projection()["reminders"]
            self.assertEqual([(r["source_id"],r["source_kind"],r["audience"]) for r in reminders],
                             [(self.note,"note","agent_private")])

    def test_current_query_uses_the_same_private_reminders_as_a_message(self):
        from studio import agent_models
        a=self.agent
        a.memory(profile="Check current orders.")
        now=agent_local.now()
        with patch.object(agent_models,"complete",side_effect=AssertionError("No inference")),a.store() as db:
            prompt=dict(subject="Orchid",message="inventory")
            frame=agent_memory.conversation_query(db,"Orchid\ninventory",now)
            self.assertEqual(frame,agent_memory.conversation(db,prompt,now))
            self.assertTrue(frame.current(db))
            self.assertIn("Check current orders.",frame.profile)
            ids=[card["view"]["source_id"] for card in frame.cards]
            self.assertEqual(ids,[self.note,"reflection:"+agent_store.digest("inventory review")])
            other=agent_memory.conversation_query(db,"Ferry timetable",now)
            self.assertEqual([card["view"]["source_id"] for card in other.cards],[self.note])
            self.assertEqual(agent_memory.conversation_query(db,"",now),
                             agent_memory.conversation(db,{},now))
        a.memory(enabled=False)
        with a.store() as db:
            self.assertFalse(frame.current(db))
            self.assertIsNone(agent_memory.conversation_query(db,"Orchid inventory",now))

    def test_query_retains_exact_source_links_and_rechecks_them_independently(self):
        from dataclasses import replace
        from studio import agent_arrival, agent_inference, agent_messages, agent_observation_turn as attention
        a=self.agent
        with a.store(write=True) as db:
            agent_arrival.seed(db)
            db.execute("UPDATE arrival_link SET workspace=?,reference=?,id=1,state='placed',member='coordinator'",
                       ("a"*64,"b"*32))
            agent_inference.grant(db,a.actor,route="llama:test",private=True)
            agent_messages._store_observations(db,agent_messages._scope(db),[
                dict(id=i,at=i,name="Owner",sender="owner",thread="dm:coordinator",kind="message",
                     title="Schedule",text=f"Ferry timetable revision {i}.") for i in (1,2)])
            ids=[item["id"] for item in attention.observations(db,a,["studio_chat"])]
        a.continuation(dict(route="llama:test",effort="low",steps=2,budget_micros=0,
                            observation_sources=["studio_chat"]))
        a.consume_observations(ids)
        now=agent_local.now()
        with a.store() as db:
            frame=agent_memory.conversation_query(db,"Ferry timetable",now)
            self.assertEqual(frame,agent_memory.conversation(db,dict(message="Ferry timetable"),now))
            self.assertTrue(frame.current(db))
            self.assertCountEqual([c["view"]["source_id"] for c in frame.cards],[self.note,*ids])
        a.consume_observations(ids[:1],retain=False)
        with a.store() as db:
            self.assertFalse(frame.current(db))
            self.assertCountEqual([c["view"]["source_id"] for c in frame.cards
                                   if replace(frame,cards=(c,)).current(db)],[self.note,ids[1]])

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

    def test_selected_pages_preserve_their_view_and_full_source_pins(self):
        a=self.agent
        for ids in ([],list(self.sources)):
            selector=dict(query="",cursor="",open=ids)
            with self.subTest(exact=bool(ids)),a.store() as db:
                fresh,pin=agent_recall.capture_page(db,a,selector)
                self.assertEqual(pin["labels"],[["audience"] for _ in fresh["items"]])
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),fresh)
                self.assertEqual({r["audience"] for r in fresh["items"]},{"agent_private"})
                # The source digest covers the full record. The view digest
                # includes derived audience labels and any ranked excerpt.
                def source_stamp(key):
                    record=agent_recall.exact_record(db,key,a)
                    return agent_store.digest({k:v for k,v in record.items() if k!="audience"})
                rows=[[r["id"],source_stamp(r["id"])] for r in fresh["items"]]
                self.assertEqual((pin["rows"],pin["view"]),(rows,agent_store.digest(fresh)))
                prior=dict(pin)
                prior.pop("labels")
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,a,selector,prior)
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(self.note,))
        with a.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,pin)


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
            saved=dict(page,items=[*page["items"][:2],{k:v for k,v in page["items"][2].items() if k!="audience"}])
            with patch.object(agent_recall,"model_page",return_value=saved):
                _,prior=agent_recall.capture_page(db,a,selector)
            self.assertEqual(agent_recall.restore_page(db,a,selector,prior),saved)
            # A prior genuine presentation keeps its exact room audiences
            # without displaying a link acquired later.
            earlier=dict(saved,items=[{k:v for k,v in row.items() if k!="supersedes"} for row in saved["items"]])
            with patch.object(agent_recall,"model_page",return_value=earlier):
                _,previous=agent_recall.capture_page(db,a,selector)
            self.assertEqual(agent_recall.restore_page(db,a,selector,previous),earlier)
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,dict(pin,labels=prior["labels"]))
            for row in page["items"][:2]:
                self.assertNotEqual(agent_recall._record_stamp(row),
                                    agent_recall._record_stamp(dict(row,audience="agent_private")))
