"""The raw iterative writer checks retired reflection producers once per snapshot."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_memory as memory, agent_recall, agent_store
from studio.agent import Agent


class ContextRetirementMemo(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker", "Local reader")
        self.agent.memory(enabled=True)
        self.keys={key:memory.digest(["reflection",key]) for key in ("recent-a","recent-b","parent")}
        self.pin=memory.digest({})
        self.parents={self.keys["parent"]:self.pin}
        self.recent={"reflection:"+self.keys[key]:self.pin for key in ("recent-a","recent-b")}
        with self.agent.store(write=True) as db:
            agent_inference.install(db)
            def model(key, retired=True, actor=self.agent.actor):
                context={"own_context":{}}
                if retired:
                    context["own_retired"]=1
                return (actor,key,"Local check","ordinary","private",0,100,"completed",
                        "Fictional words.",agent_store.encode(context),"usage-"+actor+"-"+key,"[]")
            db.executemany("""INSERT INTO agent_model_runs(actor,request_id,objective,kind,scope,delegate,
                started,state,text,proposed,usage_ref,tools) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                [model("archive-"+str(i)) for i in range(8001)]+
                [model(key,False) for key in self.keys]+[model("recent-a",actor="other")])
            for key in self.keys.values():
                db.execute("""INSERT INTO agent_insights(id,scope,topic,insight,summary,importance,created,last_used,uses,stage,origins,parents,terms,prior,revised)
                    VALUES(?, 'personal','Review','Review evidence.','',1,100,100,0,0,'{}','[]','[]','',0)""",(key,))
            db.execute("ANALYZE")

    def read(self, db, *, parents=None, recent=None, memo=None):
        sql=[]; blocks=0
        def progress():
            nonlocal blocks
            blocks+=1
            return 0
        before=db.total_changes
        db.set_trace_callback(sql.append)
        db.set_progress_handler(progress,100)
        try:
            with patch.object(memory,"digest",wraps=memory.digest) as hashed:
                result=memory._context_cards(db,{} if memo is None else memo,
                    self.parents if parents is None else parents, {},
                    recent=self.recent if recent is None else recent)
                count=sum(isinstance(c.args[0],list) and len(c.args[0])==2 and c.args[0][0]=="reflection"
                          for c in hashed.call_args_list)
        finally:
            db.set_trace_callback(None)
            db.set_progress_handler(None,0)
        self.assertEqual(db.total_changes,before)
        return result,count,sum("own_retired" in statement for statement in sql),blocks

    def retire(self, db, key):
        self.assertEqual(db.execute("""UPDATE agent_model_runs
            SET proposed=json_set(proposed,'$.own_retired',1) WHERE actor=? AND request_id=?""",
            (self.agent.actor,key)).rowcount,1)

    def test_raw_writer_reuses_only_this_snapshot(self):
        with self.agent.store(write=True) as db:
            self.assertIs(db.in_transaction,True)
            self.assertNotIsInstance(db,agent_recall._RecallRead)
            expected=[dict(key=self.keys["parent"],origins={})]
            result,hashes,queries,blocks=self.read(db)
            self.assertEqual(result,expected)
            self.assertEqual((hashes,queries),(8001,1))
            self.assertEqual(self.read(db,parents={})[:3],([],8001,1))
            self.assertEqual(self.read(db,memo=agent_recall._ContextMemo(direct=True))[:3],(expected,8001,1))
            self.assertEqual(self.read(db,parents={},recent={})[:3],([],0,0))
            self.retire(db,"parent")
            self.assertEqual(self.read(db)[:3],(None,8002,1))
            self.retire(db,"recent-b")
            self.assertEqual(self.read(db,parents={})[:3],(None,8003,1))
            self.assertEqual(self.read(db,recent={"reflection:"+self.keys["recent-a"]:"bad"})[:3],(None,8003,1))
            self.assertEqual(self.read(db,recent={"reflection:missing":self.pin})[:3],(None,0,0))

    def test_detached_reader_keeps_rechecking_current_retirement(self):
        # There is no repeatable snapshot for a detached connection. The
        # second reflection may have been retired since the first lookup.
        with agent_store.database(self.agent.path,detached=True) as db:
            self.assertIs(db.in_transaction,False)
            self.assertEqual(self.read(db)[:3],([dict(key=self.keys["parent"],origins={})],24003,3))
            original=memory._retired_reflections
            count=0
            def retire_between_reads(connection):
                nonlocal count
                hidden=original(connection)
                count+=1
                if count==1:
                    with self.agent.store(write=True) as writer:
                        self.retire(writer,"recent-b")
                return hidden
            with patch.object(memory,"_retired_reflections",side_effect=retire_between_reads):
                self.assertIsNone(memory._context_cards(db,{},self.parents,{},recent=self.recent))
            self.assertEqual(count,2)
