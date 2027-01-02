"""Actual model-local file list in two signed management decisions."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_inference,agent_models,agent_placement
from studio.agent import Agent
from tests import provider_fixtures as http,test_peer_placement as chart_fixture
from tests.test_agent_initiative import Initiative

NAME="private-evidence-713146.txt"
BODY="A private selected local artifact: 7383016."

def local_file_choice(packet, action='list', item=None):
    tools={t["function"]["name"]:t["function"]["parameters"] for t in packet["tools"]}
    schema=tools["local_file"]
    assert "list" in schema["properties"]["action"]["enum"]
    value=dict(action=action,id=item["id"] if item else "",sha256=item["sha256"] if item else "",offset=0,name="",text="")
    if "source" in schema["properties"]:
        value["source"]=None
    return dict(finish_reason="tool_calls",message=dict(role="assistant",content="",
                tool_calls=[dict(type="function",id="list-local",function=dict(name="local_file",arguments=json.dumps(value)))]))

def text_choice(words):
    return dict(finish_reason="stop",message=dict(role="assistant",content=words))

def selected(test,agent,item):
    with agent.store() as db:
        current=db.execute("SELECT request_id FROM agent_model_runs WHERE kind='ordinary' AND state='completed' ORDER BY started DESC").fetchone()
        receipt=agent_inference.receipt(db,agent.actor,current[0])
        actual=receipt["local_results"]["local_file"]["result"]["files"]
        test.assertIn((item['id'],item['name'],item['sha256']),[(r['id'],r['name'],r['sha256']) for r in actual])
        test.assertEqual(receipt["proposal"]["action"],"reconsider")

class ManagementLocalOutcome(TestCase):
    def test_chart_reconsiders_with_the_selected_file_result(self):
        f=chart_fixture.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.agent.memory(enabled=False)
        item=f.agent.file("create",name=NAME,text=BODY)
        f.submit("Ada")
        f.approve(calls=3,review=True)
        calls=[]
        with patch.object(agent_models,"HTTPConnection") as connection:
            conn=connection.return_value
            def respond():
                packet=json.loads(conn.request.call_args.kwargs["body"])
                view=json.loads(packet["messages"][-1]["content"])
                calls.append(view)
                if len(calls)==1:
                    self.assertNotIn(NAME,str(view))
                    choice=local_file_choice(packet)
                elif len(calls)==2:
                    self.assertIn(NAME,str(view))
                    self.assertNotIn(BODY,str(view))
                    choice=local_file_choice(packet,"read",item)
                else:
                    self.assertEqual(len(calls),3)
                    self.assertIn(BODY,str(view))
                    choice=text_choice("I reviewed the local evidence; no chart change now.")
                return http.reply(dict(model="test",choices=[choice],usage=dict(prompt_tokens=30,completion_tokens=20)))
            conn.getresponse.side_effect=respond
            self.assertEqual(agent_placement.idle(f.agent,f.exchange),"ready")
            selected(self,f.agent,item)
            self.assertEqual(agent_placement.status(f.agent,"review")["last"]["reconsider"],True)
            self.assertEqual(agent_placement.idle(Agent(f.agent.path),f.exchange),"ready")
            self.assertEqual(agent_placement.idle(Agent(f.agent.path),f.exchange),"completed")
        self.assertEqual(len(calls),3)
        self.assertFalse(any(r["data"].get("action")=="apply" for r in f.sent))
        self.assertFalse(any(NAME in str(r) or BODY in str(r) for r in f.sent))
        print("MANAGEMENT_LOCAL chart selected true observed true calls",len(calls),flush=True)

    def test_initiative_waits_then_uses_the_selected_file_result(self):
        f=Initiative()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.grant()
        agent=f.w.reopen(0)
        agent.memory(enabled=False)
        item=agent.file("create",name=NAME,text=BODY)
        f.approve(calls=3)
        calls=[]
        def respond():
            packet=json.loads(f.local.request.call_args.kwargs["body"])
            view=json.loads(packet["messages"][-1]["content"])
            calls.append(view)
            if len(calls)==1:
                self.assertNotIn(NAME,str(view))
                choice=local_file_choice(packet)
            elif len(calls)==2:
                self.assertIn(NAME,str(view))
                self.assertNotIn(BODY,str(view))
                choice=local_file_choice(packet,"read",item)
            else:
                self.assertEqual(len(calls),3)
                self.assertIn(BODY,str(view))
                choice=text_choice("I reviewed my local evidence; no public proposal now.")
            return http.reply(dict(model="offline",choices=[choice],usage=dict(prompt_tokens=30,completion_tokens=20)))
        f.local.getresponse.side_effect=respond
        self.assertEqual(f.wake(),"ready")
        selected(self,agent,item)
        self.assertEqual(f.status()["last"],"local")
        self.assertEqual(f.wake(),"waiting")
        self.assertEqual(len(calls),1)
        f.b.publish(dict(kind="opportunity",title="A separate current question",body="Review our sample.",expected="A useful result"),
                    grant=f.b.sync()["grant"],operation="new-evidence")
        self.assertEqual(f.wake(),"ready")
        self.assertEqual(len(calls),2)
        self.assertEqual(f.wake(),"waiting")
        f.b.publish(dict(kind="opportunity",title="Another current question",body="Review our second sample.",expected="A useful result"),
                    grant=f.b.sync()["grant"],operation="more-evidence")
        self.assertEqual(f.wake(),"completed")
        self.assertEqual(len(calls),3)
        records=f.b.sync()["records"]
        self.assertFalse(any(NAME in str(r) or BODY in str(r) for r in records))
        self.assertFalse(any(r["actor"]==f.w.members[0] for r in records))
        print("MANAGEMENT_LOCAL initiative selected true unchanged waiting observed true calls",len(calls),flush=True)

    def test_appearance_uses_selected_local_result_with_same_signed_image(self):
        from tests.test_appearance import Appearance
        from tests.provider_fixtures import reply,response
        f=Appearance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.place()
        candidate=f.client.propose(f.first,rights="self",previous=0)
        placement=f.model(calls=3)
        agent=f.team.agent
        agent.memory(enabled=False)
        item=agent.file("create",name=NAME,text=BODY)
        calls=[]
        images=[]
        def visual_fields(value):
            if isinstance(value,list):
                return [item for child in value for item in visual_fields(child)]
            if isinstance(value,dict):
                if value.get("type")=="input_image":
                    return [value]
                return [item for child in value.values() for item in visual_fields(child)]
            return []
        with patch("studio.client_provider.HTTPSConnection") as connection:
            conn=connection.return_value
            def respond(method,path,*,body,headers):
                packet=json.loads(body)
                view=packet["input"]
                images.append(visual_fields(view))
                self.assertTrue(images[-1])
                self.assertEqual(images[-1],images[0])
                calls.append(view)
                tools={t["name"]:t["parameters"] for t in packet["tools"]}
                if len(calls)<=2:
                    self.assertIn("local_file",tools)
                    if len(calls)==1:
                        self.assertNotIn(NAME,str(view))
                        value=dict(action="list",id="",sha256="",offset=0,name="",text="")
                    else:
                        self.assertIn(NAME,str(view))
                        self.assertNotIn(BODY,str(view))
                        value=dict(action="read",id=item["id"],sha256=item["sha256"],offset=0,name="",text="")
                    if "source" in tools["local_file"]["properties"]:
                        value["source"]=None
                    name="local_file"
                else:
                    self.assertEqual(len(calls),3)
                    self.assertIn(BODY,str(view))
                    self.assertIn("accept",tools["review_appearance"]["properties"]["choice"]["enum"])
                    name="review_appearance"
                    value=dict(choice="accept",text="Reviewed the current image.")
                output=[dict(type="function_call",name=name,call_id="visual-"+str(len(calls)),
                             arguments=json.dumps(value),status="completed")]
                conn.getresponse.return_value=reply(response(output=output,
                    usage=dict(input_tokens=30,output_tokens=8,cost_micros=7)))
            conn.request.side_effect=respond
            self.assertEqual(placement.idle(agent,f.team.exchange),"ready")
            selected(self,agent,item)
            self.assertEqual(placement.idle(Agent(agent.path),f.team.exchange),"ready")
            self.assertEqual(placement.idle(Agent(agent.path),f.team.exchange),"completed")
        self.assertEqual(len(calls),3)
        self.assertEqual(f.client.status()["canonical"]["sha256"],candidate["sha256"])
        self.assertFalse(any(NAME in str(r) or BODY in str(r) for r in f.team.sent))
        print("MANAGEMENT_LOCAL appearance selected true observed true calls",len(calls),flush=True)
