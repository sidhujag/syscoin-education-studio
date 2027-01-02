"""Can a worker choose file search, read it and submit within its allowance?"""
from unittest import TestCase
from unittest.mock import patch
import json,os
from tests import test_agent_semantic as helpers,test_agent_assignment as assigned
from tests.borrowed_fixture import setup_fixture
from studio import agent_assignment, agent_models, agent_files, agent_semantic as semantic

class Payer(TestCase):
    connection=helpers.SemanticFiles.connection
    call=helpers.SemanticFiles.call
    grant=helpers.SemanticFiles.grant
    file=helpers.SemanticFiles.file
    def check(self,calls,*,paid=True,steps=5,chat=5,lookup=12):
        f=setup_fixture(self,assigned.Assigned())
        approve=f.approve
        f.approve=lambda **args:approve(**args,allow_paid=paid)
        f.prepare(calls=calls,model_calls=chat)
        self.a=f.agent
        self.posts=[]
        self.on_connect=self.on_read=lambda:None
        self.bad=""
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":helpers.KEY},clear=False))
        self.enterContext(patch.object(semantic,"HTTPSConnection",self.connection))
        self.grant(payer="self",calls=lookup)
        self.a.continuation(dict(route=assigned.base.LOCAL,effort="low",steps=steps,budget_micros=100000))
        file=self.file("The ocean vessel will depart on Tuesday.")
        goal=f.start()
        turns=[]
        def choose(route,prompt,**kw):
            if route==helpers.ROUTE:
                return assigned._native_complete(route,prompt,**kw)
            doc=json.loads(prompt)
            offered=any(t["name"]==agent_files.NAME and "semantic" in t["parameters"]["properties"]["action"]["enum"] for t in kw["functions"])
            turns.append([doc.get('remaining_decisions'),doc.get('remaining_steps'),offered])
            if len(turns)==1:
                action=self.call(file)
                if not offered:
                    action["arguments"].update(action="search",name="",text="ocean vessel")
                return agent_models.native_turn("",action,kw["functions"]),(30,8)
            if len(turns)>1:
                result=doc["previous_local_results"][agent_files.NAME]["result"]
                if turns[0][-1]: self.assertEqual(result["state"],"completed")
                self.assertIn("ocean vessel",result["matches"][0]["text"])
            return assigned.task_update("Results from the available evidence."),(30,8)
        f.model.side_effect=choose
        wakes=[f.wake() for _ in range(4)]
        with self.a.store() as db:
            used,unknown=agent_assignment._counts(db,self.a.actor,goal)
            state,reason=db.execute("select state,reason from goals where id=?",(goal,)).fetchone()
            records=list(map(tuple,db.execute("select kind,state,inputs from agent_model_runs order by rowid")))
        task=f.history()["task"]["state"]
        print(json.dumps(dict(chat=chat,lookup=lookup,calls=calls,paid=paid,steps=steps,offers=turns,wakes=wakes,used=used,goal=state,reason=reason,task=task,records=records,posts=len(self.posts))),flush=True)
        self.assertFalse(unknown)
        self.assertLessEqual(used+2,calls)
        self.assertEqual(len(self.posts),int(paid and calls>=5 and steps>=2 and chat>=5 and lookup>=4))
        self.assertEqual(task,"submitted")

    def test_chat_four(self): self.check(6,chat=4)
    def test_both_four(self): self.check(6,chat=4,lookup=4)
    def test_chat_five(self): self.check(6,chat=5)
    def test_embedding_four(self): self.check(5,chat=5,lookup=4)
    def test_unpaid(self): self.check(6,paid=False)
    def test_literal(self): self.check(4,chat=4)
