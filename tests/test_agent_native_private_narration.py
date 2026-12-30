"""Actual native narration is private; outward reply limits apply only to delivery."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail, agent_models, agent_recall, agent_shared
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
        core=(marker+"Current synthetic measurement is available. "*40)[:size]
        private="  "+core+"  "
        final="PLUM-6271: The actual check is complete."
        calls=[]
        prompts=[]
        if resource:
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
                    call=dict(id="resource",name="use_resource",arguments=dict(choice=entry["key"],
                              purpose="Calibration check",arguments_json="{}"))
                else:
                    call=dict(id="recall",name="local_recall",arguments=dict(query="Juniper warehouse",cursor="",open=[]))
                return agent_models.NativeTurn(private,call),(30,400)
            self.assertEqual(body["previous_action_text"]["text"],private)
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

    def test_signed_local_read_above_outward_limit(self):
        self.check_private(resource=False,size=1300)

    def test_signed_resource_above_outward_limit(self):
        self.check_private(resource=True,size=1300)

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
