"""An explicit local answer resumes the same paid question, not a new goal."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_models, agent_recall, agent_memory, agent_store
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture


class IterativeProvided(TestCase):
    def setup(self, *, enabled=None, brief="", steps=4):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        if enabled is not None:
            agent.memory(enabled=enabled)
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route=practice.ROUTE,payer="own",calls=20,private=True)
        goal=agent.goal("Check platform",text=brief,loop=dict(route=practice.ROUTE,effort="low",
                         steps=steps,budget_micros=0))
        return agent,goal

    def question(self,agent,goal,question="Which platform?", *, function="request_input"):
        turn=agent_models.NativeTurn("I need more evidence.",dict(id="actual-call",name=function,
            arguments={"question" if function=="request_input" else "reason":question}))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))) as model:
            result=agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],"help")
            self.assertEqual(result["reason"],question)
            model.assert_called_once()

    def finish(self,agent,goal,*,state="completed"):
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer","Checked.")) as model:
            result=agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],state,result)
            if state=="completed":
                model.assert_called_once()
                return result,model.call_args.args[1]
            model.assert_not_called()
            return result,None

    def check(self,enabled):
        agent,goal=self.setup(enabled=enabled,brief="Original unmodified evidence.")
        self.question(agent,goal)
        cold=Agent(agent.path)
        with cold.store() as db:
            original=tuple(db.execute("SELECT brief,arguments,step FROM goals WHERE id=?",(goal,)).fetchone())
            question=tuple(db.execute("SELECT * FROM checkpoints WHERE goal=? AND step=0",(goal,)).fetchone())
        cold.provide(goal,"Platform is ALDER-4498.")
        Agent(agent.path).provide(goal,"Platform is ALDER-4498.")
        with self.assertRaises(ValueError):
            cold.provide(goal,"Different evidence")
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT brief,arguments,step FROM goals WHERE id=?",(goal,)).fetchone()),original)
            self.assertEqual(tuple(db.execute("SELECT * FROM checkpoints WHERE goal=? AND step=0",(goal,)).fetchone()),question)
            key,=db.execute("SELECT id FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()
            self.assertEqual(db.execute("SELECT count(*) FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],1)
            record=agent_recall.exact_record(db,key,cold,current_work=True)
            self.assertEqual((record["source_kind"],record["who"],record["origin"],record["goal"]),
                             ("provided_input","operator","external",goal))
        result,prompt=self.finish(cold,goal)
        self.assertEqual(prompt.count("Platform is ALDER-4498."),1)
        record,=[x for x in json.loads(prompt)["observations"] if x["source"]==key]
        self.assertEqual(record["question"],"Which platform?")
        self.assertEqual(record["text"],"Platform is ALDER-4498.")
        self.assertIn(key,result["receipt"]["provided_inputs"])
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0],2)
            self.assertTrue(agent_recall.iteration_receipt(db,goal))
        self.withdraw(cold,key)
        with cold.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,key,cold,current_work=True))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))

    def withdraw(self,agent,key):
        with agent.store(write=True) as db:
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)",
                       ("withdrawal", "memory",key,"digest","workspace",1,"withdrawn","",1))

    def test_disabled(self):
        self.check(False)
    def test_enabled(self):
        self.check(True)
    def test_unset(self):
        self.check(None)

    def test_multiple_questions(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal,"First?")
        agent.provide(goal,"First ALDER")
        self.question(agent,goal,"Second?")
        agent.provide(goal,"Second FIR")
        _,prompt=self.finish(Agent(agent.path),goal)
        records=[x for x in json.loads(prompt)["observations"] if x.get("source_kind")=="provided_input"]
        self.assertEqual([(r["question"],r["text"]) for r in records],[("First?","First ALDER"),("Second?","Second FIR")])
        self.assertEqual(len({r["source"] for r in records}),2)
        # Even if optional learning was disabled at the time, later recall
        # follows the actual supplied evidence on an intermediate question.
        first=records[0]["source"]
        second_question=f"work:{goal}:1"
        with agent.store() as db:
            self.assertIsNotNone(agent_recall.exact_record(db,second_question,agent,current_work=True))
        agent.memory(enabled=True)
        self.withdraw(agent,first)
        with agent.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,second_question,agent,current_work=True))
            self.assertIsNotNone(agent_recall.exact_record(db,f"work:{goal}:0",agent,current_work=True))
            links=agent_memory.iteration_context(db,goal,3,_receipt_links=True)
            self.assertIn(first,links["local_records"])

    def test_all_authorized_questions_with_core_notes(self):
        agent,goal=self.setup(enabled=True,steps=16)
        core=[agent.remember(f"Check platform metadata for variant {n}") for n in range(7)]
        agent.memory(core=core)
        for n in range(15):
            self.question(agent,goal,f"Which platform {n}?")
            agent.provide(goal,f"Platform variant {n} evidence.")
        result,prompt=self.finish(agent,goal)
        self.assertEqual(len(result["receipt"]["provided_inputs"]),15)
        self.assertEqual(len([r for r in json.loads(prompt)["observations"]
                              if r.get("source_kind")=="provided_input"]),15)

    def test_stop_is_not_question(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal,"Stopped.",function="stop_goal")
        with self.assertRaises(ValueError):
            agent.provide(goal,"Evidence")
        self.finish(agent,goal,state="help")

    def test_ordinary_question_and_stop(self):
        agent,_=self.setup(enabled=False)
        for function in ("request_input","stop_goal"):
            goal=agent.goal("Ordinary platform check")
            arg="question" if function=="request_input" else "reason"
            turn=agent_models.NativeTurn("",dict(id="actual-call",name=function,arguments={arg:"Need platform."}))
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))):
                self.assertEqual(agent.run(goal=goal,route=practice.ROUTE,decide=True)["state"],"help")
            if function=="stop_goal":
                with self.assertRaises(ValueError):
                    agent.provide(goal,"ALDER")
            else:
                agent.provide(goal,"ALDER")
                with agent.store() as db:
                    self.assertEqual(db.execute("SELECT brief,state FROM goals WHERE id=?",(goal,)).fetchone()[:],("ALDER","ready"))

    def test_withdraw_before_continuation(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal)
        agent.provide(goal,"Withdrawn ALDER")
        with agent.store() as db:
            key,=db.execute("SELECT id FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()
        self.withdraw(agent,key)
        self.finish(agent,goal,state="held")

    def test_bound(self):
        agent,goal=self.setup(enabled=False,brief="x"*58500)
        self.question(agent,goal)
        agent.provide(goal,"y"*7000)
        result,_=self.finish(agent,goal,state="held")
        self.assertIn("large",result["reason"])
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT text FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],"y"*7000)
            self.assertEqual(db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()[0],1)

    def test_near_bound_fits_exact_evidence(self):
        agent,goal=self.setup(enabled=True,brief="x"*58500)
        self.question(agent,goal)
        agent.provide(goal,"y"*3000)
        _,prompt=self.finish(agent,goal)
        self.assertLessEqual(len(prompt.encode()),64000)
        self.assertEqual([x["text"] for x in json.loads(prompt)["observations"]
                         if x.get("source_kind")=="provided_input"],["y"*3000])

    def test_last_step_does_not_add_allowance(self):
        agent,goal=self.setup(enabled=False,steps=1)
        self.question(agent,goal)
        agent.provide(goal,"Last answer")
        result,_=self.finish(agent,goal,state="held")
        self.assertIn("allowance",result["reason"])

    def test_reserved_not_answerable(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal)
        with agent.store(write=True) as db:
            agent_store.reserve_goal(db,goal)
        with self.assertRaises(ValueError):
            agent.provide(goal,"Evidence")
