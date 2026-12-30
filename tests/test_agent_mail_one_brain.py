"""Actor-local email deliberation uses the same private mind, never automatic sharing."""
from secrets import token_bytes
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields,actual_functions
import json

from studio import agent_cloud,agent_inference,agent_local,agent_models
from studio import agent_mailbox as local,agent_observation_turn as attention,client_agentmail as mail
from studio.agent import Agent
from tests.agent_fixture import operator_directory

NOW=1800000000
KEY="am_us_scoped_test_fixture_123456"
INBOX="worker@agentmail.to"
KEY_ID="key-1"
CONTACT="maintainer@example.org"
PURPOSE="Respond to approved build correspondence"
ROUTE="llama:private-mail-context"
PROFILE="Privately check the independent evidence."
PRIOR="The Juniper example requires Cedar review."
BODY="Which Juniper example applies here?"
REPLY="Please use the published Juniper example."
LEARNED="Check the current correspondence independently."


def lesson(topic,insight):
    return dict(topic=topic,insight=insight,summary="",importance="normal",
                feeling="",used=[])


class MailOneBrain(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_local,"now",return_value=NOW))
        self.root=operator_directory(self)
        fleet=agent_cloud.Fleet(self.root,token_bytes(32))
        self.agent=Agent.create(fleet.slot("actor"),"Reader")
        self.agent.memory(enabled=True,profile=PROFILE)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=10,payer="own")
        self.agent.prefer(ROUTE)
        goal=self.agent.goal("Juniper sample review",loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        response=dict(action="answer",text="Reviewed.",next="keep",reflection=lesson("Juniper sample",PRIOR))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(json.dumps(response),(40,12))) as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            model.assert_called_once()
        self.prior,=self.agent.reflections()
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=NOW,
            labels=["received"],to=[INBOX],subject="Juniper example",text=BODY,
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.sent=[]
        self.enterContext(patch.object(mail,"_request",side_effect=self.provider))
        local.configure(self.agent,"mail",inbox=INBOX,key_id=KEY_ID,address=INBOX,value=KEY,
            purpose=PURPOSE,recipients=[],daily=1,confirmed=True,included=True,history_reviewed=True,reply_inbound=True)
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")

    def provider(self,host,key,path,*,params=None,body=None,before_send=None,before_read=None):
        self.assertEqual((host,key),(mail.HOST,KEY))
        if before_read:before_read()
        if path=="/v0/auth/me":
            return dict(scope_type="inbox",scope_id=INBOX,inbox_id=INBOX,api_key_id=KEY_ID,
                        permissions=[*local._BASE,"message_send"])
        if path.endswith("/messages"):return dict(messages=[self.native])
        if path.endswith("/messages/native"):return self.native
        if path.endswith("/send") or path.endswith("/reply"):
            before_send();self.sent.append(body)
            return dict(message_id="sent-1",thread_id="thread-1",inbox_id=INBOX)
        return dict(inbox_id=INBOX,email=INBOX,status="active")

    def consider(self,reply=False):
        def choose(route,prompt,**kw):
            self.assertEqual(route,ROUTE)
            data=json.loads(prompt)
            item,=data["local_observations"]
            self.assertEqual(item["text"],BODY)
            self.assertTrue(item["reply_allowed"])
            self.assertNotIn(CONTACT,prompt)
            self.assertIn(PROFILE,data["your_memory"]["profile"])
            card,=[c for c in data["your_memory"]["reminders"] if c.get("thought")==PRIOR]
            self.assertEqual((card["source_kind"],card["origin"],card["who"]),("reflection","internal","self"))
            self.assertIn("remember_reflection",actual_functions(kw))
            self.assertIn("external audience",next(t["description"] for t in kw["functions"] if t["name"]=="reply_email"))
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],
                mail_reply=dict(id=item["id"],text=REPLY) if reply else dict(id="",text=""),
                reflection=lesson("Juniper correspondence",LEARNED))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(self.agent.run()["state"],"completed")
            model.assert_called_once()
        self.assertFalse(self.sent)
        self.assertEqual(self.agent.observations()["pending"],0)
        self.assertEqual({r["insight"] for r in self.agent.reflections()},{PRIOR,LEARNED})
        with self.agent.store() as db:
            self.assertNotIn(REPLY,str([tuple(r) for r in db.execute("SELECT text,proposed FROM agent_model_runs")]))
            self.assertNotIn(PRIOR,str([tuple(r) for r in db.execute("SELECT text,proposed FROM agent_model_runs")]))
            self.assertNotIn(BODY,str([tuple(r) for r in db.execute("SELECT text,proposed FROM agent_model_runs")]))
            row=db.execute("SELECT body,state FROM personal_mail_replies").fetchone()
            self.assertEqual(tuple(row) if row else None,(REPLY,"ready") if reply else None)
        archive=self.root/"portable.json"
        self.agent.export(archive)
        contents=archive.read_text()
        for secret in (REPLY,PRIOR,BODY,PROFILE,LEARNED,CONTACT,KEY):
            self.assertNotIn(secret,contents)

    def test_retain_without_reply_keeps_private_cognition_and_no_send(self):
        self.consider()
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertFalse(self.sent)

    def test_explicit_reply_uses_only_deliberately_chosen_body(self):
        self.consider(reply=True)
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        record,=self.sent
        self.assertEqual((record["to"],record["text"]),([CONTACT],REPLY))
        for secret in (PRIOR,BODY,PROFILE,LEARNED,KEY):
            self.assertNotIn(secret,json.dumps(record))
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT body,state FROM personal_mail_replies").fetchone()),(None,"accepted"))
