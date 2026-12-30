"""Actual native narration is private; outward reply limits apply only to delivery."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail, agent_context, agent_models, agent_recall, agent_shared, agent_store
from studio.agent import Agent
from tests import test_agent_owner_unified as own


class NativePrivateNarration(TestCase):
    def fixture(self):
        f=own.OwnerUnified();f.setUp();self.addCleanup(f.doCleanups)
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        return f

    def check_private(self, *, resource, size):
        f=self.fixture()
        marker="MULBERRY-1893: "
        core=(marker+"Current synthetic measurement is available. "*(size//40+1))[:size]
        private="  "+core+"  "
        final="PLUM-6271: The actual check is complete."
        calls=[]
        prompts=[]
        initial_private=None
        if resource:
            if size>63000:
                initial_private=("WILLOW-7195: Consider the actual inventory. "*1600)[:64000]
                f.model.side_effect=None
                f.model.return_value=(agent_models.NativeTurn(initial_private,dict(id="inventory",name="list_resources",arguments={})),(30,400))
                self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,resources=True),"ready")
            else:
                f.begin_tool("resources")
            entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
            self.enterContext(patch.object(agent_shared,"menu",return_value=[entry]))
            self.enterContext(patch.object(agent_shared,"use",side_effect=lambda *args,**kw:
                calls.append(args[5]) or dict(state="succeeded",data=dict(body="Actual synthetic result."))))
            options=dict(mail_tools=True,resources=True)
        else:
            options=dict(mail_tools=True)
        def model(route,prompt,**kw):
            body=json.loads(prompt);prompts.append(body)
            if len(prompts)==1:
                if resource:
                    self.assertIn(entry,body["resources"])
                    if initial_private:
                        prior=body["previous_action_text"]
                        self.assertTrue(prior["excerpt"])
                        self.assertIn("WILLOW-7195",prior["text"])
                        self.assertIn(agent_context.HISTORY_HINT,kw["instructions"])
                        self.assertNotIn(initial_private,prompt)
                    call=dict(id="resource",name="use_resource",arguments=dict(choice=entry["key"],
                              purpose="Calibration check",arguments_json="{}"))
                else:
                    call=dict(id="recall",name="local_recall",arguments=dict(query="Juniper warehouse",cursor="",open=[]))
                return agent_models.NativeTurn(private,call),(30,400)
            prior=body["previous_action_text"]
            if size>63000:
                self.assertTrue(prior["excerpt"])
                self.assertIn(" … ",prior["text"])
                self.assertIn(marker,prior["text"])
                self.assertIn(agent_context.HISTORY_HINT,kw["instructions"])
                self.assertNotIn(private,prompt)
                self.assertEqual(prior["source_id"],key)
                self.assertLessEqual(len(prompt.encode()),64000)
            else:
                self.assertEqual(prior["text"],private)
                self.assertEqual(prompt.count(private),1)
            return agent_models.NativeTurn(final),(30,10)
        f.model.side_effect=model
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,**options),"ready")
        cold=Agent(f.agent.path)
        with cold.store() as db:
            row,=db.execute("SELECT request_id,text FROM agent_model_runs WHERE text=?",(private,)).fetchall()
            key="model:"+row["request_id"]
            self.assertEqual(row["text"],private)
            item=agent_recall.exact_record(db,key,cold,current_work=True)
            self.assertEqual(item["source_kind"],"authored_text")
            self.assertTrue(item["text"].endswith(private))
            pin=agent_recall.record_pin(db,key,cold,current_work=True)
            self.assertTrue(pin)
        self.assertEqual(agent_arrival_mail.idle(cold,f.send,**options),"completed")
        self.assertEqual([r["text"] for r in f.delivered],[final])
        self.assertNotIn(private,str(f.requests))
        self.assertEqual(len(set(calls)),int(resource))
        self.assertEqual(len(prompts),2)
        with cold.store() as db:
            row=db.execute("SELECT text FROM agent_model_runs WHERE request_id=?",(key.removeprefix("model:"),)).fetchone()
            self.assertEqual(row["text"],private)
            self.assertEqual(agent_recall.record_pin(db,key,cold,current_work=True),pin)
            item=agent_recall.exact_record(db,key,cold,current_work=True)
            self.assertTrue(item["text"].endswith(private))
            if size>63000:
                # Near-full exact request remains primary. JSON escaping is
                # part of the real serialized packet budget.
                for size_in_packet in (62600,62990):
                    packet=dict(subject="Required question",receipt="")
                    remaining=size_in_packet-len(agent_store.encode(packet).encode())
                    packet["receipt"]='"'*(remaining//2)+"x"*(remaining%2)
                    base=agent_store.encode(packet)
                    self.assertEqual(len(base.encode()),size_in_packet)
                    projected=agent_recall.previous_words(db,cold,key.removeprefix("model:"),packet=packet)
                    self.assertEqual(agent_store.encode(packet),base)
                    self.assertLessEqual(len(agent_store.encode(dict(packet,**projected)).encode()),63000)
                    if size_in_packet==62600:
                        self.assertEqual(projected["previous_action_text"]["source_id"],key)
                        self.assertEqual(projected["previous_action_text"]["text"],"")
                        self.assertTrue(projected["previous_action_text"]["excerpt"])
                    else:
                        self.assertEqual(projected,{})

    def test_signed_local_read_above_outward_limit(self):
        self.check_private(resource=False,size=1300)

    def test_signed_resource_above_outward_limit(self):
        self.check_private(resource=True,size=1300)

    def test_signed_local_read_with_full_private_narration(self):
        self.check_private(resource=False,size=63996)

    def test_signed_resource_with_full_private_narration(self):
        self.check_private(resource=True,size=63996)

    def test_signed_local_read_preserves_whitespace_below_limit(self):
        self.check_private(resource=False,size=100)

    def test_signed_resource_preserves_whitespace_below_limit(self):
        self.check_private(resource=True,size=100)

    def test_long_private_meet_accompaniment_only_delivers_typed_body(self):
        f=self.fixture()
        private="  MULBERRY-1893: "+("Private synthetic note. "*65)+"  "
        public="POPLAR-1683: The release is proceeding."
        f.msg.update(reply_audience=dict(channel="Meet",reference="f"*20))
        f.model.side_effect=None
        f.model.return_value=(agent_models.NativeTurn(private,dict(id="meet",name="reply_meet",
                                arguments={"text":public})),(30,400))
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),"completed")
        self.assertEqual([r["text"] for r in f.delivered],[public])
        self.assertNotIn(private,str(f.requests))
        with f.agent.store() as db:
            row,=db.execute("SELECT request_id,text FROM agent_model_runs WHERE text=?",(private,)).fetchall()
            exact=agent_recall.exact_record(db,"model:"+row["request_id"],f.agent,current_work=True)
            self.assertEqual(exact["source_kind"],"authored_text")
            self.assertTrue(exact["text"].endswith(private))

    def test_oversized_resource_retains_private_text_without_dispatch(self):
        f=self.fixture();f.begin_tool("resources")
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        private="  MULBERRY-1893: "+("Private synthetic note. "*65)+"  "
        f.model.side_effect=None
        f.model.return_value=(agent_models.NativeTurn(private,dict(id="oversized",name="use_resource",
            arguments=dict(choice=entry["key"],purpose="Calibration check",
                           arguments_json=json.dumps({"probe":"x"*23000})))),(30,400))
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use") as use:
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,resources=True),"completed")
            use.assert_not_called()
        self.assertEqual([r["text"] for r in f.delivered],["Request not submitted. Inputs exceeded 22,000 bytes."])
        self.assertNotIn(private,str(f.requests))
        with f.agent.store() as db:
            row,=db.execute("SELECT request_id,text FROM agent_model_runs WHERE text=?",(private,)).fetchall()
            exact=agent_recall.exact_record(db,"model:"+row["request_id"],f.agent,current_work=True)
            self.assertEqual(exact["source_kind"],"authored_text")
            self.assertTrue(exact["text"].endswith(private))

    def check_outward(self, *, size, meet=False, resource=False):
        f=self.fixture()
        options=dict(mail_tools=True)
        if resource:
            f.begin_tool("resources")
            entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
            self.enterContext(patch.object(agent_shared,"menu",return_value=[entry]))
            use=self.enterContext(patch.object(agent_shared,"use"))
            options["resources"]=True
        text=("OAK-71934: Actual outward reply. "*50)[:size]
        if meet:
            f.msg.update(reply_audience=dict(channel="Meet",reference="f"*20))
            turn=agent_models.NativeTurn("Private accompaniment.",dict(id="meet",name="reply_meet",arguments={"text":text}))
        else:
            turn=agent_models.NativeTurn(text)
        f.model.side_effect=None;f.model.return_value=(turn,(30,400))
        state=agent_arrival_mail.idle(f.agent,f.send,**options)
        self.assertEqual(state,"completed" if size==1200 else "failed")
        self.assertEqual([r["text"] for r in f.delivered],[text] if size==1200 else [])
        if resource:
            use.assert_not_called()

    def test_actual_chat_reply_limit_still_enforced(self):
        for size in (1200,1201):
            with self.subTest(size=size):
                self.check_outward(size=size)

    def test_actual_meet_reply_limit_still_enforced(self):
        for size in (1200,1201):
            with self.subTest(size=size):
                self.check_outward(size=size,meet=True)

    def test_actual_resource_lane_reply_limit_still_enforced(self):
        for size in (1200,1201):
            with self.subTest(size=size):
                self.check_outward(size=size,resource=True)


    def app_form(self):
        from studio import agent_app_turn, agent_memory_mail
        f=self.fixture()
        request=f.begin_tool("apps")
        turn_key=request.split(":",1)[1]
        def current(db,destination=None):
            return agent_memory_mail.current(db,request)
        turn=agent_app_turn.Turn(f.agent,f.send,f.msg,dict(route=own.ROUTE,effort="low"),
                                 dict(objective="owner-calibration"),turn_key,current)
        app=dict(id="forge",revision=1,native=False,provider="Lab",name="Builds")
        tool=dict(name="build_status",version="b"*64,approval="a"*64,title="Build status",
                  description="Read build",inputSchema=dict(type="object",properties={"build":{"type":"string"}},
                  required=["build"],additionalProperties=False),protocol={},form_ref="")
        return f,turn_key,turn,app,tool

    def test_signed_app_form_full_private_narration_then_exact_read(self):
        from contextlib import ExitStack
        from studio import agent_app_tools, agent_inference
        f,turn_key,turn,app,tool=self.app_form()
        prose=("ORIOLE-7561: Exact local observation; more synthetic details. "*1200)[:64000]
        f.model.side_effect=None
        f.model.return_value=(agent_models.NativeTurn(prose,dict(id="fixture-app",name="call_app",
            arguments=dict(arguments_json='{"build":"735"}'))),(30,100))
        self.assertEqual(turn._decide("form",lambda:agent_app_tools.form(app,tool))["state"],"ready")
        prior_request="mail-app-form:"+turn_key
        ident="model:"+prior_request
        with f.agent.store() as db:
            plan=agent_inference.receipt(db,f.agent.actor,prior_request)["proposal"]
            self.assertEqual(plan["arguments"],{"build":"735"})
            pin=agent_recall.record_pin(db,ident,f.agent,current_work=True)
            self.assertTrue(pin)
            self.assertTrue(agent_recall.exact_record(db,ident,f.agent,current_work=True)["text"].endswith(prose))
        turn.evidence.append(dict(app=app["id"],revision=app["revision"],
                                  request_id="app-"+agent_store.digest([turn_key,"read"]),approval=tool["approval"]))
        def report(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertIn(f.provider_body,prompt)
            self.assertEqual(packet["previous_action_text"]["source_id"],ident)
            self.assertTrue(packet["previous_action_text"]["excerpt"])
            self.assertIn("ORIOLE-7561",packet["previous_action_text"]["text"])
            self.assertIn(agent_context.HISTORY_HINT,kw["instructions"])
            self.assertNotIn(prose,prompt)
            self.assertLessEqual(len(prompt.encode()),64000)
            return agent_models.NativeTurn("The build check passed."),(30,10)
        f.model.side_effect=report
        with ExitStack() as running:
            reply=turn._decide("read",lambda:turn._read("read",plan,running))
        self.assertEqual(reply["state"],"completed")
        self.assertEqual(len(f.app_calls),1)
        self.assertEqual(f.app_calls[0]["arguments"],{"build":"735"})
        self.assertNotIn(prose,str(f.requests))
        with f.agent.store() as db:
            self.assertEqual(agent_recall.record_pin(db,ident,f.agent,current_work=True),pin)
            self.assertTrue(agent_recall.exact_record(db,ident,f.agent,current_work=True)["text"].endswith(prose))


    def test_actual_app_form_reply_limit_still_enforced(self):
        from studio import agent_app_tools
        for size in (1200,1201):
            with self.subTest(size=size):
                f,_,turn,app,tool=self.app_form()
                outward=("OAK-71934: Actual outward reply. "*50)[:size]
                f.model.side_effect=None
                f.model.return_value=(agent_models.NativeTurn(outward),(30,400))
                reply=turn._decide("form",lambda:agent_app_tools.form(app,tool))
                self.assertEqual(reply["state"],"completed" if size==1200 else "failed")
                if size==1200:
                    self.assertEqual(reply["text"],outward)
                self.assertEqual(f.app_calls,[])
