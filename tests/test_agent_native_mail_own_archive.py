"""Signed reply settlement retains the actual private words, not tool drafts."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import (agent_arrival as wire, agent_arrival_mail, agent_inference as ai,
                    agent_local, agent_mail_archive, agent_memory, agent_messages,
                    agent_models, agent_observation_turn as attention, agent_outcomes,
                    agent_recall, agent_shared)
from studio.agent import Agent
from tests import test_agent_owner_unified as own
ROUTE=own.ROUTE


PRIVATE="MAPLE-71293: I will check the independent calibration."
FINAL="ORCHID-87312: The check completed."
RAW="Original private synthetic service body 735."
INPUT="Synthetic operation-only value ROWAN-73682."


class OwnArchive(TestCase):
    def fixture(self):
        f=own.OwnerUnified();f.setUp();self.addCleanup(f.doCleanups)
        return f

    def resource(self, *, lost=False, retire=False, same=False):
        f=self.fixture()
        initial=f.begin_tool("resources")
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        final=PRIVATE if same else FINAL
        calls=[];stages=[];seen=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt);seen.append(body)
            if "resources" in body:
                return agent_models.NativeTurn(PRIVATE,dict(id="resource",name="use_resource",
                       arguments=dict(choice=entry["key"],purpose="Calibration check",
                                      arguments_json=json.dumps(dict(probe=INPUT))))),(30,10)
            self.assertIn("receipt",body)
            stages.append(body["previous_action_text"])
            self.assertEqual(stages[-1]["text"],PRIVATE)
            self.assertEqual(prompt.count(PRIVATE),1)
            return agent_models.NativeTurn(final),(30,10)
        def use(*args,**kw):
            calls.append(args[5]);return dict(state="succeeded",data=dict(body=RAW))
        f.model.side_effect=model
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",side_effect=use):
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,resources=True),"ready")
            cold=Agent(f.agent.path)
            first,=cold.history("MAPLE-71293")["personal"]["items"]
            self.assertEqual(first["source_kind"],"authored_text")
            self.assertIn(PRIVATE,first["text"])
            request=first["id"].removeprefix("model:")
            with cold.store() as db:
                before=db.execute("SELECT text,proposed,objective FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()
                original=json.loads(before["proposed"])
                objective=before["objective"]
                pin=agent_recall.record_pin(db,first["id"],cold,current_work=True)
                attempts=list(agent_outcomes.attempts(db,cold.actor,objective))
                self.assertEqual(len(attempts),1)
                self.assertFalse(attempts[0][1].delivered)
            self.assertTrue(pin)
            def sender(packet):
                reply=f.send(packet)
                if wire._verify(packet["public_key"],b"request",packet)["action"]=="deliver":
                    raise OSError("Lost exact signed final receipt after commit")
                return reply
            if lost:
                try:
                    agent_arrival_mail.idle(cold,sender,mail_tools=True,resources=True)
                except OSError:
                    pass
                self.assertEqual(len(f.delivered),1)
                self.assertIn(PRIVATE,str(cold.history("MAPLE-71293")))
                if retire:
                    source=attention.qualify("studio_chat",25,f.scope,f.rows[-2])
                    cold.consume_observations([source],retain=False)
                    self.assertNotIn(PRIVATE,str(cold.history("MAPLE-71293")))
                cold=Agent(cold.path)
                before_calls=len(calls); before_models=f.model.call_count
                agent_arrival_mail.idle(cold,f.send,mail_tools=True,resources=True)
                self.assertEqual((len(calls),f.model.call_count),(before_calls,before_models))
                self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
            else:
                self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,resources=True),"completed")
            self.assertEqual(len(set(calls)),1)
            self.assertEqual(len(f.delivered),1)
        self.assertEqual(len(seen),2)
        self.assertEqual(f.delivered[0]["text"],final)
        with cold.store(write=True) as db:
            row=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()
            value=json.loads(row["proposed"])
            self.assertEqual(row["text"],PRIVATE)
            self.assertEqual(value["own_context"],original["own_context"])
            self.assertEqual(value["operation"],calls[0])
            self.assertIs(value["mail_compacted"],True)
            self.assertEqual(set(value),{"operation","own_context","mail_compacted"}|({"own_retired"} if retire else set()))
            self.assertEqual(bool(value.get("own_retired")),retire)
            self.assertNotIn(INPUT,row["proposed"])
            self.assertNotIn(RAW,db.serialize().decode("utf-8",errors="ignore"))
            attempts=list(agent_outcomes.attempts(db,cold.actor,objective))
            self.assertEqual(len(attempts),1)
            self.assertTrue(attempts[0][1].delivered)
            self.assertEqual(len(attempts[0][1].costs),3)
            self.assertEqual(agent_recall.record_pin(db,first["id"],cold,current_work=True),None if retire else pin)
            # Repeating archive settlement cannot reconstruct or change the operation.
            recorded=db.execute("SELECT reference,event,reply,source,checksum FROM arrival_outgoing").fetchone()
            self.assertTrue(agent_mail_archive.compact(db,*recorded))
            self.assertEqual(tuple(db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),tuple(row))
            exported=ai.export_state(db,cold.actor)
            portable,=[r for r in exported["agent_model_runs"] if r["request_id"]==request]
            self.assertEqual((portable["text"],json.loads(portable["proposed"])),("",{"operation":calls[0]}))
            agent_memory.compact(db,agent_local.now()+30*agent_memory.DAY)
            self.assertEqual(agent_recall.record_pin(db,first["id"],cold,current_work=True),None if retire else pin)
        cold=Agent(cold.path)
        with TemporaryDirectory() as folder:
            archive=Path(folder)/"portable"
            cold.export(archive)
            image=archive.read_text()
            self.assertNotIn(PRIVATE,image);self.assertNotIn(INPUT,image);self.assertNotIn(RAW,image)
            restored=Agent.restore(Path(folder)/"restored",archive)
            with restored.store() as db:
                record=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()
                self.assertEqual((record["text"],json.loads(record["proposed"])),("",{"operation":calls[0]}))
        items=cold.history("MAPLE-71293")["personal"]["items"]
        private_items=[r for r in items if r.get("source_kind")=="authored_text"]
        self.assertEqual(len(private_items),0 if retire else 1)
        final_items=[r for r in cold.history("MAPLE-71293" if same else "ORCHID-87312")["personal"]["items"]
                     if r.get("direction")=="outgoing"]
        self.assertEqual(len(final_items),1)
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("Independent thought."),(30,10))) as model:
            result=cold.run(goal=cold.goal("Unrelated worksheet",text="Consider prior experience."),route=ROUTE)
        self.assertEqual(result["state"],"completed")
        body=model.call_args.args[1]
        self.assertEqual(body.count(PRIVATE),0 if retire else 2 if same else 1)
        if not same:
            self.assertEqual(body.count(final),1)
        self.assertNotIn(INPUT,body);self.assertNotIn(RAW,body)
        return cold,first,pin

    def test_signed_resource_private_words_survive_compaction_and_later_source_discard(self):
        cold,first,pin=self.resource()
        with cold.store() as db:
            source=next(item["id"] for item in attention.iter_observations(db,cold,["studio_chat"])
                        if item["source_id"]==25)
        cold.consume_observations([source],retain=False)
        with cold.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,first["id"],cold,current_work=True))
        self.assertNotIn(PRIVATE,str(cold.history("MAPLE-71293")))

    def test_lost_signed_ack_retains_words_without_new_inference_or_resource(self):
        self.resource(lost=True)

    def test_lost_signed_ack_after_source_discard_keeps_operation_but_not_recall(self):
        self.resource(lost=True,retire=True)

    def test_identical_private_words_and_later_outward_words_are_distinct_records(self):
        self.resource(same=True)

    def test_signed_app_keeps_actual_private_words_not_old_calls_or_final_duplicate(self):
        from studio import agent_app_tools,agent_app_turn
        f=self.fixture();f.begin_tool("apps")
        app=dict(id="forge",revision=1,native=False,provider="QA App",name="Forge")
        tool=dict(name="build_status",version="b"*64,approval="a"*64,title="Build status",description="Check a build",
                  inputSchema=dict(type="object",properties=dict(probe=dict(type="string")),required=["probe"],additionalProperties=False))
        selected=dict(action="describe",app=app,tool=tool)
        earlier="ALDER-87331: Inspect the exact app offer."
        later="BIRCH-67321: Query that authorized build status."
        def find(*args):
            return dict(choices={"inspect:1":dict(title="Build status")},more=False),agent_app_tools.offer("Select the offered read.",{"inspect:1":selected})
        def form(*args):
            return agent_app_tools.form(app,tool)
        def model(route,prompt,**kw):
            task=json.loads(prompt)
            if "operation" in task:
                return agent_models.NativeTurn(later,dict(id="call",name="call_app",arguments=dict(arguments_json=json.dumps(dict(probe=INPUT))))),(30,10)
            if "receipt" in task:
                self.assertIn(f.provider_body,prompt)
                self.assertEqual(task["previous_action_text"]["text"],later)
                return agent_models.NativeTurn(FINAL),(30,10)
            return agent_models.NativeTurn(earlier,dict(id="select",name="select_app_operation",arguments=dict(choice="inspect:1",query=""))),(30,10)
        f.model.side_effect=model
        with patch.object(agent_app_turn.Turn,"_find",find),patch.object(agent_app_turn.Turn,"_form",form):
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,apps=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,apps=True),"ready")
            # The final natural answer is committed through the synthetic signed owner outbox.
            cold=Agent(f.agent.path)
            self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,apps=True),"completed")
        self.assertEqual(len(f.app_calls),1)
        self.assertEqual([r["text"] for r in f.delivered],[FINAL])
        self.assertEqual(f.model.call_count,4)
        cold=Agent(cold.path)
        identities={}
        for marker,words in (("ALDER-87331",earlier),("BIRCH-67321",later)):
            item,=cold.history(marker)["personal"]["items"]
            self.assertEqual(item["source_kind"],"authored_text")
            self.assertIn(words,item["text"])
            identities[words]=item["id"]
        item,=cold.history("ORCHID-87312")["personal"]["items"]
        self.assertEqual(item["direction"],"outgoing")
        with cold.store() as db:
            rows=db.execute("SELECT text,proposed,objective FROM agent_model_runs ORDER BY rowid").fetchall()
            self.assertEqual([r["text"] for r in rows],["",earlier,later,""])
            for row in rows[1:3]:
                proposal=json.loads(row["proposed"])
                self.assertEqual(set(proposal),{"own_context","mail_compacted"})
                self.assertTrue(proposal["mail_compacted"])
            self.assertNotIn(INPUT,db.serialize().decode("utf-8",errors="ignore"))
            self.assertNotIn(f.provider_body,db.serialize().decode("utf-8",errors="ignore"))
            attempts=list(agent_outcomes.attempts(db,cold.actor,rows[0]["objective"]))
            self.assertEqual(len(attempts),1)
            self.assertTrue(attempts[0][1].delivered)
            self.assertEqual(len(attempts[0][1].costs),4)
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("Independent thought."),(30,10))) as model:
            self.assertEqual(cold.run(goal=cold.goal("Another unrelated question",text="Consider previous evidence."),route=ROUTE)["state"],"completed")
        prompt=model.call_args.args[1]
        self.assertEqual([prompt.count(x) for x in (later,FINAL)],[1,1])
        self.assertLessEqual(prompt.count(earlier),1)
        self.assertNotIn(INPUT,prompt);self.assertNotIn(f.provider_body,prompt)
        # Older entries can fall outside the bounded automatic page. A real
        # local recall can still reopen their original source at any time.
        goal=cold.goal("Earlier private app work",text="Recover the earlier observation if useful.",
                       loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        pages=[]
        def reopen(route,prompt,**kw):
            pages.append(prompt)
            if len(pages)==1:
                self.assertIn("local_recall",{t["name"] for t in kw["functions"]})
                return agent_models.NativeTurn("",dict(id="recall",name="local_recall",
                    arguments=dict(query="",cursor="",open=[identities[earlier]]))),(30,10)
            self.assertEqual(prompt.count(earlier),1)
            return agent_models.NativeTurn("Recovered the earlier private observation."),(30,10)
        with patch.object(agent_models,"complete",side_effect=reopen) as model:
            self.assertEqual(cold.run(goal=goal,steps=3)["state"],"completed")
            self.assertEqual(model.call_count,2)
