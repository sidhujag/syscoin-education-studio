"""A same-payer dispatch during selected retrieval must not spend the last call
or discard an already paid exact result. Providers are synthetic."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_files,agent_inference as ai,agent_models,agent_store,agent_local
from studio.agent import Agent
from tests import test_agent_semantic as base
from tests.test_agent_iterative import native_reply

class SharedPayerRace(TestCase):
    setUp=base.SemanticFiles.setUp
    connection=base.SemanticFiles.connection
    grant=base.SemanticFiles.grant
    file=base.SemanticFiles.file
    call=base.SemanticFiles.call

    def race(self,when):
        route,other="llama:semantic-native","llama:semantic-other"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer="semantic-payer",private=True,calls=3)
            ai.grant(db,self.a.actor,route=other,payer="semantic-payer",private=True,calls=12)
        self.grant(calls=12,peer_calls=8,peer_budget_micros=50000)
        item=self.file()
        real=agent_models.complete
        turns=[]
        def spend():
            with agent_store.database(self.a.path,detached=True) as db:
                result=ai.infer(db,self.a.actor,"Another independently approved task.",objective="other",
                    request_id="other-payer-job",now=agent_local.now(),route=other,context="private")
            self.assertEqual(result["state"],"completed",result)
        def model(selected,prompt,**kw):
            if selected==base.ROUTE:return real(selected,prompt,**kw)
            if selected==other:return "Independent local answer.",(8,4)
            self.assertEqual(selected,route)
            body=json.loads(prompt);turns.append(body)
            if len(turns)==1:
                tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
                self.assertIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=body["previous_local_results"][agent_files.NAME]["result"]
            self.assertIn("ocean vessel",result["matches"][0]["text"])
            return native_reply("answer","Reviewed the relevant span.")
        goal=self.a.goal("Find the relevant span.",text="Review own file.",loop=dict(route=route,effort="low",steps=4,budget_micros=100000))
        if when=="before":self.on_connect=spend
        if when=="after":self.on_read=spend
        with patch.object(agent_models,"complete",side_effect=model):
            result=self.a.run(goal=goal,steps=4)
            if when=="before":
                # A new actual same-payer operation consumed the future call
                # after reservation but before HTTP request bytes.
                self.assertEqual(len(self.posts),0)
                with self.a.store() as db:
                    helper=db.execute("SELECT state,inputs,outputs FROM agent_model_runs WHERE route=?",(base.ROUTE,)).fetchone()
                    self.assertEqual(tuple(helper),("failed",0,0))
                return
            if when=="after":
                self.assertEqual(len(self.posts),1)
                self.assertEqual(len(turns),1)
                self.assertEqual(result["state"],"ready",result)
                self.assertIn("rolling call or spend allowance",result["reason"])
                self.assertGreater(result["retry_at"],agent_local.now())
                for _ in range(2):
                    parked=Agent(self.a.path).run(goal=goal,steps=4)
                    self.assertNotEqual(parked["state"],"completed",parked)
                    self.assertEqual(len(turns),1)
                    self.assertEqual(len(self.posts),1)
                with self.a.store() as db:
                    proposal=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE route=? ORDER BY rowid LIMIT 1",(route,)).fetchone()[0])
                    effect,=proposal["own_effects"]
                    self.assertEqual(effect["result"]["state"],"completed")
                    self.assertIn("ocean vessel",effect["result"]["matches"][0]["text"])
                future=agent_local.now()+86430
                with patch.object(agent_local,"now",return_value=future):
                    result=Agent(self.a.path).run(goal=goal,steps=4)
            self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(turns),2)
        self.assertEqual(len(self.posts),1)
        print("SEMANTIC_SHARED_PAYER_RACE",when,len(turns),len(self.posts),result["state"],flush=True)

    def test_after_reservation_before_post_revalidates_shared_room(self):
        self.race("before")

    def test_paid_result_survives_independent_later_payer_consumption(self):
        self.race("after")
