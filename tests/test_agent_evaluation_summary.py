"""Private evaluation summaries hydrate only existing latest root attempts."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from tests.agent_fixture import operator_directory
from studio import agent_inference, agent_models, agent_outcomes, agent_store, model
from studio.agent import Agent


class EvaluationSummary(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only.")))

    def exercise(self, hosted):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root/"worker"
        if hosted:
            from studio.agent_store import Slot
            directory = operator_directory(self)
            path = Slot(directory,"worker",os.urandom(32))
        agent = Agent.create(path,"Learning summary")
        question = "Which crate failed?"
        text = "The net crate passed. The codec crate failed."
        answer = "The codec crate failed."

        def check(key):
            return dict(check_id=key,reviewer="independent",expected=answer)

        def goal(key, **extra):
            return agent.goal(question,text=text,evaluation=check(key),**extra)

        def status(personal,shared="not_required",eligible=False):
            return dict(personal_check=personal,shared_award=shared,eligible=eligible)

        pending,passed = goal("pending"),goal("passed")
        self.assertEqual(agent.run(goal=passed,route="local:extractive")["state"],"completed")
        retried = goal("retried")
        # Inject a local built-in ranking failure only; neither a provider
        # request nor an external tool is necessary for a second real root.
        with patch.object(agent_models,"_rank",side_effect=model.StepError("Synthetic local failure",usage=(9,2))):
            self.assertEqual(agent.run(goal=retried,route="local:extractive")["state"],"failed")
        agent.retry(retried)
        self.assertEqual(agent.run(goal=retried,route="local:extractive")["state"],"completed")
        withdrawn = goal("withdrawn")
        self.assertEqual(agent.run(goal=withdrawn,route="local:extractive")["state"],"completed")
        self.assertTrue(agent.withdraw_evaluation("withdrawn"))
        reserved = goal("reserved",operation="local-reservation",require_route=True)
        unrelated = agent.goal(question,text=text)
        self.assertEqual(agent.run(goal=unrelated,route="local:extractive")["state"],"completed")
        expected = {pending:status("pending"),passed:status("passed",eligible=True),
                    retried:status("passed",eligible=True),withdrawn:status("withdrawn"),
                    reserved:status("pending","pending")}

        with agent.store() as db:
            self.assertEqual(agent_outcomes.evaluations(db,agent.actor),expected)
            retry_roots = [r[0] for r in db.execute("""SELECT r.usage_ref FROM agent_model_steps s
                JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.actor=? AND s.goal=?
                AND s.root=r.usage_ref ORDER BY s.rowid""",(agent.actor,retried))]
            self.assertEqual(len(retry_roots),2)

        with agent.store(write=True) as db:
            base = dict(db.execute("SELECT * FROM goals WHERE id=?",(pending,)).fetchone())
            fields = list(base)
            # Genuine private registrations in one transaction: each retained
            # pending goal still has its original independent check and scope.
            registrations=[]
            for i in range(1200):
                key = uuid4().hex
                registration = f"prior-check-{i}"
                registrations.append((key,registration))
                db.execute(f"INSERT INTO goals({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                           tuple(dict(base,id=key)[f] for f in fields))
                db.execute("INSERT INTO originated VALUES(?)",(key,))
                agent_outcomes.evaluate(db,agent.actor,goal=key,**check(registration))
                if i%12==0:
                    agent_store.reserve_goal(db,key)
                if i%7==0:
                    agent_inference.withdraw(db,agent.actor,registration)
                expected[key] = status("withdrawn" if i%7==0 else "pending",
                                       "pending" if i%12==0 else "not_required")

        for mature in (False,True):
            if mature:
                with agent.store(write=True) as db:
                    # A matching committed award overrides reservation state,
                    # including local withdrawal. A different trial or actor
                    # must never supply the pending evaluation's award.
                    for i,state in ((0,"rejected"),(1,"withdrawn"),(2,"inconclusive")):
                        key,check_id=registrations[i]
                        agent_outcomes.record_award(db,agent.actor,
                            dict(goal=key,operation=check_id,state=state,reviewer="independent"))
                        expected[key]["shared_award"]=state
                    db.execute("INSERT INTO agent_model_awards VALUES(?,?,?,?,?)",
                               (agent.actor,registrations[12][0],"different-check","rejected",None))
                    db.execute("INSERT INTO agent_model_awards VALUES(?,?,?,?,?)",
                               ("fictional-other",*registrations[13],"withdrawn",None))
                    db.execute("ANALYZE")
            with agent.store() as db:
                db.execute("PRAGMA query_only=ON")
                changes = db.total_changes
                version = db.execute("PRAGMA schema_version").fetchone()[0]
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    with patch.object(agent_outcomes,"_worker",wraps=agent_outcomes._worker) as worker:
                        actual = agent_outcomes.evaluations(db,agent.actor)
                finally:
                    db.set_trace_callback(None)
                self.assertEqual(db.total_changes,changes)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)
                self.assertEqual(agent_store.encode(actual),agent_store.encode(expected))
                roots = {call.args[2]["goal"]:call.args[2]["usage_ref"] for call in worker.call_args_list}
                self.assertEqual(set(roots),{passed,retried,withdrawn})
                self.assertEqual(roots[retried],retry_roots[-1])
                self.assertEqual(worker.call_count,3)
                # Pending checks share the optional-schema lookup. Only
                # the three actual attempts may still reopen their award.
                self.assertLessEqual(sum("sqlite_master" in sql and "agent_model_awards" in sql
                                         for sql in statements),4)
                self.assertLessEqual(sum("sqlite_master" in sql and "reserved_goals" in sql
                                         for sql in statements),4)
                self.assertLess(len(statements),100)
                # The only full root fetches are the three existing attempts,
                # not one separate fetch for each pending trial.
                self.assertEqual(sum("SELECT r.*,s.goal,s.task FROM agent_model_steps s" in sql
                                     for sql in statements),3)
        # Actual public own-store inspection still returns the full exact
        # private status, never an evaluation for unrelated ungraded work.
        snapshot = agent.inspect()
        actual = {row["id"]:row["evaluation"] for row in snapshot["goals"] if "evaluation" in row}
        self.assertEqual(agent_store.encode(actual),agent_store.encode(expected))
        self.assertNotIn(unrelated,actual)

    def test_pending_trials_without_optional_awards_or_reservations(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        agent=Agent.create(root/"worker","Pending learning")
        expected={}
        for i in range(12):
            check_id=f"separate-check-{i}"
            goal=agent.goal("Check the example.",text="Example complete.",
                            evaluation=dict(check_id=check_id,reviewer="independent",expected="Example complete."))
            if i%2==0:
                self.assertTrue(agent.withdraw_evaluation(check_id))
            expected[goal]=dict(personal_check="withdrawn" if i%2==0 else "pending",
                                shared_award="not_required",eligible=False)
        with agent.store() as db:
            self.assertFalse(agent_outcomes.has_awards(db))
            self.assertFalse(agent_store._reservations(db))
            sql=[]
            before=db.total_changes
            db.set_trace_callback(sql.append)
            try:
                actual=agent_outcomes.evaluations(db,agent.actor)
            finally:
                db.set_trace_callback(None)
            self.assertEqual(actual,expected)
            self.assertEqual(db.total_changes,before)
            self.assertEqual(sum("sqlite_master" in s and "agent_model_awards" in s for s in sql),1)
            self.assertEqual(sum("sqlite_master" in s and "reserved_goals" in s for s in sql),1)

    def test_pending_trials_skip_separate_root_fetch(self):
        self.exercise(False)

    def test_pending_trials_skip_separate_root_fetch_hosted(self):
        self.exercise(True)
