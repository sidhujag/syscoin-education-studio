"""Actual native selected local result versus optional study continuation."""
import json
from unittest.mock import patch
from studio import agent_cloud,agent_inference,agent_peer_work as work
from tests import test_agent_peer_work as workers
from tests.provider_fixtures import reply,response

ROUTE="openai:test-chat"
BODY="Exact selected local file result 3170683."

class StudyLocalOutcome(workers.Workers):
    def setUp(self):
        self.start()

    def setup_case(self,memory):
        agent=self.team.reopen(0)
        agent_cloud.grant_model(agent,"sample",ROUTE,value="test-agent-fake-provider",
            private=True,input_rate=10,output_rate=5,calls=16,budget_micros=50000)
        agent.prefer(ROUTE,effort="low")
        agent.memory(enabled=memory)
        item=agent.file("create",name="private-source.txt",text=BODY)
        question="Read the exact local file "+item["id"]+" with digest "+item["sha256"]+"."
        return agent,item,question

    def run_case(self,study,memory):
        agent,item,question=self.setup_case(memory)
        if study:
            work.approve(agent,operation="read-case",objective=self.team.goal,topic="Read a selected local file",
                cases=[dict(input=question,output=BODY)],calls=2,batches=0,
                choose=True,allow_paid=True,share=False,transport=self.transport)
        else:
            goal=agent.goal("Read a selected local file.",text=question,
                loop=dict(route=ROUTE,effort="low",steps=4,budget_micros=10000))
        calls=[]
        observed=[]
        def request(method,path,*,body,headers):
            packet=json.loads(body)
            calls.append(packet)
            if len(calls)==1:
                self.assertIn(item["id"],str(packet["input"]))
                self.assertIn(item["sha256"],str(packet["input"]))
                self.assertNotIn(BODY,str(packet["input"]))
                tool=next(t for t in packet["tools"] if t["name"]=="local_file")
                self.assertIn("read",tool["parameters"]["properties"]["action"]["enum"])
                value=dict(action="read",id=item["id"],sha256=item["sha256"],offset=0,name="",text="")
                if "source" in tool["parameters"]["properties"]:
                    value["source"]=None
                output=[dict(type="function_call",name="local_file",call_id="file-read",
                             arguments=json.dumps(value),status="completed")]
            else:
                self.assertEqual(len(calls),2)
                exposed=BODY in str(packet["input"])
                observed.append(exposed)
                answer=BODY if exposed else "The selected result is unavailable."
                output=[dict(type="message",role="assistant",status="completed",
                             content=[dict(type="output_text",text=answer)])]
            conn.getresponse.return_value=reply(response(output=output,
                usage=dict(input_tokens=30,output_tokens=8,cost_micros=7)))
        with patch("studio.client_provider.HTTPSConnection") as connection:
            conn=connection.return_value
            conn.request.side_effect=request
            first=self.tick(0) if study else agent.run(goal=goal,steps=1)["state"]
            self.assertEqual(first,"ready")
            self.assertEqual(len(calls),1)
            with agent.store() as db:
                local=db.execute("SELECT request_id FROM agent_model_runs WHERE kind='ordinary' AND state='completed'").fetchone()
                receipt=agent_inference.receipt(db,agent.actor,local[0])
                selected=receipt["local_results"]["local_file"]["result"]
                self.assertEqual((selected["id"],selected["sha256"],selected["text"]),(item["id"],item["sha256"],BODY))
                self.assertEqual(receipt["proposal"]["action"],"reconsider")
            result=self.finish(0,"read-case") if study else agent.run(goal=goal,steps=1)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(observed),1)
        print("STUDY_LOCAL_OUTCOME",study,memory,"selected",bool(selected),"observed",observed[0],"calls",len(calls),flush=True)
        if study:
            self.assertTrue(observed[0])
            self.assertEqual((result["passed"],result["model_calls"]),(1,2))
        else:
            self.assertTrue(observed[0])
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(result["text"],BODY)
        self.assertFalse(any(p.get("action") in ("deliver","post","files") for p in self.packets))
        self.assertFalse(any(p.get("data",{}).get("action")=="publish" for p in self.packets))

    def test_private_study_memory_off(self):self.run_case(True,False)
    def test_private_study_memory_on(self):self.run_case(True,True)
    def test_private_work_memory_off(self):self.run_case(False,False)

    def test_multiple_selected_results_survive_cold_steps_but_not_another_study(self):
        agent,item,question=self.setup_case(False)
        other_body="A second exact selected result 9016142."
        other=agent.file("create",name="second-source.txt",text=other_body)
        question+=" Also read "+other["id"]+" with digest "+other["sha256"]+"."
        answer=BODY+" "+other_body
        work.approve(agent,operation="multiple",objective=self.team.goal,topic="Read selected local files",
            cases=[dict(input=question,output=answer)],calls=4,batches=0,
            choose=True,allow_paid=True,share=False,transport=self.transport)
        calls=[]
        def request(method,path,*,body,headers):
            packet=json.loads(body)
            calls.append(packet)
            view=str(packet["input"])
            if len(calls)<=2:
                self.assertNotIn(other_body,view)
                if len(calls)==1:
                    self.assertNotIn(BODY,view)
                else:
                    self.assertIn(BODY,view)
                selected=item if len(calls)==1 else other
                value=dict(action="read",id=selected["id"],sha256=selected["sha256"],offset=0,name="",text="")
                tool=next(t for t in packet["tools"] if t["name"]=="local_file")
                if "source" in tool["parameters"]["properties"]:
                    value["source"]=None
                output=[dict(type="function_call",name="local_file",call_id="read-"+str(len(calls)),
                    arguments=json.dumps(value),status="completed")]
            else:
                if len(calls)<=4:
                    self.assertIn(BODY,view)
                    self.assertIn(other_body,view)
                    words="Not yet the exact combined answer." if len(calls)==3 else answer
                else:
                    self.assertEqual(len(calls),5)
                    self.assertNotIn(BODY,view)
                    self.assertNotIn(other_body,view)
                    words="Independent."
                output=[dict(type="message",role="assistant",status="completed",
                       content=[dict(type="output_text",text=words)])]
            conn.getresponse.return_value=reply(response(output=output,
                usage=dict(input_tokens=30,output_tokens=8,cost_micros=7)))
        with patch("studio.client_provider.HTTPSConnection") as connection:
            conn=connection.return_value
            conn.request.side_effect=request
            for i in range(3):
                self.assertEqual(self.tick(0),"ready")
                self.assertEqual(len(calls),i+1)
                # Each decision is backed by the persisted private receipt after reopen.
                reopened=self.team.reopen(0)
                with reopened.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='ordinary' AND state='completed'").fetchone()[0],i+1)
            result=self.finish(0,"multiple")
            self.assertEqual((result["passed"],result["model_calls"]),(1,4))
            work.approve(self.team.reopen(0),operation="independent",objective=self.team.goal,
                topic="Independent case",cases=[dict(input="A separate case.",output="Independent.")],
                calls=1,batches=0,choose=True,allow_paid=True,share=False,transport=self.transport)
            result=self.finish(0,"independent")
            self.assertEqual((result["passed"],result["model_calls"]),(1,1))
        self.assertEqual(len(calls),5)
        self.assertFalse(any(p.get("data",{}).get("action")=="publish" for p in self.packets))
