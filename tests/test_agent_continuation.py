"""Standing per-worker continuation limits; the model chooses each next step."""
import json
from unittest import TestCase

from studio import agent_iterative
from studio.agent import Agent
from tests import test_agent_iterative as fixture


A, B = fixture.A, fixture.B


class Standing(TestCase):
    setUp = fixture.Loops.setUp
    grant = fixture.Loops.grant
    response = fixture.Loops.response
    tools = fixture.Loops.tools

    def approve(self, *, steps=5, budget=0, route=A):
        return self.a.continuation(dict(route=route,effort="low",steps=steps,budget_micros=budget))

    def test_plain_goal_uses_standing_cap_and_model_can_finish_or_continue(self):
        self.tools()
        self.approve()
        goal = self.a.goal("Compute a length and then double it.",args="abcd")
        seen = []
        def model(route,prompt,**kw):
            body = json.loads(prompt)
            seen.append(route)
            if len(seen)==1:
                self.assertNotIn("abcd",prompt)
                choice = next(k for k,v in body["methods"].items() if v["name"]=="count")
                return self.response(choice,"Get the length first.",next=B+"/low")
            if len(seen)==2:
                self.assertEqual(body["observations"][0]["value"],4)
                self.assertEqual(body["previous_decision"]["note"],"Get the length first.")
                choice = next(k for k,v in body["methods"].items() if v["name"]=="double"
                              and v["source"]==body["observations"][0]["source"])
                return self.response(choice,"Now double the result.")
            if len(seen)==3:
                self.assertEqual([v["value"] for v in body["observations"]],[4,8])
                return self.response("answer","8")
            return self.response("answer","No tool was needed.")
        self.provider.side_effect = model
        first = Agent(self.path).run()
        self.assertEqual((first["goal"],first["state"],first["text"]),(goal,"completed","8"))
        self.assertEqual(seen,[A,B,B])
        second = self.a.goal("A simple answer.")
        self.assertEqual(self.a.run()["text"],"No tool was needed.")
        self.assertEqual(self.a.run(goal=second)["state"],"completed")
        self.assertEqual(len(seen),4)
        self.assertEqual(self.a.inspect()["continuation"]["steps"],5)
        from studio import agent_outcomes,client_expenses
        with self.a.store() as db:
            for objective,expected in (("Compute a length and then double it.",False),("A simple answer.",True)):
                (_,attempt), = agent_outcomes.attempts(db,self.a.actor,client_expenses.objective_id(objective))
                self.assertTrue(attempt.delivered)
                self.assertEqual(attempt.eligible,expected)

    def test_confirmed_one_call_failure_is_ranked_without_granting_work(self):
        self.approve()
        self.a.goal("A rejected response.")
        self.provider.return_value = self.response("unoffered")
        self.assertEqual(self.a.run()["state"],"failed")
        from studio import agent_outcomes,client_expenses
        with self.a.store() as db:
            (_,attempt), = agent_outcomes.attempts(db,self.a.actor,client_expenses.objective_id("A rejected response."))
            self.assertFalse(attempt.delivered)
            self.assertTrue(attempt.eligible)
            self.assertEqual(len(attempt.costs),1)

    def test_legitimate_clarification_or_decline_is_not_a_ranked_failure(self):
        self.approve()
        from studio import agent_outcomes,client_expenses
        for action in ("clarify","decline"):
            objective = "No evidence for "+action
            self.a.goal(objective)
            self.provider.return_value = self.response(action,"Evidence is missing.")
            self.assertEqual(self.a.run()["state"],"help")
            with self.a.store() as db:
                (_,attempt), = agent_outcomes.attempts(db,self.a.actor,client_expenses.objective_id(objective))
                self.assertFalse(attempt.delivered or attempt.eligible)
                self.assertEqual(len(attempt.costs),1)
        self.assertEqual(self.provider.call_count,2)

    def test_agent_can_pause_then_resume_on_next_eligible_poll(self):
        self.approve(steps=3)
        goal = self.a.goal("A problem to reconsider.")
        def model(route,prompt,**kw):
            self.assertIsNone(kw["schema"])
            if self.provider.call_count==1:
                self.assertIn("pause", fixture.tool_options(kw, "choice"))
                self.assertIn(B + "/low", fixture.tool_options(kw, "next"))
                return self.response("pause","Try a second view on the next poll.",next=B+"/low")
            self.assertEqual(route,B)
            self.assertEqual(json.loads(prompt)["previous_decision"]["action"],"pause")
            return self.response("answer","Resolved.")
        self.provider.side_effect = model
        paused = self.a.run(decide=True)
        self.assertEqual(paused["state"],"ready")
        self.assertIn("later work poll",paused["reason"])
        self.provider.assert_called_once()
        done = Agent(self.path).run()
        self.assertEqual((done["goal"],done["text"]),(goal,"Resolved."))
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.a.run()["state"],"idle")

    def test_long_approval_resumes_same_goal_after_poll_limit_and_pause(self):
        self.grant(A,calls=24)
        self.approve(steps=18)
        goal = self.a.goal("Review the evidence in stages.")
        remaining = []
        def model(route,prompt,**kw):
            body = json.loads(prompt)
            remaining.append(body["remaining_steps"])
            if remaining[-1] == 1:
                self.assertEqual(body["previous_decision"]["action"],"pause")
                return self.response("answer","Reviewed.")
            return self.response("pause" if remaining[-1] == 2 else "reconsider")
        self.provider.side_effect = model
        worker = self.a
        while len(remaining) < 17:
            before = len(remaining)
            pending = worker.run()
            self.assertIn(len(remaining)-before,range(1,17))
            self.assertEqual((pending["goal"],pending["state"],pending["remaining_steps"]),
                             (goal,"ready",18-len(remaining)))
            worker = Agent(self.path)
            self.assertEqual(worker.inspect()["goals"][0]["request_id"],pending["request_id"])
        done = worker.run()
        self.assertEqual((done["goal"],done["state"],done["text"]),(goal,"completed","Reviewed."))
        self.assertEqual(Agent(self.path).run(goal=goal),done)
        self.assertEqual(remaining,list(range(18,0,-1)))

    def test_long_goal_rechecks_early_context_in_one_ordered_read(self):
        from studio import agent_memory
        self.grant(A,calls=48)
        self.approve(steps=42)
        self.a.memory(enabled=True)
        self.a.memory(core=[self.a.remember("Review the fictional plan.")])
        goal=self.a.goal("Check milestones on the fictional plan.")
        self.provider.return_value=self.response("reconsider")
        for count in (16,16,9):
            self.assertEqual(Agent(self.path).run(goal=goal,steps=count)["state"],"ready")
        with self.a.store(write=True) as db:
            def check():
                return agent_memory.iteration_context(db,goal,41,active=True,current_only=True)
            queries=[]
            db.set_trace_callback(queries.append)
            try:
                current=check()
            finally:
                db.set_trace_callback(None)
            self.assertEqual(current["pins"],{})
            self.assertEqual(sum("agent_model_steps" in sql for sql in queries),1)
            full=agent_memory.iteration_context(db,goal,41)
            self.assertEqual(len(full["pins"]),41)
            self.assertEqual(current["cards"],full["cards"])
            for sql in ("DELETE FROM agent_iteration_context WHERE goal=? AND step=0",
                        "DELETE FROM checkpoints WHERE goal=? AND step=0",
                        "UPDATE agent_iteration_context SET retired=1 WHERE goal=? AND step=0",
                        "UPDATE agent_model_steps SET task='other' WHERE goal=?"):
                db.execute("SAVEPOINT edit")
                self.assertGreater(db.execute(sql,(goal,)).rowcount,0)
                self.assertIsNone(check())
                db.execute("ROLLBACK TO edit")
                db.execute("RELEASE edit")
                self.assertEqual(check(),current)
        self.provider.return_value=self.response("answer","Done.")
        done=Agent(self.path).run(goal=goal)
        self.assertEqual(done["state"],"completed")
        self.assertEqual(Agent(self.path).run(goal=goal),done)
        self.assertEqual(self.provider.call_count,42)

    def test_smaller_goal_limit_survives_poll_boundary(self):
        self.approve(steps=18)
        goal = self.a.goal("A shorter review.",loop=dict(route=A,effort="low",steps=2,budget_micros=0))
        self.provider.side_effect = [self.response("reconsider"),self.response("answer","Done.")]
        self.assertEqual(self.a.run(goal=goal,steps=1)["remaining_steps"],1)
        self.assertEqual(Agent(self.path).run(goal=goal,steps=16)["state"],"completed")
        self.assertNotIn("reconsider",fixture.tool_options(self.provider.call_args.kwargs,"choice"))
        self.assertEqual(self.provider.call_count,2)

    def test_replaced_grant_fences_next_poll_of_long_goal(self):
        self.grant(A,calls=24)
        self.approve(steps=18)
        goal = self.a.goal("Review under the original grant.")
        self.provider.return_value = self.response("reconsider")
        self.assertEqual(self.a.run()["state"],"ready")
        before = self.provider.call_count
        self.assertIn(before,range(1,17))
        self.grant(A,calls=25)
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.provider.call_count,before)

    def test_scope_and_smaller_allocations_without_widening_standing_grants(self):
        self.grant("llama:outside",payer="other")
        self.grant("llama:too-large",calls=20)
        self.approve(steps=3)
        # Adding a new grant must not silently enlarge the previously approved menu.
        self.grant("llama:after")
        for override in (dict(route=A,effort="low",steps=4,budget_micros=0),
                         dict(route=A,effort="low",steps=2,budget_micros=1),
                         dict(route="llama:outside",effort="low",steps=2,budget_micros=0),
                         dict(route="llama:too-large",effort="low",steps=2,budget_micros=0),
                         dict(route="llama:after",effort="low",steps=2,budget_micros=0)):
            with self.assertRaises(ValueError):
                self.a.goal("Do not widen.",loop=override)
        smaller = self.a.goal("A smaller self-chosen allowance.",
                              loop=dict(route=B,effort="low",steps=1,budget_micros=0))
        def model(route,prompt,**kw):
            self.assertEqual(route,B)
            self.assertIsNone(kw["schema"])
            # The last step offers no further operation on this goal or route change.
            # A separate local reminder uses the existing standing approval.
            self.assertEqual({t["name"] for t in kw["functions"]},
                             {"request_input", "stop_goal", "schedule_reminder", "local_file"})
            return self.response("answer","Within the allowance.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=smaller)["text"],"Within the allowance.")
        keys = [self.a.goal("Ordinary restricted.",**kw) for kw in
                (dict(context="minimal"),dict(memories=[self.a.remember("Selected")]),dict(exact=True,tool="auto"),
                 dict(operation="reserved"),dict(local_only=True),dict(tool="auto"))]
        with self.a.store() as db:
            self.assertFalse(any(agent_iterative.policy(db,k) for k in keys))
        self.a.prefer("llama:outside")
        ordinary = self.a.goal("An explicitly preferred route outside the standing capability.")
        with self.a.store() as db:
            self.assertFalse(agent_iterative.policy(db,ordinary))
        self.a.prefer(B)
        preferred = self.a.goal("A preferred route inside the capability.")
        with self.a.store() as db:
            saved = agent_iterative.policy(db,preferred)
            self.assertEqual(saved["route"],B)
            self.assertEqual(set(json.loads(saved["config"])["routes"]),{A,B})

    def test_reapproval_and_unarmed_worker_cannot_widen_or_claim(self):
        self.approve()
        goal = self.a.goal("A persistent approval.")
        with self.a.store() as db:
            generation = agent_iterative._standing(db)["generation"]
        self.approve()
        with self.a.store(write=True) as db:
            self.assertEqual(agent_iterative._standing(db)["generation"],generation)
            # The previously launched non-loop worker can't arm a lease for
            # any iterative goal; a named attempt is fenced too.
            import sqlite3
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE goals SET lease=? WHERE id=?",("old",goal))
        self.approve(steps=2)
        self.assertEqual(self.a.run(goal=goal)["state"],"held")
        self.provider.assert_not_called()
        archive = self.path.parent / "transfer.json"
        self.a.export(archive)
        restore = Agent.restore(self.path.parent/"other",archive)
        self.assertEqual(restore.continuation(),{"enabled":False})
        self.assertEqual(restore.run(goal=goal)["state"],"held")

    def test_unknown_does_not_retry_or_become_ordinary_after_disable(self):
        self.approve()
        goal = self.a.goal("A request awaiting a receipt.")
        self.provider.side_effect = TimeoutError("offline")
        first = self.a.run()
        self.assertEqual(first["state"],"unknown")
        self.assertEqual(self.a.continuation(False),{"enabled":False})
        self.assertEqual(self.a.run()["state"],"idle")
        again = self.a.run(goal=goal,decide=True)
        self.assertEqual((again["state"],again["request_id"]),("unknown",first["request_id"]))
        self.provider.assert_called_once()
        with self.assertRaises(ValueError):
            self.a.goal("Cannot override disabled authority.",
                        loop=dict(route=A,effort="low",steps=3,budget_micros=0))
        other = self.a.goal("Ordinary fresh goal after disable.")
        with self.a.store() as db:
            self.assertIsNone(agent_iterative.policy(db,other))
