"""Signed reply settlement retains the actual private words, not tool drafts."""
from tests.local_result_fixture import local_status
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

    def app(self, final=FINAL, *, lost=False, no_commit=False, timer=None):
        from studio import agent_app_tools,agent_app_turn
        f=self.fixture()
        if timer is not None:
            f.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0))
        f.begin_tool("apps")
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
        results=[]
        def model(route,prompt,**kw):
            task=json.loads(prompt)
            results.append(local_status(task.get("previous_local_results")))
            if "operation" in task:
                return agent_models.NativeTurn(later,dict(id="call",name="call_app",arguments=dict(arguments_json=json.dumps(dict(probe=INPUT))))),(30,10)
            if "receipt" in task:
                self.assertIn(f.provider_body,prompt)
                self.assertEqual(task["previous_action_text"]["text"],later)
                return agent_models.NativeTurn(final),(30,10)
            choice=dict(id="select",name="select_app_operation",arguments=dict(choice="inspect:1",query=""))
            if timer is not None:
                choice=(choice,dict(id="schedule",name="schedule_reminder",
                    arguments=dict(at=agent_local.now()+60 if timer else 1,reason="Check the build later.")))
            return agent_models.NativeTurn(earlier,choice),(30,10)
        f.model.side_effect=model
        with patch.object(agent_app_turn.Turn,"_find",find),patch.object(agent_app_turn.Turn,"_form",form):
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,apps=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,apps=True),"ready")
            # The final natural answer is committed through the synthetic signed owner outbox.
            cold=Agent(f.agent.path)
            if lost:
                def sender(packet):
                    deliver=wire._verify(packet["public_key"],b"request",packet)["action"]=="deliver"
                    if deliver and no_commit:
                        raise OSError("Lost before external receipt")
                    response=f.send(packet)
                    if deliver:
                        raise OSError("Lost after external commit")
                    return response
                try:
                    agent_arrival_mail.idle(cold,sender,mail_tools=True,apps=True)
                except OSError:
                    pass
            else:
                self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,apps=True),"completed")
        self.assertEqual(len(f.app_calls),1)
        self.assertEqual([r["text"] for r in f.delivered],[] if no_commit else [final])
        self.assertEqual(f.model.call_count,4)
        if timer is not None:
            self.assertEqual(results,[None,dict(schedule_reminder=dict(ok=timer)),None])
        return f,Agent(cold.path),earlier,later

    def test_late_signed_alias_keeps_the_order_of_the_authored_answer(self):
        self.enterContext(patch("time.time",return_value=1800000026))
        final="Iris check complete."
        f,cold,_,_=self.app(final,lost=True,timer=True)
        self.assertIn(final,cold.history("Iris")["personal"]["items"][0]["text"])
        cold.remember("Iris follow-up recorded.")

        def timeline():
            reopened=Agent(cold.path)
            with reopened.store() as db:
                page=agent_recall.page(db,"",limit=15,agent=reopened,current_work=True)
            return [item["text"] for item in page["items"] if "Iris" in item["text"]]

        for stage in ("pending","settled","caught up"):
            if stage=="settled":
                self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,apps=True),"idle")
            if stage=="caught up":
                self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
            note,answer=timeline()
            self.assertIn("Iris follow-up",note,stage)
            self.assertIn(final,answer,stage)

    def test_local_outcome_crosses_skipped_app_pages_once(self):
        from studio import agent_reminders
        for valid in (False,True):
            with self.subTest(valid=valid):
                _,cold,_,_=self.app(timer=valid)
                with cold.store() as db:
                    self.assertEqual(len(agent_reminders.pending(db)),int(valid))

    def test_signed_app_keeps_actual_private_words_not_old_calls_or_final_duplicate(self):
        f,cold,earlier,later=self.app()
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

    def final_alias(self, *, event_first=False, discard_before_ack=False):
        final="CYPRESS-1182: The signed build report was considered."
        f,cold,_,_=self.app(final,lost=True)
        item,=cold.history("CYPRESS-1182")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        key=item["id"]
        with cold.store() as db:
            pin=agent_recall.record_pin(db,key,cold,current_work=True)
        self.assertTrue(pin)
        lesson="Another independent observation derived from the exact app report."
        pages=[]
        def learn(route,prompt,**kw):
            pages.append(prompt)
            if len(pages)==1:
                return agent_models.NativeTurn("",dict(id="recall",name="local_recall",
                    arguments=dict(query="",cursor="",open=[key]))),(30,10)
            self.assertIn(final,prompt)
            fields=dict(topic="Signed build follow-up",insight=lesson,summary="",importance="high",
                        feeling="",performance=None,used=[],replaces=0)
            props=next(t for t in kw["functions"] if t["name"]=="remember_reflection")["parameters"]["properties"]
            return agent_models.NativeTurn("I considered the earlier exact report.",dict(id="reflect",name="remember_reflection",
                      arguments={k:fields[k] for k in props})),(30,10)
        goal=cold.goal("Independent follow-up",text="Examine the earlier record.",loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        with patch.object(agent_models,"complete",side_effect=learn):
            self.assertEqual(cold.run(goal=goal,steps=3)["state"],"completed")
        self.assertIn(lesson,str(cold.reflections("Signed build follow-up")))
        if event_first:
            with cold.store() as db:
                outbox=db.execute("SELECT checksum,reply FROM arrival_outgoing").fetchone()
                self.assertIsNone(outbox["reply"])
            # Actual signed event feed carries the existing exact reply
            # operation digest. No outbox acknowledgement has returned.
            f.rows[-1]["reply_checksum"]=outbox["checksum"]
            self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
            with cold.store() as db:
                self.assertIsNone(db.execute("SELECT reply FROM arrival_outgoing").fetchone()[0])
                self.assertEqual(agent_recall.record_pin(db,key,cold,current_work=True),pin)
                payload,=db.execute("SELECT payload FROM arrival_observations WHERE event=?",(f.rows[-1]["id"],)).fetchone()
            canonical,=cold.history("CYPRESS-1182")["personal"]["items"]
            self.assertEqual(canonical["direction"],"outgoing")
            self.assertNotIn("reply_checksum",json.loads(payload))
            if discard_before_ack:
                cold.consume_observations([canonical["id"]],retain=False)
                with cold.store() as db:
                    self.assertIsNone(agent_recall.record_pin(db,key,cold,current_work=True))
                self.assertNotIn(lesson,str(cold.reflections("Signed build follow-up")))
        calls=f.model.call_count
        self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,apps=True),"idle")
        self.assertEqual(f.model.call_count,calls)
        self.assertEqual(len(f.app_calls),1)
        cold=Agent(cold.path)
        if discard_before_ack:
            self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
            self.assertNotIn(lesson,str(cold.reflections("Signed build follow-up")))
            self.assertNotIn(final,str(cold.history("CYPRESS-1182")))
            with cold.store() as db:
                self.assertIsNone(agent_recall.record_pin(db,key,cold,current_work=True))
            return
        # A lost ACK can settle before the actual event is in the local feed.
        # The own words and source pin are available in either order.
        with cold.store() as db:
            self.assertEqual(agent_recall.record_pin(db,key,cold,current_work=True),pin)
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        self.assertIn(lesson,str(cold.reflections("Signed build follow-up")))
        canonical,=cold.history("CYPRESS-1182")["personal"]["items"]
        self.assertEqual(canonical["direction"],"outgoing")
        with cold.store() as db:
            self.assertEqual(agent_recall.record_pin(db,key,cold,current_work=True),pin)
            self.assertIn(final,agent_recall.exact_record(db,key,cold,current_work=True)["text"])
            row=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(key.removeprefix("model:"),)).fetchone()
            self.assertEqual(row["text"],"")
            self.assertEqual(json.loads(row["proposed"])["own_reply"]["id"],canonical["id"])
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("Independent thought."),(30,10))) as model:
            self.assertEqual(cold.run(goal=cold.goal("Unrelated worksheet",text="Consider previous evidence."),route=ROUTE)["state"],"completed")
        self.assertEqual(model.call_args.args[1].count(final),1)
        cold.consume_observations([canonical["id"]],retain=False)
        with cold.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,key,cold,current_work=True))
        self.assertNotIn(lesson,str(cold.reflections("Signed build follow-up")))
        self.assertNotIn(final,str(cold.history("CYPRESS-1182")))

    def test_final_own_source_pin_survives_signed_alias_and_explicit_discard(self):
        self.final_alias()

    def test_event_first_signed_alias_deduplicates_before_outbox_receipt(self):
        self.final_alias(event_first=True)

    def test_event_first_explicit_discard_retires_derived_lesson_before_ack(self):
        self.final_alias(event_first=True,discard_before_ack=True)

    def test_missing_external_reply_does_not_hide_or_manufacture_actual_own_words(self):
        final="LILAC-75201: A private recorded final response."
        f,cold,_,_=self.app(final,lost=True,no_commit=True)
        item,=cold.history("LILAC-75201")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        self.assertIn(final,item["text"])
        with cold.store() as db:
            row=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(item["id"].removeprefix("model:"),)).fetchone()
            self.assertEqual(row["text"],final)
            proposal=json.loads(row["proposed"])
            self.assertNotIn("id",proposal["own_reply"])
            self.assertNotIn("mail_compacted",proposal)
            self.assertIsNone(db.execute("SELECT reply FROM arrival_outgoing").fetchone()[0])
            objective,=db.execute("SELECT objective FROM agent_model_runs LIMIT 1").fetchone()
            before,=list(agent_outcomes.attempts(db,cold.actor,objective))
            self.assertFalse(before[1].delivered)
        self.assertFalse(f.delivered)
        with TemporaryDirectory() as folder:
            path=Path(folder)/"portable"
            cold.export(path)
            self.assertNotIn(final,path.read_text())
            restored=Agent.restore(Path(folder)/"restored",path)
            with restored.store() as db:
                after,=list(agent_outcomes.attempts(db,restored.actor,objective))
                self.assertFalse(after[1].delivered)
                self.assertEqual(len(after[1].costs),len(before[1].costs))

    def test_actual_resource_natural_answer_alias_uses_the_same_exact_source(self):
        f=self.fixture();f.begin_tool("resources")
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        final="ELM-57690: There is no need to run that operation."
        f.model.side_effect=None;f.model.return_value=(agent_models.NativeTurn(final),(30,10))
        def lost(packet):
            answer=f.send(packet)
            if wire._verify(packet["public_key"],b"request",packet)["action"]=="deliver":
                raise OSError("Lost after actual resource-lane answer")
            return answer
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use") as use:
            try:
                agent_arrival_mail.idle(f.agent,lost,mail_tools=True,resources=True)
            except OSError:
                pass
            use.assert_not_called()
        item,=f.agent.history("ELM-57690")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        with f.agent.store() as db:
            pin=agent_recall.record_pin(db,item["id"],f.agent,current_work=True)
        cold=Agent(f.agent.path)
        self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,resources=True),"idle")
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        self.assertEqual(f.model.call_count,2)
        canonical,=cold.history("ELM-57690")["personal"]["items"]
        self.assertEqual(canonical["direction"],"outgoing")
        with cold.store() as db:
            self.assertEqual(agent_recall.record_pin(db,item["id"],cold,current_work=True),pin)
            row=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(item["id"].removeprefix("model:"),)).fetchone()
            self.assertEqual(row["text"],"")
            self.assertEqual(json.loads(row["proposed"])["own_reply"]["id"],canonical["id"])

    def test_signed_mail_local_read_preserves_actual_words(self):
        f=self.fixture()
        private="MULBERRY-1893: I will check the local record first."
        final="PLUM-6271: The relevant prior source is available."
        prompts=[]
        def model(route,prompt,**kw):
            prompts.append(prompt)
            if len(prompts)==1:
                return agent_models.NativeTurn(private,dict(id="recall",name="local_recall",
                    arguments=dict(query="Juniper warehouse",cursor="",open=[]))),(30,10)
            self.assertEqual(prompt.count(private),1)
            self.assertIn("Juniper warehouse batches",prompt)
            return agent_models.NativeTurn(final),(30,10)
        f.model.side_effect=model
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),"ready")
        cold=Agent(f.agent.path)
        item,=cold.history("MULBERRY-1893")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        key=item["id"]
        with cold.store() as db:
            pin=agent_recall.record_pin(db,key,cold,current_work=True)
        self.assertTrue(pin)
        self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True),"completed")
        self.assertEqual(f.model.call_count,2)
        self.assertEqual([r["text"] for r in f.delivered],[final])
        cold=Agent(cold.path)
        item,=cold.history("MULBERRY-1893")["personal"]["items"]
        self.assertEqual(item["id"],key)
        canonical,=cold.history("PLUM-6271")["personal"]["items"]
        self.assertEqual(canonical["direction"],"outgoing")
        with cold.store() as db:
            self.assertEqual(agent_recall.record_pin(db,key,cold,current_work=True),pin)
            row=db.execute("SELECT text,proposed FROM agent_model_runs WHERE request_id=?",(key.removeprefix("model:"),)).fetchone()
            self.assertEqual(row["text"],private)
            self.assertEqual(set(json.loads(row["proposed"])),{"own_context","mail_compacted"})
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("New thought."),(30,10))) as model:
            self.assertEqual(cold.run(goal=cold.goal("Unrelated new question",text="Consider previous experience."),route=ROUTE)["state"],"completed")
        self.assertEqual([model.call_args.args[1].count(x) for x in (private,final)],[1,1])

    def test_signed_mail_meet_typed_body_is_not_own_private_words(self):
        f=self.fixture()
        private="WILLOW-3421: This private narration must not be forwarded."
        public="POPLAR-1683: The release is proceeding."
        audience=dict(channel="Meet",reference="f"*20)
        f.msg.update(reply_audience=audience)
        f.model.side_effect=None
        f.model.return_value=(agent_models.NativeTurn(private,dict(id="meet",name="reply_meet",
            arguments=dict(text=public))),(30,10))
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),"completed")
        self.assertEqual(f.model.call_count,1)
        self.assertEqual([r["text"] for r in f.delivered],[public])
        sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
        self.assertEqual(sent["delivery"],audience)
        self.assertEqual(sent["body"],public)
        self.assertNotIn(private,str(sent))
        cold=Agent(f.agent.path)
        item,=cold.history("WILLOW-3421")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        canonical,=cold.history("POPLAR-1683")["personal"]["items"]
        self.assertEqual(canonical["direction"],"outgoing")
        self.assertNotEqual(item["id"],canonical["id"])
        with cold.store() as db:
            row,=db.execute("SELECT text,proposed FROM agent_model_runs").fetchall()
            self.assertEqual(row[0],private)
            self.assertEqual(set(json.loads(row[1])),{"own_context","mail_compacted"})


    def test_first_native_resource_listing_words_survive_shared_operation_and_final(self):
        f=self.fixture()
        initial="LARCH-5327: I want to inspect the actual list of resources."
        selected="SPRUCE-1563: I can run the authorized calibration check."
        final="YEW-1427: The check has completed."
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        prompts=[]
        def model(route,prompt,**kw):
            prompts.append(prompt)
            if len(prompts)==1:
                return agent_models.NativeTurn(initial,dict(id="resources",name="list_resources",arguments={})),(30,10)
            if len(prompts)==2:
                self.assertEqual(prompt.count(initial),1)
                return agent_models.NativeTurn(selected,dict(id="resource",name="use_resource",
                    arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
            self.assertEqual(prompt.count(selected),1)
            return agent_models.NativeTurn(final),(30,10)
        f.model.side_effect=model
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",
                  return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,resources=True),"ready")
            cold=Agent(f.agent.path)
            item,=cold.history("LARCH-5327")["personal"]["items"]
            self.assertEqual(item["source_kind"],"authored_text")
            self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,resources=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(cold.path),f.send,mail_tools=True,resources=True),"completed")
            # Reopen the same exact service operation after a cold turn.
            self.assertEqual(len({call.args[5] for call in use.call_args_list}),1)
        cold=Agent(cold.path)
        self.assertEqual(f.model.call_count,3)
        for marker in ("LARCH-5327","SPRUCE-1563"):
            item,=cold.history(marker)["personal"]["items"]
            self.assertEqual(item["source_kind"],"authored_text")
        item,=cold.history("YEW-1427")["personal"]["items"]
        self.assertEqual(item["direction"],"outgoing")
        self.assertEqual([r["text"] for r in f.delivered],[final])

    def forgotten_live_resource(self, *, configured, during):
        if configured:
            f=self.fixture()
            f.agent.memory(enabled=False)
        else:
            # A never-configured worker has no optional reflection store.
            with patch.object(Agent,"memory"):
                f=self.fixture()
        f.hide_anchor=True
        initial="HAZEL-8721: I will inspect the resource offer."
        selected="WILLOW-2943: I can use the current calibration check."
        final="BEECH-6125: The calibration check completed."
        source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        prompts=[]
        def model(route,prompt,**kw):
            prompts.append(prompt)
            if len(prompts)==1:
                return agent_models.NativeTurn(initial,dict(id="resources",name="list_resources",arguments={})),(30,10)
            if len(prompts)==2:
                self.assertEqual(prompt.count(initial),1 if during else 0)
                # The current signed operational question still exists; forgetting
                # a local observation is not a cancellation of that work.
                self.assertIn(f.question,prompt)
                if during:
                    f.agent.consume_observations([source],retain=False)
                return agent_models.NativeTurn(selected,dict(id="resource",name="use_resource",
                    arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
            self.assertNotIn(selected,prompt)
            self.assertNotIn(initial,prompt)
            return agent_models.NativeTurn(final),(30,10)
        f.model.side_effect=model
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",
                  return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
            self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True,resources=True),"ready")
            if not during:
                f.agent.consume_observations([source],retain=False)
            cold=Agent(f.agent.path)
            self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True,resources=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(cold.path),f.send,mail_tools=True,resources=True),"completed")
            self.assertEqual(len({call.args[5] for call in use.call_args_list}),1)
        self.assertEqual(f.model.call_count,3)
        self.assertEqual([r["text"] for r in f.delivered],[final])
        cold=Agent(f.agent.path)
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        for marker in ("HAZEL-8721","WILLOW-2943"):
            self.assertFalse(cold.history(marker)["personal"]["items"])
        with cold.store() as db:
            rows=db.execute("SELECT request_id,text,proposed,state FROM agent_model_runs ORDER BY rowid").fetchall()
            self.assertEqual([r["state"] for r in rows],["completed"]*3)
            for row in rows[:2]:
                proposal=json.loads(row["proposed"])
                self.assertTrue(proposal["own_retired"])
                self.assertEqual(proposal["own_context"]["direct_observations"],{source:True})
                self.assertIsNone(agent_recall.record_pin(db,"model:"+row["request_id"],cold,current_work=True))
            self.assertFalse(attention.open_ids(db,cold,[source]))

    def test_direct_forget_timing(self):
        from studio import agent_resource_turn
        for mode in ("enabled","off","unset"):
            for boundary in ("before1","during1","before2","during2","before3","during3","menu","report"):
                with self.subTest(mode=mode,boundary=boundary):
                    self.direct_forget_timing(mode,boundary)

    def direct_forget_timing(self,mode,boundary):
        from studio import agent_resource_turn
        if mode=="unset":
            with patch.object(Agent,"memory"):
                f=self.fixture()
        else:
            f=self.fixture()
            if mode=="off":
                f.agent.memory(enabled=False)
        f.hide_anchor=True
        source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        first="SPRINGBLOOM-9381: I will inspect the resource offer."
        second="MOONFLOWER-3821: I can use the current calibration check."
        final="SUNBEAM-1021: The calibration completed."
        calls=[]; discarded=[]
        def retire():
            f.agent.consume_observations([source],retain=False)
            discarded.append(True)
        def model(route,prompt,**kw):
            calls.append(prompt)
            if discarded:
                self.assertNotIn(first,prompt)
                self.assertNotIn(second,prompt)
            self.assertIn(f.question,prompt)
            step=len(calls)
            if boundary==f"during{step}":
                retire()
            if step==1:
                return agent_models.NativeTurn(first,dict(id="resources",name="list_resources",arguments={})),(30,10)
            if step==2:
                return agent_models.NativeTurn(second,dict(id="resource",name="use_resource",
                    arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
            return agent_models.NativeTurn(final),(30,10)
        menu_page=agent_shared.menu_page
        def menu(*args,**kw):
            result=menu_page(*args,**kw)
            if boundary=="menu":
                retire()
            return result
        run=agent_resource_turn._run
        def report(*args,**kw):
            if boundary=="report" and isinstance(args[6],agent_resource_turn._Report):
                retire()
            return run(*args,**kw)
        f.model.side_effect=model
        if boundary=="before1":
            agent_messages.catch_up(f.agent,f.send)
            retire()
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"menu_page",side_effect=menu),patch.object(agent_resource_turn,"_run",side_effect=report),patch.object(agent_shared,"use",return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
            for step,want in enumerate(("ready","ready","completed"),1):
                if step>1 and boundary==f"before{step}":
                    retire()
                self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True),want)
            self.assertEqual(len({call.args[5] for call in use.call_args_list}),1)
        self.assertEqual(len(calls),3)
        self.assertEqual([r["text"] for r in f.delivered],[final])
        cold=Agent(f.agent.path)
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        self.assertFalse(cold.history("SPRINGBLOOM-9381")["personal"]["items"])
        self.assertFalse(cold.history("MOONFLOWER-3821")["personal"]["items"])
        with cold.store() as db:
            rows=db.execute("SELECT request_id,state,inputs,outputs,proposed FROM agent_model_runs ORDER BY rowid").fetchall()
            self.assertEqual([(r["state"],r["inputs"],r["outputs"]) for r in rows],[("completed",30,10)]*3)
            for row in rows:
                value=json.loads(row["proposed"])
                self.assertTrue(value["own_retired"])
                self.assertEqual(value["own_context"]["direct_observations"],{source:True})
            self.assertFalse(attention.open_ids(db,cold,[source]))

    def test_same_turn_reflection_discard_is_not_an_operation_revocation(self):
        for discard in ("direct","reflection","independent"):
            with self.subTest(discard=discard):
                f=self.fixture();f.hide_anchor=True
                if discard=="independent":
                    f.question+=" Review Juniper warehouse batches."
                    f.msg["body"]=f.question
                    f.rows[-1]["text"]=f.question
                source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
                independent=attention.qualify("studio_chat",2,f.scope,{})
                entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
                calls=[]
                def model(route,prompt,**kw):
                    calls.append(prompt)
                    if len(calls)==1:
                        fields=dict(topic="Marigold controller calibration",insight="HARVEST-293484: The measurement requires review.",
                                    summary="",importance="high",feeling="",performance=None,replaces=0,used=[])
                        props=next(t["parameters"]["properties"] for t in kw["functions"] if t["name"]=="remember_reflection")
                        if discard=="independent":
                            self.assertIn("Juniper warehouse batches are 17.",prompt)
                        return agent_models.NativeTurn("I'll inspect the resource.",(
                            dict(id="list",name="list_resources",arguments={}),
                            dict(id="reflect",name="remember_reflection",arguments={k:fields[k] for k in props}))),(30,10)
                    if len(calls)==2:
                        self.assertIn("HARVEST-293484",prompt)
                        if discard=="reflection":
                            key=next(r["id"] for r in f.agent.reflections("Marigold") if "HARVEST-293484" in r["insight"])
                            f.agent.forget_reflection(key)
                        else:
                            f.agent.consume_observations([source]+([independent] if discard=="independent" else []),retain=False)
                        return agent_models.NativeTurn("I selected the calibration.",dict(id="resource",name="use_resource",
                            arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
                    return agent_models.NativeTurn("Done."),(30,10)
                f.model.side_effect=model
                with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
                    self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True),"ready")
                    self.assertIn("HARVEST-293484",str(f.agent.reflections("Marigold")))
                    result=agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True)
                    if discard!="direct":
                        self.assertIn(result,("failed","held"))
                        use.assert_not_called()
                        self.assertFalse(f.delivered)
                    else:
                        self.assertEqual(result,"ready")
                        self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True),"completed")
                        self.assertEqual(len({c.args[5] for c in use.call_args_list}),1)
                        self.assertEqual(len(f.delivered),1)
                self.assertFalse(f.agent.reflections("HARVEST-293484"))

    def test_direct_discard_before_post_reprojects_without_second_charge(self):
        for mode in ("enabled","off","unset"):
            with self.subTest(mode=mode):
                if mode=="unset":
                    with patch.object(Agent,"memory"):
                        f=self.fixture()
                else:
                    f=self.fixture()
                    if mode=="off":
                        f.agent.memory(enabled=False)
                f.hide_anchor=True
                entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
                source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
                sent=[]; attempts=[]
                def model(route,prompt,**kw):
                    attempts.append(prompt)
                    if len(attempts)==2:
                        f.agent.consume_observations([source],retain=False)
                    kw["before_post"]()
                    sent.append(prompt)
                    if len(sent)==1:
                        return agent_models.NativeTurn("SEEDLING-19203: Here is the plan.",dict(id="list",name="list_resources",arguments={})),(30,10)
                    if len(sent)==2:
                        return agent_models.NativeTurn("TULIP-28291: I selected the resource.",dict(id="resource",name="use_resource",
                            arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
                    return agent_models.NativeTurn("Done."),(30,10)
                f.model.side_effect=model
                with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
                    for expect in ("ready","ready","completed"):
                        self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True),expect)
                    self.assertEqual(len({c.args[5] for c in use.call_args_list}),1)
                self.assertEqual((len(attempts),len(sent)),(4,3))
                self.assertNotIn("SEEDLING-19203",sent[1])
                self.assertNotIn("TULIP-28291",sent[2])
                self.assertEqual(len(f.delivered),1)
                with f.agent.store() as db:
                    receipts=[tuple(r) for r in db.execute("SELECT state,inputs,outputs,cost,dispatches FROM agent_model_runs ORDER BY rowid")]
                    self.assertEqual(receipts,[("completed",30,10,0,1)]*3)

    def test_recent_excerpt_hint_follows_direct_discard_on_final_report(self):
        self.check_recent_discard((2,25),60)

    def test_only_packed_excerpt_removed_before_dispatch_releases_summary_request(self):
        self.check_recent_discard((*range(2,10),25),15,packed=True)

    def check_recent_discard(self,keep,repeats,*,packed=False):
        from studio import agent_context
        f=self.fixture(); f.hide_anchor=True
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
        long="SEEDLING-19203: The private calibration plan continues. "*repeats
        # Current independent neighbors survive the same late direct discard.
        f.agent.consume_observations([attention.qualify(agent_messages.event_source(row),row["id"],f.scope,row)
                                     for row in f.rows if row["id"] not in keep],retain=False)
        short="TULIP-28291: I selected the resource."
        attempts=[]; sent=[]
        def model(route,prompt,**kw):
            attempts.append((prompt,kw["instructions"]))
            if len(attempts)==3:
                f.agent.consume_observations([source],retain=False)
            kw["before_post"]()
            sent.append(prompt)
            if len(sent)==1:
                return agent_models.NativeTurn(long,dict(id="list",name="list_resources",arguments={})),(30,10)
            if len(sent)==2:
                return agent_models.NativeTurn(short,dict(id="resource",name="use_resource",
                    arguments=dict(choice=entry["key"],purpose="Calibration check",arguments_json="{}"))),(30,10)
            return agent_models.NativeTurn("Done."),(30,10)
        f.model.side_effect=model
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",
                return_value=dict(state="succeeded",data=dict(body=RAW))) as use:
            for expect in ("ready","ready","completed"):
                self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,resources=True),expect)
            self.assertEqual(len({c.args[5] for c in use.call_args_list}),1)
        self.assertEqual((len(attempts),len(sent)),(4,3))
        pre,pre_guide=attempts[2]; post,post_guide=attempts[3]
        prior,=[r for r in json.loads(pre).get("your_memory",{}).get("recent_observations",())
                if "SEEDLING-19203" in r.get("text","")]
        self.assertIs(prior.get("excerpt"),True)
        self.assertEqual(pre_guide.count(agent_context.HISTORY_HINT),1)
        self.assertEqual(post_guide.count(agent_context.HISTORY_HINT),0)
        if packed:
            self.assertEqual(pre_guide.count(agent_context.CONTINUATION),1)
            self.assertNotIn(agent_context.CONTINUATION,post_guide)
            rows=json.loads(pre)["your_memory"]["recent_observations"]
            self.assertEqual(len(rows),len(keep))
            self.assertEqual(json.loads(post)["your_memory"]["recent_observations"],
                             [r for r in rows if r!=prior])
        self.assertNotIn("SEEDLING-19203",post)
        self.assertNotIn("TULIP-28291",post)
        self.assertNotIn(prior["id"],post)
        self.assertIn("Juniper warehouse batches are 17.",post)
        self.assertIn(RAW,post)
        self.assertEqual(len(f.delivered),1)
        with f.agent.store() as db:
            receipts=[tuple(r) for r in db.execute("SELECT state,inputs,outputs,cost,dispatches FROM agent_model_runs ORDER BY rowid")]
            self.assertEqual(receipts,[("completed",30,10,0,1)]*3)

    def test_forgotten_live_input_before_resource_does_not_relearn_or_cancel(self):
        for configured in (False,True):
            with self.subTest(configured=configured):
                self.forgotten_live_resource(configured=configured,during=False)

    def test_forgotten_live_input_during_native_provider_does_not_relearn_or_cancel(self):
        for configured in (False,True):
            with self.subTest(configured=configured):
                self.forgotten_live_resource(configured=configured,during=True)

    def test_forgotten_live_input_does_not_recreate_a_reflection(self):
        f=self.fixture()
        f.hide_anchor=True
        source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
        self.assertEqual(agent_messages.catch_up(f.agent,f.send),"caught_up")
        f.agent.consume_observations([source],retain=False)
        final="POPLAR-7291: I considered the current live question."
        lesson="POPLAR-8934: A lesson from the forgotten source."
        def model(route,prompt,**kw):
            self.assertIn(f.question,prompt)
            props=next(x["parameters"]["properties"] for x in kw["functions"] if x["name"]=="remember_reflection")
            fields=dict(topic="Forgotten live calibration",insight=lesson,summary="",importance="normal",
                        feeling="",performance=None,used=[],replaces=0)
            return agent_models.NativeTurn(final,dict(id="reflect",name="remember_reflection",
                arguments={k:fields[k] for k in props})),(30,10)
        f.model.side_effect=model
        self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),("completed","answered"))
        self.assertEqual([r["text"] for r in f.delivered],[final])
        self.assertEqual(f.model.call_count,1)
        cold=Agent(f.agent.path)
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        self.assertFalse(cold.reflections("POPLAR-8934"))
        with cold.store() as db:
            row,=db.execute("SELECT request_id,proposed,state FROM agent_model_runs").fetchall()
            value=json.loads(row["proposed"])
            self.assertEqual(row["state"],"completed")
            self.assertTrue(value["own_retired"])
            self.assertEqual(value["own_context"]["direct_observations"],{source:True})
            self.assertIsNone(agent_recall.record_pin(db,"model:"+row["request_id"],cold,current_work=True))
            self.assertFalse(attention.open_ids(db,cold,[source]))

    def test_stale_signed_reply_does_not_forget_valid_independent_reflection(self):
        f=self.fixture()
        f.model.side_effect=f.private_answer
        # The signed replay can label the authored reply as depending on a
        # corrected historical source without withdrawing the current direct
        # input or the reflection's original exact source pins.
        def sender(packet):
            result=f.send(packet)
            if wire._verify(packet["public_key"],b"request",packet)["action"]=="deliver":
                payload=wire._verify(f.scope[0],b"reply",result)
                payload["result"]["observation"]["superseded_sources"]=[2]
                f.rows[-1]["superseded_sources"]=[2]
                return wire._signed(f.signer,b"reply",payload)
            return result
        self.assertIn(agent_arrival_mail.idle(f.agent,sender,mail_tools=True),("completed","answered"))
        self.assertEqual(len(f.delivered),1)
        cold=Agent(f.agent.path)
        self.assertEqual(agent_messages.catch_up(cold,sender),"caught_up")
        with cold.store() as db:
            row,=db.execute("SELECT request_id,proposed FROM agent_model_runs").fetchall()
            proposal=json.loads(row["proposed"])
            link=proposal["own_reply"]
            self.assertEqual(agent_mail_archive.reply_words(db,cold,link),
                             (f.delivered[0]["text"],False))
            self.assertIsNone(agent_recall.record_pin(db,"model:"+row["request_id"],cold,current_work=True))
        lesson,=[r for r in cold.reflections("Marigold") if r["insight"]==f.lesson]
        # Explicit local discard of the exact signed alias still retires its
        # existing producing/derived source graph, unlike a stale label.
        cold.consume_observations([link["id"]],retain=False)
        self.assertFalse(any(r["id"]==lesson["id"] for r in cold.reflections("Marigold")))

    def test_equal_words_with_different_signed_reply_identity_stay_distinct(self):
        final="ASH-1018: Independent repeated text."
        f,cold,_,_=self.app(final,lost=True)
        # Another actual signed event with the same actor, parent and prose
        # must not stand in for the pending reply without its exact checksum.
        actual=f.rows[-1]
        f.rows[-1]=dict(actual,reply_checksum="a"*64)
        self.assertEqual(agent_messages.catch_up(cold,f.send),"caught_up")
        items=cold.history("ASH-1018")["personal"]["items"]
        self.assertEqual(len(items),2)
        self.assertCountEqual([item.get("direction") or item.get("source_kind") for item in items],
                              ["outgoing","authored_text"])
        with cold.store() as db:
            outbox=db.execute("SELECT reply,checksum FROM arrival_outgoing").fetchone()
            self.assertIsNone(outbox["reply"])
            own=next(item for item in items if item.get("source_kind")=="authored_text")
            raw,=db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(own["id"].removeprefix("model:"),)).fetchone()
            self.assertNotIn("id",json.loads(raw)["own_reply"])

    def test_actual_status_only_app_reply_keeps_first_own_words_without_scoring_success(self):
        from studio import agent_app_tools,agent_app_turn
        f=self.fixture()
        initial="ACACIA-6327: I will inspect the app before deciding."
        app=dict(id="forge",revision=1,native=False,provider="QA App",name="Forge")
        tool=dict(name="build_status",version="b"*64,approval="a"*64,title="Build status",description="Check a build",
                  inputSchema=dict(type="object",properties=dict(probe=dict(type="string")),required=["probe"],additionalProperties=False))
        selected=dict(action="describe",app=app,tool=tool)
        def find(*args):
            return dict(choices={"inspect:1":dict(title="Build status")},more=False),agent_app_tools.offer("Select the offered read.",{"inspect:1":selected})
        def form(*args):
            return agent_app_tools.form(app,tool)
        def model(route,prompt,**kw):
            if "search_apps" in {x["name"] for x in kw["functions"]}:
                return agent_models.NativeTurn(initial,dict(id="search",name="search_apps",arguments=dict(query=""))),(30,10)
            if "operation" in json.loads(prompt):
                return agent_models.NativeTurn("",dict(id="call",name="call_app",arguments=dict(arguments_json=json.dumps(dict(probe=INPUT))))),(30,10)
            self.assertEqual(prompt.count(initial),1)
            return agent_models.NativeTurn("",dict(id="select",name="select_app_operation",arguments=dict(choice="inspect:1",query=""))),(30,10)
        def failed(packet):
            request=wire._verify(packet["public_key"],b"request",packet)
            response=f.send(packet)
            if request["action"]=="apps" and request["data"]["action"]=="call":
                body=wire._verify(f.scope[0],b"reply",response)
                body["result"]={"item":{"state":"failed"}}
                return wire._signed(f.signer,b"reply",body)
            return response
        f.model.side_effect=model
        with patch.object(agent_app_turn.Turn,"_find",find),patch.object(agent_app_turn.Turn,"_form",form):
            self.assertEqual(agent_arrival_mail.idle(f.agent,failed,mail_tools=True,apps=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),failed,mail_tools=True,apps=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),failed,mail_tools=True,apps=True),"ready")
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),failed,mail_tools=True,apps=True),"completed")
        self.assertEqual(len(f.app_calls),1);self.assertEqual(f.model.call_count,3)
        self.assertEqual([r["text"] for r in f.delivered],[agent_app_turn._OUTCOMES["failed"]])
        cold=Agent(f.agent.path)
        item,=cold.history("ACACIA-6327")["personal"]["items"]
        self.assertEqual(item["source_kind"],"authored_text")
        with cold.store() as db:
            first=db.execute("SELECT objective,text,proposed FROM agent_model_runs ORDER BY rowid LIMIT 1").fetchone()
            self.assertEqual(first["text"],initial)
            self.assertTrue(json.loads(first["proposed"])["status_only"])
            attempt,=list(agent_outcomes.attempts(db,cold.actor,first["objective"]))
            self.assertTrue(attempt[1].delivered)
            self.assertFalse(attempt[1].eligible)
        with TemporaryDirectory() as folder:
            path=Path(folder)/"portable"
            cold.export(path)
            restored=Agent.restore(Path(folder)/"restored",path)
            self.assertNotIn(initial,path.read_text())
            with restored.store() as db:
                attempt,=list(agent_outcomes.attempts(db,restored.actor,first["objective"]))
                self.assertTrue(attempt[1].delivered)
                self.assertFalse(attempt[1].eligible)
