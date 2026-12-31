"""Retained managed session receipts seek opaque handles without exposing nonces."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_managed as managed, agent_session_controls as controls, agent_store
from studio.agent import Agent


class SessionHandleIndex(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.dict("os.environ",STUDIO_TEST_HANDLE_KEY="synthetic-fake-session-credential",
                                     OPENAI_CUSTOM_HEADERS=""))
        self.enterContext(patch.object(managed,"find_spec",return_value=True))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Local reader")
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route="openai:gpt-6.3-astra",key_env="STUDIO_TEST_HANDLE_KEY",
                     private=True,calls=10,budget_micros=1000000,input_rate=1000,output_rate=1000,tools=[managed.TOOL])
        self.entry,=managed.menu(self.agent)
        self.args=dict(brief="Check 2+2.",cents=1)
        # Real reservation/usage creation, never invoke the provider step.
        self.job,created=self.reserve("fixture")
        self.assertTrue(created)
        self.assertEqual(self.job["state"],"unknown")

    def reserve(self, operation):
        return managed._reserve(self.agent,self.entry,"Fictional arithmetic check",self.args,
                                operation,lambda db:True)

    def settle_fixture(self):
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET state='completed',cost=0 WHERE request_id=?",(self.job["request"],))

    def add_rows(self, db, records):
        handles=any(row[1]=="handle" for row in db.execute("PRAGMA table_info(agent_sandboxes)"))
        if handles:
            db.executemany("""INSERT INTO agent_sandboxes(request,nonce,handle,generation,epoch,position,cents,due,lease)
                VALUES(?,?,?,'fixture',1,0,1,0,'')""",((managed._request(op),nonce,handle) for op,nonce,handle,_,_ in records))
        else:
            db.executemany("""INSERT INTO agent_sandboxes(request,nonce,generation,epoch,position,cents,due,lease)
                VALUES(?,?,'fixture',1,0,1,0,'')""",((managed._request(op),nonce) for op,nonce,_,_,_ in records))
        db.executemany("""INSERT INTO agent_model_runs(actor,request_id,kind,payer,route,effort,scope,usage_ref,started,state,cost)
            VALUES(?,?,'sandbox','self','fixture','low','private',?,?,'completed',10)""",
            ((actor,managed._request(op),"usage-"+op,i) for op,_,_,actor,i in records))

    def record(self, op, nonce, i, *, actor=None, handle=None):
        return (op,nonce,handle or agent_store.digest(nonce)[:32],actor or self.agent.actor,i)

    def measure(self, operation):
        original=self.agent.store
        sql=[];ticks=[]
        @contextmanager
        def read(*args,**kwargs):
            with original(*args,**kwargs) as db:
                before=db.total_changes
                db.execute("PRAGMA query_only=ON")
                db.set_trace_callback(sql.append)
                db.set_progress_handler(lambda: ticks.append(1) or 0,100)
                try: yield db
                finally:
                    db.set_trace_callback(None);db.set_progress_handler(None,0)
                    self.assertEqual(db.total_changes,before)
        module,name=(managed,"_handle") if hasattr(managed,"_handle") else (controls,"digest")
        with patch.object(self.agent,"store",side_effect=read),patch.object(module,name,wraps=getattr(module,name)) as hashed:
            result=controls.status(self.agent,operation)
        self.assertFalse(any(q.lstrip().upper().startswith(("INSERT","UPDATE","DELETE","CREATE","ALTER")) for q in sql))
        return result,hashed.call_count,len(ticks)

    def test_sparse_exact_handle_read_does_not_walk_retained_sessions(self):
        self.settle_fixture()
        records=[self.record(f"operation-{i}",f"{i:032x}",i+100) for i in range(12000)]
        with self.agent.store(write=True) as db:
            self.add_rows(db,records)
        for analyzed in (False,True):
            if analyzed:
                with self.agent.store(write=True) as db:
                    db.execute("ANALYZE")
            for op,nonce,handle,_,_ in (records[0],records[-1]):
                with self.subTest(op=op,analyzed=analyzed):
                    expected=controls.status(self.agent,op)
                    actual,hashes,blocks=self.measure(handle)
                    self.assertEqual(actual,expected)
                    self.assertEqual(actual["job"],handle)
                    self.assertNotIn(nonce,str(actual))
                    self.assertLessEqual(hashes,2)
                    self.assertLessEqual(blocks,40)
            with self.subTest(op="missing",analyzed=analyzed):
                miss,hashes,blocks=self.measure("f"*32)
                self.assertEqual(miss,dict(state="held"))
                self.assertLessEqual(hashes,1)
                self.assertLessEqual(blocks,40)
            direct,hashes,blocks=self.measure(records[-1][0])
            self.assertEqual(direct["job"],records[-1][2])
            self.assertEqual(hashes,1)
            self.assertLessEqual(blocks,40)

    def test_real_creation_opaque_receipt_and_rollback(self):
        expected=agent_store.digest(self.job["nonce"])[:32]
        direct=controls.status(self.agent,"fixture")
        self.assertEqual(direct,controls.status(self.agent,expected))
        self.assertEqual(direct["job"],expected)
        self.assertNotIn(self.job["nonce"],str(direct))
        duplicate,created=self.reserve("fixture")
        self.assertFalse(created)
        self.assertEqual(duplicate["nonce"],self.job["nonce"])
        with self.agent.store() as db:
            if hasattr(managed,"_handle"):
                self.assertEqual(db.execute("SELECT handle FROM agent_sandboxes WHERE request=?",(self.job["request"],)).fetchone()[0],expected)
                index=next(row for row in db.execute("PRAGMA index_list(agent_sandboxes)") if row[1]=="agent_sandbox_handle")
                self.assertEqual(index[2],0,"Derived handles must not silently reject a collision.")
        self.settle_fixture()
        original=ai._record
        def abort(db,actor,request):
            original(db,actor,request)
            raise RuntimeError("Abort whole creation.")
        with patch.object(ai,"_record",side_effect=abort),self.assertRaises(RuntimeError):
            self.reserve("rolled-back")
        self.assertEqual(controls.status(self.agent,"rolled-back"),dict(state="held"))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_sandboxes").fetchone()[0],1)
        second,created=self.reserve("rolled-back")
        self.assertTrue(created)
        self.assertEqual(controls.status(self.agent,agent_store.digest(second["nonce"])[:32]),
                         controls.status(self.agent,"rolled-back"))

    def test_current_store_cold_reopen_preserves_both_exact_handles(self):
        path=self.agent.path
        identity,actor=self.agent.identity,self.agent.actor
        first_handle=agent_store.digest(self.job["nonce"])[:32]
        first=controls.status(self.agent,first_handle)
        self.assertEqual(first["state"],"unknown")
        self.agent=Agent(path)
        self.assertEqual((self.agent.identity,self.agent.actor),(identity,actor))
        self.assertEqual(controls.status(self.agent,first_handle),first)
        self.assertEqual(controls.status(self.agent,"fixture"),first)
        old,created=self.reserve("fixture")
        self.assertFalse(created)
        self.assertEqual(old["nonce"],self.job["nonce"])
        self.assertIsNone(self.reserve("second"))
        # Record a known synthetic terminal receipt using the same local
        # accounting writer. No provider step is ever invoked.
        self.settle_fixture()
        with self.agent.store(write=True) as db:
            ai._record(db,actor,self.job["request"])
        first=controls.status(self.agent,first_handle)
        self.assertEqual(first["state"],"completed")
        second,created=self.reserve("second")
        self.assertTrue(created)
        second_handle=agent_store.digest(second["nonce"])[:32]
        self.assertNotEqual(first_handle,second_handle)
        fresh=controls.status(self.agent,second_handle)
        self.agent=Agent(path)
        self.assertEqual((self.agent.identity,self.agent.actor),(identity,actor))
        self.assertEqual(controls.status(self.agent,"fixture"),first)
        self.assertEqual(controls.status(self.agent,first_handle),first)
        self.assertEqual(controls.status(self.agent,"second"),fresh)
        self.assertEqual(controls.status(self.agent,second_handle),fresh)
        repeat,created=self.reserve("second")
        self.assertFalse(created)
        self.assertEqual(repeat["nonce"],second["nonce"])
        for receipt in (first,fresh,controls.status(self.agent)):
            for nonce in (self.job["nonce"],second["nonce"]):
                self.assertNotIn(nonce,str(receipt))
        with self.agent.store() as db:
            self.assertEqual(set(map(tuple,db.execute("SELECT request,handle FROM agent_sandboxes"))),
                             {(self.job["request"],first_handle),(second["request"],second_handle)})
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE actor=?",(actor,)).fetchone()[0],2)
            self.assertEqual(tuple(ai._window(db,"self",managed.agent_local.now())),(2,10000,1))

    def test_exact_actor_scope_and_direct_name_ambiguity(self):
        self.settle_fixture()
        other=self.record("foreign-job","a"*32,10,actor="foreign-actor")
        alias=self.record("alias-job","b"*32,11)
        direct=self.record(alias[2],"c"*32,12)
        same_nonce="d"*32
        same_handle=agent_store.digest(same_nonce)[:32]
        same=self.record(same_handle,same_nonce,13)
        with self.agent.store(write=True) as db:
            self.add_rows(db,[other,alias,direct,same])
        self.assertEqual(controls.status(self.agent,other[2]),dict(state="held"))
        self.assertEqual(controls.status(self.agent,other[0]),dict(state="held"))
        self.assertEqual(controls.status(self.agent,alias[2]),dict(state="held"))
        self.assertEqual(controls.status(self.agent,alias[0])["job"],alias[2])
        self.assertEqual(controls.status(self.agent,direct[2])["job"],direct[2])
        self.assertEqual(controls.status(self.agent,same_handle)["job"],same_handle)

    def test_two_same_actor_aliases_are_held_but_foreign_collision_is_not(self):
        self.settle_fixture()
        collision="e"*32
        nonces=("1"*32,"2"*32,"3"*32)
        original=agent_store.digest
        def fixed(value):
            return collision+"0"*32 if value in nonces else original(value)
        with self.agent.store(write=True) as db:
            self.add_rows(db,[self.record("first",nonces[0],10,handle=collision),
                              self.record("foreign",nonces[2],11,actor="foreign-actor",handle=collision)])
        # A test-only injected hash collision; no real nonce/provider state.
        with patch.object(managed,"digest",side_effect=fixed),patch.object(controls,"digest",side_effect=fixed):
            self.assertEqual(controls.status(self.agent,collision)["job"],collision)
            with self.agent.store(write=True) as db:
                self.add_rows(db,[self.record("second",nonces[1],12,handle=collision)])
            self.assertEqual(controls.status(self.agent,collision),dict(state="held"))
            self.assertEqual(controls.status(self.agent,"first")["job"],collision)
            self.assertEqual(controls.status(self.agent,"second")["job"],collision)

    def test_corrupt_derived_alias_does_not_turn_into_receipt_authority(self):
        self.settle_fixture()
        wrong="8"*32
        record=self.record("misbound-alias","7"*32,20,handle=wrong)
        with self.agent.store(write=True) as db:
            self.add_rows(db,[record])
        self.assertEqual(controls.status(self.agent,wrong),dict(state="held"))
        self.assertEqual(controls.status(self.agent,"misbound-alias")["job"],agent_store.digest(record[1])[:32])
