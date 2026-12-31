"""Attention page resolution skips settled unrelated and completed loop history."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from studio import agent_arrival as wire, agent_inference as ai, agent_iterative as loop
from studio import agent_store, agent_messages, agent_models, agent_observation_turn as attention, model
from studio.agent import Agent
from tests.native_work_fixture import NativeMemoryFixture


class AttentionOfferHistory(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.dict("os.environ",ATTENTION_MODEL_KEY="synthetic-attention-provider-key"))

    def worker(self, *, paid=False, budget=0):
        a=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Synthetic worker")
        route="openai:attention-budget-test" if paid else "llama:attention-history"
        with a.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',
                serial=10,id=1,state='placed',member='worker'""",
                (wire._public(Ed25519PrivateKey.generate()),"a"*32))
            options=dict(key_env="ATTENTION_MODEL_KEY",budget_micros=100000,
                         input_rate=1000,output_rate=1000,efforts=["low"]) if paid else {}
            ai.grant(db,a.actor,route=route,private=True,calls=30,payer="own",**options)
        a.continuation(dict(route=route,effort="low",steps=2,budget_micros=budget,
                            observation_sources=["studio_chat"],observation_wake=True))
        return a

    def add(self,a,ids,*,long=False):
        with a.store(write=True) as db:
            scope=agent_messages._scope(db)
            agent_messages._store_observations(db,scope,[
                dict(id=i,kind="message",thread="dm",sender="other",name="Other",title="Synthetic",
                     text=f"Observation {i}: "+("sample text. "*15 if long else "Short."),at=123+i)
                for i in ids])

    def measure(self,a):
        with a.store() as db:
            config=json.loads(loop._standing(db)["config"])
            before=db.total_changes
            ticks=[]
            db.execute("PRAGMA query_only=ON")
            db.set_progress_handler(lambda:ticks.append(1) or 0,100)
            try:
                pages=list(attention._affordable_pages(db,a,config))
            finally:
                db.set_progress_handler(None,0)
            self.assertEqual(db.total_changes,before)
            return pages,len(ticks)

    def ids(self,pages):
        return [[i["source_id"] for i in p["items"]] for p in pages]

    def complete(self,a,*,goal=None):
        kwargs=dict(action="answer",text="Local consideration complete.",next="keep")
        if goal is None:
            kwargs["consider"]=[]
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=(json.dumps(kwargs),(3,2))) as response:
            self.assertEqual(a.run(goal=goal)["state"],"completed")
        response.assert_called_once()

    def scale(self,dense):
        a=self.worker()
        goal=a.goal("Ordinary completed check.")
        self.complete(a,goal=goal)
        if dense:
            self.add(a,[1])
            self.assertEqual(attention.wake(a),"ready")
            self.complete(a)
            with a.store() as db:
                goal,=db.execute("""SELECT goal FROM agent_goal_loops
                    WHERE json_extract(config,'$.local_attention')=1""").fetchone()
        self.add(a,[2])
        small,limit=self.measure(a)
        self.assertEqual(self.ids(small),[[2]])
        with a.store(write=True) as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"completed")
            self.assertEqual(db.execute("SELECT offer FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0],"")
            # Copy the real settled goal and loop shape. Terminal goals carry
            # no pending lease or offer, but must remain available for history.
            columns=[row[1] for row in db.execute("PRAGMA table_info(goals)")]
            values=["'archive-'||n" if c=="id" else "g."+c for c in columns]
            db.execute("""WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM h WHERE n<10000)
                INSERT INTO goals("""+",".join(columns)+") SELECT "+",".join(values)+
                " FROM h CROSS JOIN goals g WHERE g.id=?",(goal,))
            db.execute("""INSERT INTO agent_goal_loops(goal,config,route,effort,offer)
                SELECT g.id,l.config,l.route,l.effort,l.offer FROM goals g
                CROSS JOIN agent_goal_loops l WHERE g.id GLOB 'archive-*' AND l.goal=?""",(goal,))
        for analyzed in (False,True):
            with self.subTest(dense=dense,analyzed=analyzed):
                if analyzed:
                    with a.store(write=True) as db:
                        db.execute("ANALYZE")
                current,blocks=self.measure(Agent(a.path))
                self.assertEqual(current,small)
                self.assertLessEqual(blocks,limit+50)
        with a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops WHERE goal GLOB 'archive-*'").fetchone()[0],10000)

    def test_sparse_ordinary_completed_loop_history_does_not_reopen(self):
        self.scale(False)

    def test_dense_completed_attention_history_does_not_reopen(self):
        self.scale(True)

    def test_idle_wake_upgrades_existing_loops_without_retrying_an_unknown_call(self):
        a=self.worker(paid=True,budget=100000)
        self.add(a,[1,2])
        self.assertEqual(attention.wake(a),"ready")
        with patch.object(agent_models,"complete",side_effect=model.StepError("Uncertain",uncertain=True)):
            self.assertEqual(a.run()["state"],"unknown")
        with a.store(write=True) as db:
            saved=tuple(loop._standing(db))
            offer=tuple(db.execute("SELECT * FROM agent_goal_loops").fetchone())
            db.execute("DROP INDEX agent_attention_offer")
            db.execute("DROP INDEX agent_attention_page")
        index="SELECT name FROM sqlite_master WHERE name IN ('agent_attention_offer','agent_attention_page')"
        with Agent(a.path).store() as db:
            self.assertEqual(db.execute(index).fetchall(),[])
        with patch.object(agent_models,"complete",side_effect=AssertionError("Unexpected retry")):
            for _ in range(3):
                reopened=Agent(a.path)
                self.assertEqual(attention.wake(reopened),"idle")
                with reopened.store() as db:
                    self.assertEqual({r[0] for r in db.execute(index)},{"agent_attention_offer","agent_attention_page"})
                    self.assertEqual(tuple(loop._standing(db)),saved)
                    self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM agent_goal_loops")],[offer])
                self.assertEqual(self.ids(self.measure(reopened)[0]),[])
        self.add(a,[3])
        self.assertEqual(self.ids(self.measure(a)[0]),[[3]])


    def signed_add(self,a,signer,ids,*,quiet=False):
        with a.store() as db:
            scope=agent_messages._scope(db)
            device=wire.seed(db)
        items=[dict(id=i,kind="message",thread="pair:other:worker",sender="other",name="Other",
                    title="Synthetic",text=f"Observation {i}: Short.",at=123+i) for i in ids]
        if quiet:
            for item in items:
                item.update(kind="handoff",quiet=True)
        def transport(request):
            wire._verify(device,b"request",request)
            self.assertEqual((request["workspace"],request["reference"]),scope[:2])
            self.assertEqual(request["action"],"events")
            after=request["data"]["after"]
            selected=[item for item in items if item["id"]>after]
            through=selected[-1]["id"] if selected else after
            cursor=agent_messages.issue_event_cursor(signer,scope[1],scope[2],after,through,selected)
            return wire._signed(signer,b"reply",dict(request=agent_store.digest(request),id=1,
                state="placed",member=scope[2],result=dict(events=selected,cursor=cursor,more=False)))
        self.assertEqual(agent_messages.catch_up(a,transport),"caught_up")

    def measure_plan(self,a):
        with a.store() as db:
            saved=loop._standing(db)
            config=json.loads(saved["config"])
            before=db.total_changes
            ticks=[]
            db.execute("PRAGMA query_only=ON")
            db.set_progress_handler(lambda:ticks.append(1) or 0,100)
            try:
                allocation=attention._plan(db,a,config["route"],config["routes"][config["route"]],automatic=True)
            finally:
                db.set_progress_handler(None,0)
            self.assertEqual(db.total_changes,before)
            return allocation,len(ticks)

    def test_signed_pending_page_planning_skips_settled_loop_history(self):
        for dense in (False,True):
            with self.subTest(dense=dense):
                a=self.worker()
                signer=Ed25519PrivateKey.generate()
                with a.store(write=True) as db:
                    db.execute("UPDATE arrival_link SET workspace=?",(wire._public(signer),))
                goal=a.goal("Ordinary completed check.")
                self.complete(a,goal=goal)
                if dense:
                    self.signed_add(a,signer,[1])
                    self.assertEqual(attention.wake(a),"ready")
                    self.complete(a)
                    with a.store() as db:
                        goal,=db.execute("""SELECT goal FROM agent_goal_loops
                            WHERE json_extract(config,'$.local_attention')=1""").fetchone()
                self.signed_add(a,signer,[2])
                small,limit=self.measure_plan(a)
                self.assertEqual(small[0]["count"],1)
                self.assertEqual([item["source_id"] for item in small[1]["items"]],[2])
                with a.store(write=True) as db:
                    self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"completed")
                    self.assertEqual(db.execute("SELECT offer FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0],"")
                    # Retain the actual settled loop shape; exact dense duplicates
                    # deliberately exercise highly skewed ANALYZE statistics.
                    columns=[row[1] for row in db.execute("PRAGMA table_info(goals)")]
                    values=["'archive-'||n" if c=="id" else "g."+c for c in columns]
                    db.execute("""WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM h WHERE n<10000)
                        INSERT INTO goals("""+",".join(columns)+") SELECT "+",".join(values)+
                        " FROM h CROSS JOIN goals g WHERE g.id=?",(goal,))
                    db.execute("""INSERT INTO agent_goal_loops(goal,config,route,effort,offer)
                        SELECT g.id,l.config,l.route,l.effort,l.offer FROM goals g
                        CROSS JOIN agent_goal_loops l WHERE g.id GLOB 'archive-*' AND l.goal=?""",(goal,))
                for analyzed in (False,True):
                    with self.subTest(dense=dense,analyzed=analyzed):
                        if analyzed:
                            with a.store(write=True) as db:
                                db.execute("ANALYZE")
                        actual,blocks=self.measure_plan(Agent(a.path))
                        self.assertEqual(actual,small)
                        self.assertLessEqual(blocks,limit+50)
                        print("signed attention plan native VM blocks",dense,analyzed,limit,blocks)
                with patch.object(agent_models,"complete",side_effect=AssertionError("No model dispatch")) as complete:
                    self.assertEqual(attention.wake(a),"ready")
                    self.assertEqual(attention.wake(a),"idle")
                    self.assertIsNone(self.measure_plan(a)[0])
                    complete.assert_not_called()
                with a.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops WHERE goal GLOB 'archive-*'").fetchone()[0],10000)


    def test_signed_quiet_and_unknown_still_fence_automatic_allocation(self):
        a=self.worker(paid=True,budget=100000)
        signer=Ed25519PrivateKey.generate()
        with a.store(write=True) as db:
            db.execute("UPDATE arrival_link SET workspace=?",(wire._public(signer),))
        self.signed_add(a,signer,[1],quiet=True)
        self.assertIsNone(self.measure_plan(a)[0])
        self.assertEqual(attention.wake(a),"idle")
        self.signed_add(a,signer,[2])
        self.assertEqual(attention.wake(a),"ready")
        with patch.object(agent_models,"complete",side_effect=model.StepError("Uncertain",uncertain=True)) as complete:
            self.assertEqual(a.run()["state"],"unknown")
        complete.assert_called_once()
        self.signed_add(a,signer,[3])
        self.assertEqual(self.ids(self.measure(a)[0]),[[3]])
        with patch.object(agent_models,"complete",side_effect=AssertionError("No retry")) as complete:
            self.assertIsNone(self.measure_plan(a)[0])
            self.assertEqual(attention.wake(a),"idle")
        complete.assert_not_called()
        with a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE state='unknown'").fetchone()[0],1)

    def test_current_exposure_and_unspent_split_retain_exact_behavior(self):
        for mode in ("oversized","unknown","paid-failed","unspent"):
            with self.subTest(mode=mode):
                a=self.worker(paid=True,budget=6000 if mode=="oversized" else 100000)
                self.add(a,range(1,16) if mode=="oversized" else [1,2],long=mode=="oversized")
                self.assertEqual(attention.wake(a),"ready")
                if mode=="oversized":
                    options=dict(side_effect=AssertionError("Oversized must not dispatch."))
                elif mode=="unknown":
                    options=dict(side_effect=model.StepError("Synthetic uncertain",uncertain=True))
                elif mode=="unspent":
                    options=dict(side_effect=model.StepError("Synthetic no charge",unspent=True))
                else:
                    options=dict(return_value=(agent_models.NativeTurn("",dict(
                        id="invalid-call",name="unoffered_action",arguments={})),(40,12)))
                with patch.object(agent_models,"complete",**options) as complete:
                    result=a.run()
                self.assertEqual(result["state"],dict(oversized="help",unknown="unknown",
                                                       unspent="failed",**{"paid-failed":"failed"})[mode])
                self.assertEqual(complete.call_count,int(mode!="oversized"))
                if mode=="oversized":
                    self.assertEqual(result["reason"],attention.BUDGET_REASON)
                    expected=[list(range(1,8)),list(range(8,16))]
                else:
                    self.add(a,[3])
                    expected=[[1,2,3]] if mode=="unspent" else [[3]]
                for analyzed in (False,True):
                    if analyzed:
                        with a.store(write=True) as db:
                            db.execute("ANALYZE")
                    self.assertEqual(self.ids(self.measure(Agent(a.path))[0]),expected)
                with a.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],int(mode!="oversized"))
