"""Private file queries with a shared payer, embedding and conversation grant."""
from tests import test_agent_semantic as base
from tests.test_agent_iterative import native_reply
from studio import agent_inference as ai,agent_files,agent_models
from studio.agent import Agent
from unittest.mock import patch
from unittest import TestCase
import json

class SearchCalls(TestCase):
    setUp=base.SemanticFiles.setUp
    grant=base.SemanticFiles.grant
    file=base.SemanticFiles.file
    connection=base.SemanticFiles.connection
    call=base.SemanticFiles.call
    def check(self,chat,lookup,*,prior=0):
        route='llama:semantic-native'
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer="semantic-payer",private=True,calls=chat)
        self.grant(calls=lookup)
        f=self.file("An ocean vessel arrives tomorrow.")
        steps=[]
        complete=agent_models.complete
        def choose(selected,prompt,**kw):
            if selected==base.ROUTE:return complete(selected,prompt,**kw)
            self.assertEqual(selected,route)
            menu=next(t for t in kw["functions"] if t["name"]==agent_files.NAME)
            allowed=menu["parameters"]["properties"]["action"]["enum"]
            result=json.loads(prompt).get("previous_local_results",{}).get("local_file",{}).get("result",{})
            if not steps:
                action=self.call(f)
                if "semantic" not in allowed:
                    action["arguments"].update(action="search",name="",text="ocean vessel")
                steps.append(action["arguments"]["action"])
                return agent_models.native_turn("",action,kw["functions"]),(30,8)
            steps.append("answer")
            self.assertIn("ocean vessel",result["matches"][0]["text"])
            return native_reply("answer","An ocean vessel arrives tomorrow.")
        if prior:
            goal=self.a.goal("Earlier task.",loop=dict(route=route,effort="low",steps=1,budget_micros=100000))
            with patch.object(agent_models,"complete",return_value=native_reply("answer","Ready.")):
                self.assertEqual(self.a.run(goal=goal)["state"],"completed")
        goal=self.a.goal("Find the transport line.",text="Use the local file.",loop=dict(route=route,effort="low",steps=3,budget_micros=100000))
        with patch.object(agent_models,"complete",side_effect=choose):
            polls=[Agent(self.a.path).run(goal=goal,steps=1) for i in range(3)]
        with self.a.store() as db:
            rows=list(map(tuple,db.execute("SELECT kind,state,dispatches FROM agent_model_runs ORDER BY rowid")))
        print(json.dumps(dict(chat=chat,lookup=lookup,prior=prior,steps=steps,states=[r["state"] for r in polls],
                 reason=polls[-1].get("reason"),posts=len(self.posts),runs=rows)),flush=True)
        self.assertEqual(polls[-1]["state"],"completed")
        self.assertEqual(steps[-1],"answer")
        self.assertEqual(len(self.posts),int(chat-prior>=3 and lookup-prior>=2))
    def test_two_each(self): self.check(2,2)
    def test_short_chat(self): self.check(2,12)
    def test_earlier_call(self): self.check(3,12,prior=1)
    def test_tight_embedding(self): self.check(3,2)
    def test_three_each(self): self.check(3,3)
    def test_literal_only(self): self.check(2,1)
    def test_earlier_exact(self): self.check(4,3,prior=1)
