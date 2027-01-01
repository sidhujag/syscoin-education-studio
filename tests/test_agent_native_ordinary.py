"""Ordinary private work uses completed native provider text and actual optional functions."""
from tests.local_result_fixture import local_status
from tests.provide_fixture import current_question
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_models, agent_recall
from studio.agent import Agent
from tests import provider_fixtures as http
from tests.test_agent_authoring import DOUBLE, CASES

ROUTE="llama:local-native"
NATURAL="The literal words 'clarify', 'decline', and '{action: submit}' are not commands."


class Ordinary(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))
        self.path=Path(self.enterContext(TemporaryDirectory()))/"worker"
        self.agent=Agent.create(self.path,"Worker")
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=ROUTE,private=True,calls=20)
        self.client=self.enterContext(patch.object(agent_models,"HTTPConnection")).return_value

    def respond(self,choose):
        def response():
            payload=json.loads(self.client.request.call_args.kwargs["body"])
            self.assertNotIn("response_format",payload)
            self.assertNotIn("Return only one JSON object",str(payload))
            functions={t["function"]["name"]:t["function"]["parameters"] for t in payload.get("tools",[])}
            text,call=choose(payload,functions)
            message=dict(role="assistant",content=text)
            if call:
                calls=call if isinstance(call,list) else [call]
                message["tool_calls"]=[dict(id=f"native-call-{i}",type="function",function=dict(name=name,arguments=json.dumps(args)))
                                       for i,(name,args) in enumerate(calls)]
            return http.reply(dict(model=ROUTE.partition(":")[2],choices=[dict(
                finish_reason="tool_calls" if call else "stop",message=message)],
                usage=dict(prompt_tokens=30,completion_tokens=8)))
        self.client.getresponse.side_effect=response

    def reflection(self,functions,topic,insight):
        values=dict(topic=topic,insight=insight,summary="",importance="normal",feeling="",performance=None,
                    used=[],replaces=0)
        return "remember_reflection",{k:values[k] for k in functions["remember_reflection"]["properties"]}

    def test_direct_private_text_and_optional_reflection_keep_one_native_paid_turn(self):
        self.agent.memory(enabled=True)
        goal=self.agent.goal("Check the calibration",text="The measured calibration is stable.")
        def model(payload,functions):
            self.assertIn("your_memory",str(payload))
            self.assertEqual(set(functions),{"remember_reflection","write_notepad","local_file"})
            return NATURAL,self.reflection(functions,"Calibration","Check measured stability.")
        self.respond(model)
        result=self.agent.run(goal=goal,route=ROUTE)
        self.assertEqual((result["state"],result["text"]),("completed",NATURAL))
        cold=Agent(self.path);self.assertEqual(cold.run(goal=goal),result)
        self.assertIn("Check measured stability.",str(cold.reflections()))
        self.assertEqual(self.client.request.call_count,1)
        with cold.store() as db:
            self.assertTrue(agent_recall.work_pin(db,goal,cold,authored=True))

    def test_native_local_timer_and_reflection_share_actual_private_context(self):
        from studio import agent_local, agent_reminders
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        now=1800000000
        goal=self.agent.goal("Check the Olivine calibration")
        with patch.object(agent_local,"now",return_value=now) as clock:
            def model(payload,functions):
                self.assertIn("schedule_reminder",functions)
                if self.client.request.call_count==1:
                    return "I measured Olivine calibration.",[
                        self.reflection(functions,"Olivine calibration","The original calibration was stable."),
                        ("schedule_reminder",dict(at=now+60,reason="Recheck Olivine calibration"))]
                if self.client.request.call_count==2:
                    packet=json.loads(payload["messages"][-1]["content"])
                    self.assertEqual(local_status(packet["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
                    return "Olivine was stable.",None
                self.assertIn("The original calibration was stable.",str(payload))
                self.assertIn("Recheck Olivine calibration",str(payload))
                return "The later calibration check is complete.",None
            self.respond(model)
            self.assertEqual(self.agent.run(goal=goal)["text"],"Olivine was stable.")
            self.assertEqual(self.client.request.call_count,2)
            with self.agent.store() as db:
                self.assertEqual(len(agent_reminders.pending(db)),1)
            restarted=Agent(self.path)
            self.assertEqual(restarted.run()["state"],"idle")
            clock.return_value=now+60
            self.assertEqual(restarted.run()["text"],"The later calibration check is complete.")
            self.assertEqual(self.client.request.call_count,3)

    def test_direct_reflection_only_does_not_invent_authored_text(self):
        self.agent.memory(enabled=True)
        goal=self.agent.goal("Check the notebook",text="Review the observed facts.")
        self.respond(lambda payload,functions:("",self.reflection(functions,"Inspection","Keep the original observed facts.")))
        result=self.agent.run(goal=goal,route=ROUTE)
        self.assertEqual((result["state"],result["text"]),("completed",""))
        cold=Agent(self.path);self.assertIn("Keep the original observed facts.",str(cold.reflections()))
        with cold.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,goal,cold,authored=True))
        self.assertEqual(self.client.request.call_count,1)

    def test_blank_reflection_is_not_completed_work_for_any_ordinary_driver(self):
        self.agent.memory(enabled=True)
        for driver in ("direct", "choice", "iterative"):
            with self.subTest(driver=driver):
                options = dict(loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0)) if driver=="iterative" else {}
                goal=self.agent.goal("Measure a result "+driver,text="Review the observed facts.",**options)
                run = dict(decide=True,route=ROUTE) if driver=="choice" else {} if driver=="iterative" else dict(route=ROUTE)
                self.respond(lambda payload,functions:("  ",self.reflection(functions,"Invalid reflection"," ")))
                before=self.client.request.call_count
                result=self.agent.run(goal=goal,**run)
                self.assertEqual(result["state"],"failed",result)
                self.assertEqual(self.client.request.call_count,before+1)
                self.assertNotIn("Invalid reflection",str(self.agent.reflections()))
                cold=Agent(self.path)
                self.assertEqual(cold.run(goal=goal,**run)["state"],"failed")
                self.assertEqual(self.client.request.call_count,before+1)
                with cold.store() as db:
                    self.assertEqual(tuple(db.execute("SELECT state,result FROM goals WHERE id=?",(goal,)).fetchone()),("failed",""))
                    runs=list(db.execute("""SELECT r.state,r.inputs,r.outputs FROM agent_model_runs r
                        JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,)))
                    self.assertEqual([tuple(r) for r in runs],[("failed",30,8)])

    def test_only_a_preference_is_not_completed_work_even_after_restart(self):
        for choice in ("bm25:passages/medium","llama:unoffered/low"):
            for body in ("","  "):
                with self.subTest(choice=choice,body=body):
                    goal=self.agent.goal("Measure a result "+choice+repr(body),text="Review evidence.")
                    self.respond(lambda payload,functions:(body,("prefer_next_model",dict(route_effort=choice))))
                    before=self.client.request.call_count
                    result=self.agent.run(goal=goal,route=ROUTE,decide=True)
                    self.assertEqual(result["state"],"failed",result)
                    cold=Agent(self.path)
                    self.assertEqual(cold.run(goal=goal,route=ROUTE,decide=True)["state"],"failed")
                    self.assertEqual(self.client.request.call_count,before+1)
                    with cold.store() as db:
                        self.assertEqual(tuple(db.execute("SELECT state,result FROM goals WHERE id=?",(goal,)).fetchone()),("failed",""))
                        self.assertEqual([tuple(r) for r in db.execute("""SELECT r.state,r.inputs,r.outputs FROM agent_model_runs r
                            JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,))],[("failed",30,8)])

    def test_native_local_effect_never_retains_raw_or_escaped_configured_key(self):
        import os
        from studio import agent_local,agent_reminders,cloud_usage
        key='fictional-provider"key\\value'
        route="openai:test-chat"
        now=1800000000
        self.agent.memory(enabled=True)
        with patch.dict(os.environ,TEST_PERSONAL_MODEL=key),patch.object(agent_local,"now",return_value=now):
            with self.agent.store(write=True) as db:
                ai.grant(db,self.agent.actor,route=route,private=True,calls=20,input_rate=1000,
                    output_rate=2000,budget_micros=100000,key_env="TEST_PERSONAL_MODEL")
            self.agent.continuation(dict(route=route,effort="low",steps=3,budget_micros=100000))
            for form in (key,json.dumps(key)[1:-1]):
                with self.subTest(form=form):
                    goal=self.agent.goal("Review the calibration")
                    def provider(*args,**kw):
                        kw["before_post"]()
                        self.assertIn("schedule_reminder",{t["name"] for t in kw["functions"]})
                        packet=json.loads(args[1])
                        if "previous_local_results" in packet:
                            self.assertNotIn("fictional-provider",str(packet))
                            self.assertEqual(local_status(packet["previous_local_results"]),dict(schedule_reminder=dict(ok=False)))
                            return agent_models.NativeTurn("No reminder set."),cloud_usage.Usage((30,8),{},cost_micros=17)
                        return agent_models.NativeTurn("",dict(id="local-guard",name="schedule_reminder",
                            arguments=dict(at=now+60,reason="Remember "+form))),cloud_usage.Usage((30,8),{},cost_micros=17)
                    with patch.object(agent_models,"complete",side_effect=provider) as sent:
                        result=self.agent.run(goal=goal)
                        self.assertEqual((result["state"],result["text"]),("completed","No reminder set."))
                        self.assertEqual(sent.call_count,2)
                    with self.agent.store() as db:
                        self.assertEqual(agent_reminders.pending(db),[])
                        self.assertNotIn("fictional-provider",str([tuple(r) for r in db.execute("SELECT proposed,text FROM agent_model_runs")]))
            self.assertEqual(self.agent.history("fictional-provider")["personal"]["items"],[])

    def test_empty_paid_reflection_keeps_exact_charge_but_not_work_success(self):
        import os
        from studio import cloud_usage
        route="openai:test-chat"
        self.agent.memory(enabled=True)
        with patch.dict(os.environ,TEST_PERSONAL_MODEL="synthetic-operator-secret"):
            with self.agent.store(write=True) as db:
                ai.grant(db,self.agent.actor,route=route,private=True,calls=20,
                         input_rate=1000,output_rate=2000,budget_micros=100000,key_env="TEST_PERSONAL_MODEL")
            goal=self.agent.goal("Measure a paid result",text="Review the observed facts.")
            def provider(*args,**kw):
                kw["before_post"]()
                functions={t["name"]:t["parameters"] for t in kw["functions"]}
                name,arguments=self.reflection(functions,"Invalid paid reflection","")
                return agent_models.NativeTurn("",dict(id="paid-call-1",name=name,arguments=arguments)),cloud_usage.Usage((30,8),{},cost_micros=17)
            with patch.object(agent_models,"complete",side_effect=provider) as sent:
                result=self.agent.run(goal=goal,route=route,decide=True)
                self.assertEqual(result["state"],"failed",result)
                cold=Agent(self.path)
                self.assertEqual(cold.run(goal=goal,route=route,decide=True)["state"],"failed")
                sent.assert_called_once()
                with cold.store() as db:
                    row=db.execute("""SELECT r.state,r.cost,r.inputs,r.outputs,r.dispatches FROM agent_model_runs r
                        JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,)).fetchall()
                    self.assertEqual([tuple(r) for r in row],[("failed",17,30,8,1)])
                    self.assertEqual(tuple(db.execute("SELECT state,result FROM goals WHERE id=?",(goal,)).fetchone()),("failed",""))
                self.assertNotIn("Invalid paid reflection",str(cold.reflections()))
                self.assertEqual(cold.retry(goal)["state"],"ready")
                def recovered(*args,**kw):
                    kw["before_post"]()
                    return agent_models.NativeTurn("The measured answer is seven."),cloud_usage.Usage((31,9),{},cost_micros=19)
                sent.side_effect=recovered
                finished=cold.run(goal=goal,route=route,decide=True)
                self.assertEqual((finished["state"],finished["text"]),("completed","The measured answer is seven."))
                self.assertEqual(sent.call_count,2)
                self.assertEqual(Agent(self.path).run(goal=goal),finished)
                self.assertEqual(sent.call_count,2)
                with cold.store() as db:
                    rows=db.execute("""SELECT r.state,r.cost,r.inputs,r.outputs,r.dispatches FROM agent_model_runs r
                        JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=? ORDER BY r.rowid""",(goal,)).fetchall()
                    self.assertEqual([tuple(r) for r in rows],[("failed",17,30,8,1),("completed",19,31,9,1)])

    def test_source_revision_after_provider_settlement_cannot_complete_empty_work(self):
        self.agent.memory(enabled=True)
        goal=self.agent.goal("Review the original observation.",text="Observed facts.",
                            loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        self.respond(lambda payload,functions:("",self.reflection(functions,"Old source","Retain original evidence.")))
        original=ai.infer
        settled=[]
        def change_after_receipt(*args,**kw):
            receipt=original(*args,**kw)
            if not settled:
                self.assertEqual(receipt["state"],"completed")
                settled.append(receipt)
                # A real local source/permission revision, after the paid
                # response but before its work checkpoint commits.
                self.agent.memory(profile="Use the corrected source profile.")
            return receipt
        with patch.object(ai,"infer",side_effect=change_after_receipt):
            result=self.agent.run(goal=goal)
            self.assertIn(result["state"],("held","help"))
            cold=Agent(self.path)
            self.assertIn(cold.run(goal=goal)["state"],("held","help"))
        self.assertEqual(self.client.request.call_count,1)
        self.assertNotIn("Retain original evidence.",str(cold.reflections()))
        with cold.store() as db:
            self.assertEqual([tuple(r) for r in db.execute("""SELECT r.state,r.inputs,r.outputs FROM agent_model_runs r
                JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,))],[("completed",30,8)])
            row=db.execute("SELECT state,result FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertNotEqual(row["state"],"completed")
            self.assertEqual(row["result"],"")

    def test_actual_reflection_alone_completes_choice_and_iteration(self):
        self.agent.memory(enabled=True)
        for driver in ("choice","iterative"):
            with self.subTest(driver=driver):
                marker="Observed useful fact "+driver
                options=dict(loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0)) if driver=="iterative" else {}
                goal=self.agent.goal("Review evidence "+driver,text="Observed facts.",**options)
                run=dict(decide=True,route=ROUTE) if driver=="choice" else {}
                self.respond(lambda payload,functions:("",self.reflection(functions,"Evidence",marker)))
                before=self.client.request.call_count
                result=self.agent.run(goal=goal,**run)
                self.assertEqual((result["state"],result["text"]),("completed",""),result)
                cold=Agent(self.path)
                self.assertIn(marker,str(cold.reflections()))
                self.assertEqual(cold.run(goal=goal,**run),result)
                self.assertEqual(self.client.request.call_count,before+1)

    def test_decide_natural_response_is_not_an_action_and_actual_help_is_explicit(self):
        goal=self.agent.goal("Check the initial evidence",text="One fact.")
        self.respond(lambda payload,functions:(NATURAL,None))
        result=self.agent.run(goal=goal,route=ROUTE,decide=True)
        self.assertEqual((result["state"],result["text"]),("completed",NATURAL))
        self.assertEqual(self.client.request.call_count,1)
        help_goal=self.agent.goal("Check missing fact")
        def helper(payload,functions):
            self.assertIn("request_input",functions)
            return "",("request_input",dict(question="What was measured?"))
        self.respond(helper)
        result=self.agent.run(goal=help_goal,route=ROUTE,decide=True)
        self.assertEqual((result["state"],result["text"]),("help","What was measured?"))
        self.agent.provide(help_goal,"Measured seven.", question_id=current_question(self.agent, help_goal))
        self.respond(lambda payload,functions:("Seven.",None))
        self.assertEqual(self.agent.run(goal=help_goal,route=ROUTE)["text"],"Seven.")
        self.assertEqual(self.client.request.call_count,3)

    def test_profile_revision_after_payment_cannot_publish_text_or_start_a_tool(self):
        tool=self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                                    source=DOUBLE,tests=CASES),objective="Double the value")
        self.assertTrue(tool["ok"])
        for use_tool in (False,True):
            with self.subTest(tool=use_tool):
                marker="Old preference JASPER-7209."
                self.agent.memory(enabled=True,profile=marker,core=[])
                goal=self.agent.goal("Review the supplied value.",args=4,
                                     loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
                def answer(payload,functions):
                    self.assertIn(marker,str(payload))
                    if not use_tool:
                        return marker,None
                    packet=json.loads(payload["messages"][-1]["content"])
                    choice=next(k for k,v in packet["methods"].items() if v["name"]=="double")
                    return marker,("work_tool",dict(choice=choice,text="",next="keep"))
                self.respond(answer)
                original=ai.infer
                def after_payment(*args,**kw):
                    receipt=original(*args,**kw)
                    self.assertEqual(receipt["state"],"completed")
                    Agent(self.path).memory(enabled=not use_tool,profile="Use the revised profile.")
                    return receipt
                with patch.object(ai,"infer",side_effect=after_payment):
                    self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"held")
                cold=Agent(self.path)
                self.assertEqual(cold.run(goal=goal)["state"],"held")
                with cold.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0],0)
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)
                    self.assertEqual([tuple(r) for r in db.execute("""SELECT r.state,r.inputs,r.outputs FROM agent_model_runs r
                        JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,))],[("completed",30,8)])
                self.assertEqual(self.client.request.call_count,1)
                self.client.request.reset_mock()

    def test_nonassigned_iteration_native_actual_tool_then_natural_answer(self):
        tool=self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                            source=DOUBLE,tests=CASES),objective="Double the value")
        self.assertTrue(tool["ok"])
        goal=self.agent.goal("Double the supplied digit.",args=4,
                             loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        states=[]
        def response(payload,functions):
            packet=json.loads(payload["messages"][-1]["content"])
            states.append(packet["observations"])
            if len(states)==1:
                choice=next(k for k,v in packet["methods"].items() if v["name"]=="double")
                return "My intermediate evidence is LARCH-4831.",("work_tool",dict(choice=choice,text="",next="keep"))
            self.assertEqual(sum(r.get("text")=="My intermediate evidence is LARCH-4831." for r in packet["observations"]),1)
            self.assertTrue(any(r.get("value")==8 for r in packet["observations"]))
            return "Eight.",None
        self.respond(response)
        result=self.agent.run(goal=goal,steps=3)
        self.assertEqual((result["state"],result.get("text")),("completed","Eight."),result)
        self.assertEqual(self.client.request.call_count,2)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_private_native_history_function_opens_own_note_with_existing_allowance(self):
        self.agent.memory(enabled=True)
        self.agent.remember("Climatology archive marker VIOLET-6240.")
        goal=self.agent.goal("Investigate the previous archive note",loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        seen=[]
        def response(payload,functions):
            packet=json.loads(payload["messages"][-1]["content"]);seen.append(packet)
            if len(seen)==1:
                self.assertIn("local_recall",functions)
                return "",("local_recall",dict(query="VIOLET-6240",cursor="",open=[]))
            self.assertIn("VIOLET-6240",str(packet))
            return "The prior archive marker is recovered.",None
        self.respond(response)
        result=self.agent.run(goal=goal,steps=3)
        self.assertEqual((result["state"],result.get("text")),("completed","The prior archive marker is recovered."),result)
        self.assertEqual(self.client.request.call_count,2)

    def test_explicit_native_preference_does_not_change_valid_text_or_widen_authority(self):
        self.agent.prefer("local:extractive",effort="high")
        for route_effort in ("bm25:passages/medium","llama:unoffered/low"):
            goal=self.agent.goal("Native preference "+route_effort,text="A measured fact.")
            def respond(payload,functions):
                self.assertIn("prefer_next_model",functions)
                return NATURAL,("prefer_next_model",dict(route_effort=route_effort))
            self.respond(respond)
            result=self.agent.run(goal=goal,route=ROUTE,decide=True)
            self.assertEqual((result["state"],result["text"]),("completed",NATURAL))
            if route_effort.startswith("llama"):
                self.assertTrue(result["preference_held"])
                self.assertNotIn("next",result)
            else:
                self.assertEqual(result["next"],dict(route="bm25:passages",effort="medium"))
        self.assertEqual(self.client.request.call_count,2)

    def test_future_model_preference_cannot_finish_a_private_note_turn(self):
        self.agent.memory(enabled=True)
        for choice in ("bm25:passages/medium","llama:unoffered/low"):
            for accepted in (True,False):
                with self.subTest(choice=choice,accepted=accepted):
                    goal=self.agent.goal("Record the observation "+choice+str(accepted),text="Review evidence.")
                    def respond(payload,functions):
                        return "I saved the note.",[
                            ("write_notepad",dict(text="Calibration complete." if accepted else 29)),
                            ("prefer_next_model",dict(route_effort=choice))]
                    self.respond(respond)
                    before=self.client.request.call_count
                    for actor in (self.agent,Agent(self.path)):
                        result=actor.run(goal=goal,route=ROUTE,decide=True)
                        self.assertEqual(result["state"],"failed",result)
                        self.assertFalse(result.get("text"))
                        self.assertEqual(local_status(result["local_results"]),dict(write_notepad=dict(ok=accepted)))
                    self.assertEqual(self.client.request.call_count,before+1)

    def test_explicit_intermediate_reflection_is_own_memory_before_work_finishes(self):
        self.agent.memory(enabled=True)
        tool=self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                            source=DOUBLE,tests=CASES),objective="Double the value")
        self.assertTrue(tool["ok"])
        goal=self.agent.goal("Double the supplied digit and keep the observation.",args=4,
                            loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        marker="Keep the calibration marker ALDER-9134."
        def first(payload,functions):
            packet=json.loads(payload["messages"][-1]["content"])
            choice=next(k for k,v in packet["methods"].items() if v["name"]=="double")
            return "",[("work_tool",dict(choice=choice,text="",next="keep")),
                       self.reflection(functions,"Calibration",marker)]
        self.respond(first)
        self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        cold=Agent(self.path)
        self.assertIn(marker,str(cold.reflections("Calibration")))
        self.assertEqual(self.client.request.call_count,1)
        with cold.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,goal,cold,authored=True))
            self.assertIsNone(agent_recall.exact_record(db,f"work:{goal}:0",cold))
        self.assertEqual(cold.run(goal=goal,steps=1)["state"],"ready")
        def finish(payload,functions):
            packet=json.loads(payload["messages"][-1]["content"])
            self.assertTrue(any(r.get("value")==8 for r in packet["observations"]))
            self.assertEqual(str(packet).count(marker),1)
            return "The result is eight.",None
        self.respond(finish)
        self.assertEqual(cold.run(goal=goal)["text"],"The result is eight.")
        self.assertEqual(self.client.request.call_count,2)
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
