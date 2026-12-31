"""A managed callback batch shares proof only inside its existing local writer."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as S
from unittest import TestCase
from unittest.mock import patch

from studio import agent_session_tools as callbacks, agent_session_skills as skills
from studio import agent_tools as registry, agent_wasm as wasm, agent_store
from studio import client_session_api as inspect
from studio.agent import Agent
from tests.test_agent_tools import copy_tool


class BatchProof(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Local reader")
        with self.agent.store(write=True) as db:
            registry.install(db)
            for i in range(16):
                spec=dict(copy_tool(),name=f"Local practice {i}",purpose="Fictional calibration.",
                    source=copy_tool()["source"]+"\n;;"+" calibration fixture "*600,
                    tests=[dict(input=f"item{j}",output=f"item{j}") for j in range(6)])
                manifest=registry._manifest(spec)
                key=f"{i:032x}"
                db.execute("INSERT INTO agent_tools VALUES(?,?,?,1,0)",(key,self.agent.actor,spec["name"]))
                db.execute("""INSERT INTO agent_tool_versions
                    (tool,version,parent,manifest,digest,origin,created,validation,state)
                    VALUES(?,1,0,?,?,'authored',?,?,'private')""",
                    (key,wasm.canonical(manifest),wasm.digest(manifest),i,'{"ok":true,"module_sha256":"fixture"}'))
        with self.agent.store() as db, patch.object(wasm,"engine_path",return_value="/synthetic/engine-ready"):
            self.pins=skills.snapshot(db,self.agent.actor,brief="practice")
        self.assertEqual(len(self.pins),16)
        self.job=dict(session="session",request="fixture-request",objective="fixture-objective",nonce="fixture-nonce")
        self.settings=dict(skills=self.pins,public=False,programmatic=False,helpers=0)
        self.remote=S(id="session",agent=S(id="root"))
        root=S(id="turn",session_id="session",subagent_id=None,agent_id="root",status="waiting")
        self.api=S(turns=S(retrieve=lambda *args,**kw:root))
        # Synthetic guest result only. Real registry.execute validates and
        # stores the tool/cost receipt; no Wasm or external provider runs.
        self.guest=self.enterContext(patch.object(wasm,"run",side_effect=lambda source,contract,values,**kw:
            dict(cases=[dict(value=values[0])],module_sha256="fixture")))

    def authorized(self, db=None):
        if db is None:
            with self.agent.store() as db:
                return self.authorized(db)
        return skills.current(db,self.agent.actor,self.pins)

    def action(self, i, value=None):
        return S(type="function_call",name=self.pins[i]["name"],
                 arguments={"value":f"result-{i}" if value is None else value},
                 call_id=f"call-{i}",turn_id="turn")

    def calls(self, actions):
        return [(action.turn_id,action.call_id,action) for action in actions]

    def reserve(self, calls):
        with self.agent.store(write=True) as db:
            self.assertIs(db.in_transaction,True)
            self.assertEqual(callbacks._reserve(db,self.job["request"],calls,"stamp"),({},False))

    def run_batch(self, calls, *, authorized=None, secrets=()):
        return callbacks._run(self.agent,self.job,self.settings,self.api,self.remote,
                              authorized or self.authorized,secrets,calls)

    def stored(self):
        with self.agent.store() as db:
            runs=db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0]
            costs=db.execute("SELECT count(*) FROM org_cost_usage WHERE kind='tools'").fetchone()[0]
            outputs=db.execute("SELECT count(*) FROM agent_session_callbacks WHERE output IS NOT NULL").fetchone()[0]
            return runs,costs,outputs

    def test_four_skills_reuse_only_their_batch_catalog(self):
        calls=self.calls([self.action(i) for i in range(4)])
        self.reserve(calls)
        with patch.object(registry,"_verified",wraps=registry._verified) as proofs, patch.object(
                skills,"current",wraps=skills.current) as current:
            outputs=self.run_batch(calls)
        expected={f"call-{i}":agent_store.encode(dict(ok=True,value=f"result-{i}")) for i in range(4)}
        self.assertEqual(outputs,expected)
        self.assertEqual(list(outputs),[call for _,call,_ in calls])
        self.assertEqual(self.stored(),(4,4,4))
        self.assertEqual(self.guest.call_count,4)
        # Current proofs at the existing authorization boundaries (2 x 16),
        # one in the batch (16), plus each selected version (4).
        self.assertEqual(current.call_count,3)
        self.assertEqual(proofs.call_count,52)

    def test_mixed_callbacks_keep_their_exact_interleaving(self):
        first=self.action(0);second=self.action(2)
        read1=inspect.Request("session","turn","/fixture-1")
        read2=inspect.Request("session","turn","/fixture-3")
        calls=[("turn",first.call_id,first),("turn","call-1",read1),
               ("turn",second.call_id,second),("turn","call-3",read2)]
        self.reserve(calls)
        reads={"call-1":{"fixture":"first read"},"call-3":{"fixture":"second read"}}
        with patch.object(inspect,"fetch",return_value=reads) as fetch:
            outputs=self.run_batch(calls)
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[1],calls)
        self.assertEqual(list(outputs),[call for _,call,_ in calls])
        self.assertEqual(outputs,{"call-0":agent_store.encode(dict(ok=True,value="result-0")),
            "call-1":agent_store.encode(reads["call-1"]),
            "call-2":agent_store.encode(dict(ok=True,value="result-2")),"call-3":agent_store.encode(reads["call-3"])})
        self.assertEqual(self.stored(),(2,2,4))
        self.assertEqual(self.guest.call_count,2)

    def test_read_only_batch_does_not_enter_skill_validation(self):
        calls=[("turn","call-0",inspect.Request("session","turn","/fixture-read"))]
        self.reserve(calls)
        # Existing helper-only path does not consult skill options or proof.
        self.settings={"helpers":1}
        reads={"call-0":{"fixture":"read only"}}
        with patch.object(inspect,"fetch",return_value=reads), patch.object(
                skills,"current",side_effect=AssertionError("Not a skill batch")):
            outputs=self.run_batch(calls,authorized=lambda db=None:True)
        self.assertEqual(outputs,{"call-0":agent_store.encode(reads["call-0"])})
        self.assertEqual(self.stored(),(0,0,1))
        self.assertEqual(self.guest.call_count,0)

    def test_later_invalid_input_rolls_back_local_receipts(self):
        calls=self.calls([self.action(0),self.action(1,value=3)])
        self.reserve(calls)
        with self.assertRaises(ValueError):
            self.run_batch(calls)
        self.assertEqual(self.guest.call_count,1)
        # Reservation was committed before entering _run; the writer's
        # earlier tool, cost, and output writes have all rolled back.
        self.assertEqual(self.stored(),(0,0,0))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_session_callbacks").fetchone()[0],2)

    def test_later_secret_input_rolls_back_local_receipts(self):
        secret="fictionalcredentialx"
        calls=self.calls([self.action(0),self.action(1,value=secret)])
        self.reserve(calls)
        with self.assertRaises(ValueError):
            self.run_batch(calls,secrets=(secret,))
        self.assertEqual(self.guest.call_count,1)
        self.assertEqual(self.stored(),(0,0,0))

    def withdraw_other(self):
        item=self.pins[-1]
        with self.agent.store(write=True) as db:
            registry.withdraw(db,self.agent.actor,item["id"],item["version"],
                              now=1800000000,reason="Recheck the examples.")

    def test_fresh_writer_rejects_retired_nonselected_pin_before_any_tool(self):
        first=self.calls([self.action(0)])
        self.reserve(first)
        self.run_batch(first)
        self.assertEqual(self.stored(),(1,1,1))
        self.withdraw_other()
        self.job["request"]="next-request"
        calls=self.calls([self.action(1)])
        self.reserve(calls)
        # Even a permissive outer fixture authorization cannot bypass the
        # per-batch original whole-inventory validation.
        with self.assertRaises(ValueError):
            self.run_batch(calls,authorized=lambda db=None:True)
        self.assertEqual(self.guest.call_count,1)
        self.assertEqual(self.stored(),(1,1,1))

    def test_paused_actor_rejected_before_any_tool(self):
        self.agent.pause()
        calls=self.calls([self.action(0)])
        self.reserve(calls)
        with self.assertRaises(ValueError):
            self.run_batch(calls,authorized=lambda db=None:True)
        self.assertEqual(self.guest.call_count,0)
        self.assertEqual(self.stored(),(0,0,0))

    def test_public_direct_calls_revalidate_and_detached_batch_never_memoizes(self):
        kw=dict(request="direct",objective=self.job["objective"])
        with self.agent.store(write=True) as db:
            with patch.object(skills,"current",wraps=skills.current) as current:
                for i in range(2):
                    skills.execute(db,self.agent.actor,self.pins,self.action(i),**kw)
            self.assertEqual(current.call_count,2)
        # A detached connection has no initial repeatable snapshot. Even
        # if a tool receipt starts an implicit transaction, do not cache.
        with agent_store.database(self.agent.path,detached=True) as db:
            self.assertIs(db.in_transaction,False)
            actions=[self.action(i) for i in range(2,5)]
            with patch.object(skills,"current",wraps=skills.current) as current:
                batch=getattr(skills,"_execute_batch",None)
                if batch is None:
                    outputs=[skills.execute(db,self.agent.actor,self.pins,action,**kw) for action in actions]
                else:
                    outputs=list(batch(db,self.agent.actor,self.pins,actions,**kw))
            self.assertEqual(current.call_count,3)
            self.assertEqual(len(outputs),3)
        self.withdraw_other()
        with self.agent.store(write=True) as db, self.assertRaises(ValueError):
            skills.execute(db,self.agent.actor,self.pins,self.action(5),**kw)
        self.assertEqual(self.guest.call_count,5)

    def test_lost_ack_replays_exact_saved_batch_without_reexecuting(self):
        self.remote.required_actions=[self.action(i) for i in range(4)]
        sent=[]
        def create(session,*,events,idempotency_key):
            sent.append((session,events,idempotency_key))
            if len(sent)==1:
                raise TimeoutError("Synthetic lost acknowledgment.")
        self.api.events=S(create=create)
        def resolve():
            return callbacks.resolve(self.agent,self.job,self.settings,self.api,self.remote,self.authorized,(),
                                     cooling=lambda:False)
        with self.assertRaises(TimeoutError):
            resolve()
        self.assertEqual(self.stored(),(4,4,4))
        self.assertTrue(resolve())
        self.assertTrue(resolve())
        self.assertEqual(len(sent),2)
        self.assertEqual(sent[0],sent[1])
        self.assertEqual(self.guest.call_count,4)
        self.assertEqual(self.stored(),(4,4,4))
