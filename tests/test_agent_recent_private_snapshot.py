"""The ambient private history reuses the exact read snapshot, never the next call."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from studio.agent import Agent
from studio import agent_context, agent_memory, agent_recall, agent_store


class RecentPrivateSnapshot(TestCase):
    def setUp(self):
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        self.agent.memory(enabled=True)
        self.db=self.enterContext(agent_store.database(self.agent.path,detached=True))
        self.db.execute("INSERT INTO memories(id,text,provenance,created) VALUES('note1','Synthetic original evidence.','personal',1)")
        self.note=agent_store.digest("Synthetic original evidence.")
        retired=agent_store.digest(["reflection","retired-0"])
        for i,key in enumerate(("lesson0","lesson1","lesson2","lesson3",retired)):
            self.assertTrue(agent_memory._remember(self.db,key,"personal",
                dict(topic=f"Finding {i}",insight=f"Independent synthetic thought {i}.",
                     summary="",importance=1,origins=dict(notes={"note1":self.note}),
                     parents=["lesson0"] if i==1 else [],terms=[agent_store.digest("finding")[:16]]),10+i))
        # A paid ordinary result with a retired input may retain empty
        # own_context; the completed audit survives its retired cognition.
        self.db.executemany("INSERT INTO agent_model_runs VALUES("+",".join("?" for _ in range(31))+",0)",
            ((self.agent.actor,f"retired-{i}",agent_store.digest([i]),"fictional","ordinary","own",
              "llama:local-native","","private","[]",0,"{}",f"usage-{i}",1,2,"completed","",
              f"Private result {i}",'{"own_retired":1,"own_context":{}}',
              1,24,5,0,0,0,"",None,None,None,1,0) for i in range(8000)))
        self.db.commit()

    def read(self,*,excluded=(),transaction=True,agent=None):
        scans=[]
        def trace(sql):
            if "SELECT request_id" in sql and "own_retired" in sql:
                scans.append(sql)
        if transaction:
            self.db.execute("BEGIN")
        self.db.set_trace_callback(trace)
        before=self.db.total_changes
        try:
            origins={}
            skipped={}
            rows=list(agent_context._personal(self.db,agent or self.agent,("reflection",),
                                             set(excluded),origins,skipped))
            self.assertEqual(self.db.total_changes,before)
            return rows,origins,skipped,len(scans)
        finally:
            self.db.set_trace_callback(None)
            if transaction:
                self.db.rollback()

    def test_retired_archive_once_per_snapshot_exact_pins(self):
        expected={f"reflection:lesson{i}":agent_context.private_pin(
            self.db,self.agent,("reflection",),f"reflection:lesson{i}") for i in range(4)}
        self.assertTrue(all(expected.values()))
        rows,origins,skipped,scans=self.read()
        self.assertEqual([row["id"] for row,_ in rows],["reflection:lesson3","reflection:lesson2"])
        self.assertEqual([pin for row,pin in rows],[expected[row["id"]] for row,_ in rows])
        self.assertEqual(origins,{f"reflection:lesson{i}":{"note1"} for i in (1,2,3)})
        self.assertEqual(skipped,{"reflection:lesson1":expected["reflection:lesson1"].stamp})
        self.assertNotIn("Private result",str(rows))
        with self.subTest(kind="current"):
            self.assertEqual(scans,1)
        rows,origins,skipped,scans=self.read(excluded=("reflection:lesson3","reflection:lesson2"))
        self.assertEqual([row["id"] for row,_ in rows],["reflection:lesson1","reflection:lesson0"])
        self.assertEqual([pin for row,pin in rows],[expected[row["id"]] for row,_ in rows])
        self.assertEqual(origins,{f"reflection:lesson{i}":{"note1"} for i in (0,1)})
        self.assertEqual(skipped,{})
        with self.subTest(kind="excluded"):
            self.assertEqual(scans,1)

    def test_actual_recent_context_reuses_retired_archive_in_full_agent_store(self):
        for excluded,expected_scans,omitted in (((),2,True),
                (("reflection:lesson3","reflection:lesson2"),1,False)):
            with self.subTest(excluded=excluded):
                expected,_,_,_=self.read(excluded=excluded)
                scans=[]
                def trace(sql):
                    if "SELECT request_id" in sql and "own_retired" in sql:
                        scans.append(sql)
                with self.agent.store() as db:
                    self.assertTrue(db.in_transaction)
                    before=db.total_changes
                    db.set_trace_callback(trace)
                    try:
                        rows,more=agent_context.recent(db,self.agent,("reflection",),exclude=excluded)
                    finally:
                        db.set_trace_callback(None)
                    self.assertEqual(db.total_changes,before)
                self.assertEqual([(row["body"],row["body_stamp"]) for row in rows],expected)
                self.assertEqual(more,omitted)
                self.assertEqual(len(scans),expected_scans)

    def test_nontransaction_and_new_transaction_never_retain_proof(self):
        current=self.read()[:3]
        detached=self.read(transaction=False)
        self.assertEqual(detached[:3],current)
        self.assertGreater(detached[3],1)
        other=SimpleNamespace(identity="c"*32,actor=self.agent.actor,path=None)
        self.assertEqual(self.read(agent=other)[:3],([],{},{}))
        self.db.execute("UPDATE memories SET text='Changed evidence' WHERE id='note1'")
        self.db.commit()
        self.assertEqual(self.read()[:3],([],{},{}))
