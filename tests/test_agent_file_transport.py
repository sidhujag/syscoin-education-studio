"""Offline OpenAI inline-file wire primitive, never a hosted upload."""
from base64 import b64decode
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_models as models, model
from tests import provider_fixtures as http

ROUTE = "openai:gpt-6.3-astra"
KEY = "synthetic-provider-key"
BODY = 'Exact π café\nquoted "source" text.'.encode()
SOURCE = "file:" + "a"*64


def file(content=BODY, *, source=SOURCE, digest=None, mime="text/plain"):
    return models._FileInput(source,digest or sha256(content).hexdigest(),content,mime)


def counted(n=125):
    return http.reply(dict(object="response.input_tokens",input_tokens=n))


class InlineFile(TestCase):
    def test_exact_explicit_text_file_stateless_request_and_usage(self):
        order=[]
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.connect.side_effect=lambda: order.append("connect")
            client.request.side_effect=lambda *a,**kw: order.append(a[1])
            client.getresponse.side_effect=[counted(),http.reply(http.response())]
            selected=file()
            quote=models._count_file(ROUTE,"Read the selected exact source.",effort="low",key=KEY,
                limit=1024,file_input=selected,before_post=lambda:order.append("current"))
            order.append(("admit",quote.tokens))
            answer,counts=models.complete(ROUTE,"Read the selected exact source.",effort="low",
                key=KEY,_file_input=selected,_file_count=quote,before_post=lambda:order.append("current"))
            self.assertEqual(tuple(counts),(125,34))
            self.assertEqual(json.loads(answer),http.RESULT)
            self.assertEqual(order,["connect","current","/v1/responses/input_tokens",("admit",125),
                "connect","current","/v1/responses"])
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses"))
            wire=json.loads(client.request.call_args.kwargs["body"])
            self.assertFalse(wire["store"])
            counted_wire=json.loads(client.request.call_args_list[0].kwargs["body"])
            self.assertEqual(counted_wire,{k:v for k,v in wire.items() if k not in ("store","max_output_tokens")})
            self.assertNotIn("previous_response_id",wire)
            self.assertNotIn("tools",wire)
            text,attached=wire["input"][0]["content"]
            self.assertEqual(text,dict(type="input_text",text="Read the selected exact source."))
            self.assertEqual(attached["type"],"input_file")
            self.assertEqual(attached["filename"],"source-"+SOURCE[5:]+".txt")
            self.assertEqual(b64decode(attached["file_data"].split(",",1)[1],validate=True),BODY)
            self.assertTrue(attached["file_data"].startswith("data:text/plain;base64,"))
            self.assertNotIn(KEY,client.request.call_args.kwargs["body"].decode())
            self.assertEqual(transport.call_args.args,("api.openai.com",))
            self.assertEqual(transport.call_count,2)

    def test_no_provider_file_on_default_route(self):
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=http.reply(http.response())
            models.complete(ROUTE,"Ordinary local read text.",effort="low",key=KEY)
            wire=json.loads(client.request.call_args.kwargs["body"])
            self.assertEqual(wire["input"],"Ordinary local read text.")
            self.assertFalse(wire["store"])

    def test_bad_revision_unsupported_route_secret_and_wire_limit_never_connect(self):
        cases=[
            (ROUTE,file(digest="b"*64),lambda:None),
            (ROUTE,file(source="private/path.txt"),lambda:None),
            (ROUTE,file(b"\xff"),lambda:None),
            (ROUTE,file(mime="application/unsupported"),lambda:None),
            (ROUTE,file(KEY.encode()),lambda:None),
            (ROUTE,file(b"x"*model.MAX_REQUEST_BYTES),lambda:None),
            (ROUTE,file(),None),
            ("anthropic:example",file(),lambda:None),
            (models.LOCAL[0],file(),lambda:None),
        ]
        with patch("studio.client_provider.HTTPSConnection") as transport:
            for route,chosen,guard in cases:
                with self.subTest(route=route,source=chosen.source,size=len(chosen.content)):
                    with self.assertRaises(model.StepError) as rejected:
                        models._count_file(route,"Inspect.",effort="low",key=KEY,limit=1024,
                            file_input=chosen,before_post=guard)
                    self.assertTrue(rejected.exception.unspent)
            transport.assert_not_called()

    def test_current_source_guard_refusal_never_posts(self):
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            def revoked():
                raise model.StepError("Selected revision no longer current.",unspent=True)
            with self.assertRaises(model.StepError) as denied:
                models._count_file(ROUTE,"Inspect.",effort="low",key=KEY,limit=1024,
                    file_input=file(),before_post=revoked)
            self.assertTrue(denied.exception.unspent)
            client.request.assert_not_called()
            client.getresponse.assert_not_called()

    def test_pdf_count_exact_tools_and_paid_budget_refusal(self):
        body=b"%PDF-1.7\nopaque \xff bytes\n%%EOF"
        functions=({"type":"function","name":"read_next","description":"Read next source.",
                    "parameters":{"type":"object","properties":{},"required":[],"additionalProperties":False}},)
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=counted(9000)
            selected=file(body,mime="application/pdf")
            quote=models._count_file(ROUTE,"Review selected PDF.",effort="low",key=KEY,limit=1024,
                functions=functions,instructions="Preserve source.",file_input=selected,before_post=lambda:None)
            self.assertEqual(quote.tokens,9000)
            # A local owner allowance can reject this count without ever invoking generation.
            self.assertGreater(quote.tokens,1000)
            self.assertEqual(client.request.call_count,1)
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))
            wire=json.loads(client.request.call_args.kwargs["body"])
            self.assertEqual(wire["instructions"],"Preserve source.")
            self.assertEqual(wire["tools"][0]["name"],"read_next")
            part=wire["input"][0]["content"][1]
            self.assertTrue(part["file_data"].startswith("data:application/pdf;base64,"))
            self.assertEqual(b64decode(part["file_data"].split(",",1)[1],validate=True),body)
            self.assertNotIn("store",wire)
            self.assertNotIn("max_output_tokens",wire)

    def test_count_error_and_second_source_refusal_never_generate(self):
        for response in (http.reply({"object":"response.input_tokens","input_tokens":True}),
                         http.reply({"object":"wrong","input_tokens":3}),
                         http.reply({"object":"response.input_tokens","input_tokens":-1}),
                         http.reply({"error":{"code":"unavailable"}},status=503)):
            with patch("studio.client_provider.HTTPSConnection") as transport:
                client=transport.return_value
                client.getresponse.return_value=response
                with self.assertRaises(model.StepError) as denied:
                    models._count_file(ROUTE,"Inspect.",effort="low",key=KEY,limit=1024,
                        file_input=file(),before_post=lambda:None)
                self.assertTrue(denied.exception.unspent)
                self.assertEqual(client.request.call_count,1)
                self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=counted()
            checks=[]
            def current():
                checks.append(True)
                if len(checks)==2:
                    raise model.StepError("Source retired after count.",unspent=True)
            selected=file()
            quote=models._count_file(ROUTE,"Inspect.",effort="low",key=KEY,limit=1024,file_input=selected,
                before_post=current)
            with self.assertRaises(model.StepError) as denied:
                models.complete(ROUTE,"Inspect.",effort="low",key=KEY,_file_input=selected,
                    before_post=current,_file_count=quote)
            self.assertTrue(denied.exception.unspent)
            self.assertEqual(checks,[True,True])
            self.assertEqual(client.request.call_count,1)
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))

    def test_count_cannot_be_reused_for_changed_prompt_file_or_schema(self):
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=counted()
            selected=file()
            quote=models._count_file(ROUTE,"Inspect.",effort="low",key=KEY,limit=1024,file_input=selected,
                before_post=lambda:None)
            for prompt,chosen,instructions,proof in (
                    ("Different input.",selected,"",quote),
                    ("Inspect.",file(b"changed"),"",quote),
                    ("Inspect.",selected,"Changed instructions.",quote),
                    ("Inspect.",selected,"",None)):
                with self.assertRaises(model.StepError) as denied:
                    models.complete(ROUTE,prompt,effort="low",key=KEY,instructions=instructions,
                        _file_input=chosen,_file_count=proof,before_post=lambda:None)
                self.assertTrue(denied.exception.unspent)
            self.assertEqual(client.request.call_count,1)
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))


class FileAdmission(TestCase):
    def setUp(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.a=Agent.create(self.root/"actor","Actor")
        self.enterContext(patch.dict(os.environ,{"TEST_FILE_MODEL":KEY}))
        self.grant()

    def grant(self,*,private=True,budget=1000,calls=1):
        from studio import agent_inference as ai
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=ROUTE,key_env="TEST_FILE_MODEL",private=private,
                     payer="own",calls=calls,budget_micros=budget,input_rate=1000,output_rate=1000)

    def make_file(self):
        from studio import agent_files
        body=b"%PDF-1.7\nopaque \xff content\n%%EOF"
        with self.a.store(write=True) as db:
            item=agent_files.put_bytes(db,self.a.actor,name="report.pdf",mime="application/pdf",raw=body,
                operation="source")
        return item,body

    def invoke(self,item,request="explicit"):
        from studio import agent_inference as ai,agent_store
        with agent_store.database(self.a.path,detached=True) as db:
            return ai.infer_file(db,self.a.actor,"Inspect the exact selected document.",file_selection=(item["id"],item["sha256"]),
                objective="review",request_id=request,now=100,route=ROUTE,effort="low",context="private",output_limit=64)

    def receipt(self,request="explicit"):
        from studio import agent_inference as ai
        with self.a.store() as db:
            return ai.receipt(db,self.a.actor,request)

    def test_free_count_over_budget_does_not_consume_paid_attempt_then_exact_success(self):
        item,body=self.make_file()
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=counted(9000)
            held=self.invoke(item)
            self.assertEqual(held["state"],"held",held)
            self.assertIsNone(held["usage_ref"])
            self.assertIsNone(self.receipt())
            self.assertEqual(client.request.call_count,1)
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))
            client.getresponse.side_effect=[counted(120),http.reply(http.response(usage={
                "input_tokens":120,"output_tokens":16,"cost_micros":136}))]
            result=self.invoke(item)
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(result["tokens"],dict(input_tokens=120,output_tokens=16))
            self.assertEqual(result["cost_micros"],136)
            self.assertEqual(result["dispatches"],1)
            self.assertEqual(client.request.call_count,3)
            count_payload=json.loads(client.request.call_args_list[-2].kwargs["body"])
            paid_payload=json.loads(client.request.call_args_list[-1].kwargs["body"])
            self.assertEqual(count_payload,{k:v for k,v in paid_payload.items() if k not in ("store","max_output_tokens")})
            part=paid_payload["input"][0]["content"][1]
            self.assertEqual(b64decode(part["file_data"].split(",",1)[1],validate=True),body)
            self.assertEqual(self.invoke(item),result)
            self.assertEqual(client.request.call_count,3)

    def test_unapproved_private_route_never_counts(self):
        item,_=self.make_file()
        self.grant(private=False)
        with patch("studio.client_provider.HTTPSConnection") as transport:
            result=self.invoke(item)
            self.assertEqual(result["state"],"held",result)
            self.assertIsNone(self.receipt())
            transport.assert_not_called()

    def test_changed_source_before_or_during_count_never_pays(self):
        from studio import agent_files
        for when in ("connect","count"):
            with self.subTest(when=when):
                with self.a.store(write=True) as db:
                    item=agent_files.put_bytes(db,self.a.actor,name="source.txt",mime="text/plain",
                        raw=b"Original.",encoding="utf-8",operation=when)
                def retire(*args,**kwargs):
                    with self.a.store(write=True) as db:
                        agent_files.append_bytes(db,self.a.actor,item["id"],item["sha256"],item["bytes"],b" Changed.")
                with patch("studio.client_provider.HTTPSConnection") as transport:
                    client=transport.return_value
                    client.getresponse.return_value=counted(120)
                    if when=="connect":
                        client.connect.side_effect=retire
                    else:
                        client.request.side_effect=retire
                    result=self.invoke(item,request=when)
                    self.assertEqual(result["state"],"held",result)
                    self.assertIsNone(self.receipt(when))
                    self.assertEqual(client.request.call_count,0 if when=="connect" else 1)

    def test_revoked_grant_after_count_never_reserves_or_pays(self):
        from studio import agent_inference as ai
        item,_=self.make_file()
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.return_value=counted(120)
            def revoke(*args,**kwargs):
                with self.a.store(write=True) as db:
                    ai.revoke(db,self.a.actor,ROUTE)
            client.request.side_effect=revoke
            result=self.invoke(item)
            self.assertEqual(result["state"],"held",result)
            self.assertIsNone(self.receipt())
            self.assertEqual(client.request.call_count,1)


def inspect_response(item):
    return http.reply(http.response(output=[dict(type="function_call",name="local_file",
        call_id="selected-file",status="completed",arguments=json.dumps(dict(action="inspect",
            id=item["id"],sha256=item["sha256"],name="",offset=0,text="")))],
        usage=dict(input_tokens=30,output_tokens=8,cost_micros=38)))


def final_response():
    return http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",
        content=[dict(type="output_text",text="I inspected the selected document.")])],
        usage=dict(input_tokens=120,output_tokens=16,cost_micros=136)))


class NativeInspection(TestCase):
    def create(self,agent):
        from studio import agent_files
        body=b"%PDF-1.7\nprivate opaque \xff source\n%%EOF"
        with agent.store(write=True) as db:
            item=agent_files.put_bytes(db,agent.actor,name="inspection.pdf",mime="application/pdf",
                raw=body,operation="native-inspection")
        return item,body

    def grant(self,agent):
        import os
        from studio import agent_inference as ai
        self.enterContext(patch.dict(os.environ,{"TEST_FILE_MODEL":KEY}))
        with agent.store(write=True) as db:
            ai.grant(db,agent.actor,route=ROUTE,key_env="TEST_FILE_MODEL",private=True,
                     payer="own",calls=8,budget_micros=1000000,input_rate=1000,output_rate=1000)
        agent.prefer(ROUTE)

    def verify_wire(self,client,item,body):
        calls=client.request.call_args_list
        self.assertEqual([x.args for x in calls],[("POST","/v1/responses"),
            ("POST","/v1/responses/input_tokens"),("POST","/v1/responses")])
        first,count,paid=[json.loads(x.kwargs["body"]) for x in calls]
        self.assertIsInstance(first["input"],str)
        fn=next(x for x in first["tools"] if x["name"]=="local_file")
        self.assertIn("inspect",fn["parameters"]["properties"]["action"]["enum"])
        self.assertEqual(count,{k:v for k,v in paid.items() if k not in ("store","max_output_tokens")})
        part=paid["input"][0]["content"][1]
        self.assertEqual(b64decode(part["file_data"].split(",",1)[1],validate=True),body)
        self.assertFalse(paid["store"])
        self.assertIn(item["id"],paid["input"][0]["content"][0]["text"])
        self.assertNotIn(body.decode(errors="ignore"),paid["input"][0]["content"][0]["text"])

    def test_work_native_explicit_inspection_cold_continuation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        from studio import agent_files
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Worker")
        self.grant(agent)
        item,body=self.create(agent)
        goal=agent.goal("Inspect the selected document.",text="Use "+item["id"]+" revision "+item["sha256"],
            loop=dict(route=ROUTE,effort="low",steps=4,budget_micros=1000000))
        with agent.store() as db:
            native=agent_files.contract(db,agent.actor)[0]
            self.assertNotIn("inspect",native["parameters"]["properties"]["action"]["enum"])
        with self.assertRaises(ValueError):
            agent.file("inspect",id=item["id"],sha256=item["sha256"])
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.side_effect=[inspect_response(item),counted(120),final_response()]
            first=agent.run(goal=goal,steps=1)
            self.assertEqual(first["state"],"ready",first)
            self.assertEqual(client.request.call_count,1)
            current=Agent(agent.path)
            done=current.run(goal=goal,steps=1)
            self.assertEqual(done["state"],"completed",done)
            self.assertEqual(done["text"],"I inspected the selected document.")
            self.verify_wire(client,item,body)
            self.assertEqual(current.run(goal=goal),done)
            self.assertEqual(client.request.call_count,3)

    def test_signed_owner_native_inspection_does_not_publish_file_bytes(self):
        from studio import agent_arrival_mail as mail,agent_models
        from studio.agent import Agent
        from tests.borrowed_fixture import setup_fixture
        from tests.test_agent_owner_unified import OwnerUnified
        actual_complete=agent_models.complete
        f=setup_fixture(self,OwnerUnified())
        f.agent.memory(enabled=False)
        f.hide_anchor=True
        self.grant(f.agent)
        f.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=1000000))
        item,body=self.create(f.agent)
        f.model.side_effect=actual_complete
        with patch("studio.client_provider.HTTPSConnection") as transport:
            client=transport.return_value
            client.getresponse.side_effect=[inspect_response(item),counted(120),final_response()]
            self.assertEqual(mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"ready")
            self.assertFalse(f.delivered)
            self.assertEqual(client.request.call_count,1)
            self.assertEqual(mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"completed")
            self.verify_wire(client,item,body)
            self.assertEqual(f.delivered[0]["text"],"I inspected the selected document.")
            self.assertNotIn("private opaque",str(f.delivered))
            self.assertNotIn("private opaque",str(f.requests))
