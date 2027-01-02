"""Pro R5: shared payer room and separate standing goal money must both leave a decision."""
import json,os
from unittest import TestCase
from unittest.mock import patch
from studio import agent_files,agent_inference as ai,agent_models,agent_semantic as semantic,agent_iterative,agent_assignment,agent_local
from studio.agent import Agent
from tests import test_agent_semantic as sem,test_agent_assignment as assigned
from tests.borrowed_fixture import setup_fixture

class GoalMoney(TestCase):
    connection=sem.SemanticFiles.connection
    grant=sem.SemanticFiles.grant
    call=sem.SemanticFiles.call
    file=sem.SemanticFiles.file
    def execute(self,budget):
        case=setup_fixture(self,assigned.Assigned())
        approve=case.approve
        case.approve=lambda **kw:approve(allow_paid=True,**kw)
        case.prepare(calls=8,model_calls=12)
        self.a=case.agent
        self.posts=[]
        self.on_connect=lambda:None
        self.on_read=lambda:None
        self.bad=""
        self.dynamic_usage=False
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":sem.KEY},clear=False))
        self.enterContext(patch.object(semantic,"HTTPSConnection",self.connection))
        route="openai:gpt-5.4-mini"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer="self",private=True,calls=20,budget_micros=100000,
                     key_env="OPENAI_API_KEY",input_rate=1,output_rate=1)
        self.grant(payer="self",calls=20,budget_micros=100000,input_rate=3000)
        self.a.prefer(route,effort="low")
        self.a.continuation(dict(route=route,effort="low",steps=5,budget_micros=budget))
        item=self.file("ocean vessel")
        goal=case.start()
        turns=[]
        def choose(selected,prompt,**kw):
            if selected==sem.ROUTE:return assigned._native_complete(selected,prompt,**kw)
            self.assertEqual(selected,route)
            body=json.loads(prompt)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            actions=tool["parameters"]["properties"]["action"]["enum"]
            turns.append(actions)
            if len(turns)==1:
                self.assertIn("semantic",actions)
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=body["previous_local_results"][agent_files.NAME]["result"]
            if result.get("state")=="held":
                self.assertFalse(self.posts)
                action=self.call(item,"literal-after-held")
                action["arguments"].update(action="search",name="",text="ocean vessel")
                return agent_models.native_turn("",action,kw["functions"]),(30,8)
            self.assertEqual(result["sha256"],item["sha256"])
            self.assertIn("ocean vessel",result["matches"][0]["text"])
            return assigned.task_update("Checked the exact file span."),(30,8)
        case.model.side_effect=choose
        states=[]
        for _ in range(5):
            state=case.wake()
            states.append(state)
            if state in ("waiting","completed","held","unknown","failed"):break
        with self.a.store() as db:
            ledger=[dict(r) for r in db.execute("""SELECT r.kind,r.route,r.state,r.reserve,r.cost,r.request_id
              FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
              WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
            used,unknown=agent_assignment._counts(db,self.a.actor,goal)
            goal_state=dict(db.execute("SELECT state,reason FROM goals WHERE id=?",(goal,)).fetchone())
            actual_budget=json.loads(agent_iterative.policy(db,goal)["config"])["budget_micros"]
            money=ai.own_allowance(db,self.a.actor,agent_local.now(),route=route)[route]["remaining_micros"]
        task=case.history()["task"]["state"]
        result=dict(budget=budget,actual_budget=actual_budget,states=states,turns=len(turns),posts=len(self.posts),
                    goal=goal_state,task=task,used=used,unknown=unknown,ledger=ledger,payer_room=money)
        print("GOAL_MONEY",json.dumps(result),flush=True)
        self.assertEqual(actual_budget,budget)
        self.assertFalse(unknown)
        self.assertGreater(money,1000)
        self.assertNotIn("ocean vessel",str(case.history()["events"]))
        return result
    def test_goal_room_preserves_ordinary_answer(self):
        high=self.execute(100000)
        self.assertEqual(high["task"],"submitted")
        self.assertEqual(high["posts"],1)
        first,helper,answer=high["ledger"]
        self.assertEqual((first["kind"],helper["kind"],answer["kind"]),("ordinary","helper","ordinary"))
        self.assertGreater(first["reserve"],0)
        cap=sum(max(row["reserve"] or 0,row["cost"] or 0) for row in (first,helper))
        tight=self.execute(cap)
        self.assertEqual(tight["posts"],0,"Helper exhausted the separate standing goal allowance")
        self.assertEqual(tight["task"],"submitted")
        self.assertEqual(tight["turns"],3)
