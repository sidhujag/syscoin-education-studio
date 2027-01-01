"""An explicit local answer resumes the same paid question, not a new goal."""
from tests.provide_fixture import current_question
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_models, agent_recall, agent_memory, agent_store
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture


class IterativeProvided(TestCase):
    def setup(self, *, enabled=None, brief="", steps=4):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        if enabled is not None:
            agent.memory(enabled=enabled)
        with agent.store(write=True) as db:
            agent_inference.grant(db,agent.actor,route=practice.ROUTE,payer="own",calls=20,private=True)
        goal=agent.goal("Check platform",text=brief,loop=dict(route=practice.ROUTE,effort="low",
                         steps=steps,budget_micros=0))
        return agent,goal

    def question(self,agent,goal,question="Which platform?", *, function="request_input"):
        turn=agent_models.NativeTurn("I need more evidence.",dict(id="actual-call",name=function,
            arguments={"question" if function=="request_input" else "reason":question}))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))) as model:
            result=agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],"help")
            self.assertEqual(result["reason"],question)
            model.assert_called_once()
            return result.get("question_id")

    def finish(self,agent,goal,*,state="completed"):
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer","Checked.")) as model:
            result=agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],state,result)
            if state=="completed":
                model.assert_called_once()
                return result,model.call_args.args[1]
            model.assert_not_called()
            return result,None

    def check(self,enabled):
        agent,goal=self.setup(enabled=enabled,brief="Original unmodified evidence.")
        question=self.question(agent,goal)
        cold=Agent(agent.path)
        with cold.store() as db:
            original=tuple(db.execute("SELECT brief,arguments,step FROM goals WHERE id=?",(goal,)).fetchone())
            checkpoint=tuple(db.execute("SELECT * FROM checkpoints WHERE goal=? AND step=0",(goal,)).fetchone())
        cold.provide(goal,"Platform is ALDER-4498.",question_id=question)
        Agent(agent.path).provide(goal,"Platform is ALDER-4498.",question_id=question)
        with self.assertRaises(ValueError):
            cold.provide(goal,"Different evidence",question_id=question)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT brief,arguments,step FROM goals WHERE id=?",(goal,)).fetchone()),original)
            self.assertEqual(tuple(db.execute("SELECT * FROM checkpoints WHERE goal=? AND step=0",(goal,)).fetchone()),checkpoint)
            key,=db.execute("SELECT id FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()
            self.assertEqual(db.execute("SELECT count(*) FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],1)
            record=agent_recall.exact_record(db,key,cold,current_work=True)
            self.assertEqual((record["source_kind"],record["who"],record["origin"],record["goal"]),
                             ("provided_input","operator","external",goal))
        result,prompt=self.finish(cold,goal)
        self.assertEqual(prompt.count("Platform is ALDER-4498."),1)
        record,=[x for x in json.loads(prompt)["observations"] if x["source"]==key]
        self.assertEqual(record["question"],"Which platform?")
        self.assertEqual(record["text"],"Platform is ALDER-4498.")
        self.assertIn(key,result["receipt"]["provided_inputs"])
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0],2)
            self.assertTrue(agent_recall.iteration_receipt(db,goal))
        self.withdraw(cold,key)
        with cold.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,key,cold,current_work=True))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))

    def withdraw(self,agent,key):
        with agent.store(write=True) as db:
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)",
                       ("withdrawal", "memory",key,"digest","workspace",1,"withdrawn","",1))

    def test_disabled(self):
        self.check(False)
    def test_enabled(self):
        self.check(True)
    def test_unset(self):
        self.check(None)

    def test_multiple_questions(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal,"First?")
        agent.provide(goal,"First ALDER", question_id=current_question(agent, goal))
        self.question(agent,goal,"Second?")
        agent.provide(goal,"Second FIR", question_id=current_question(agent, goal))
        _,prompt=self.finish(Agent(agent.path),goal)
        records=[x for x in json.loads(prompt)["observations"] if x.get("source_kind")=="provided_input"]
        self.assertEqual([(r["question"],r["text"]) for r in records],[("First?","First ALDER"),("Second?","Second FIR")])
        self.assertEqual(len({r["source"] for r in records}),2)
        # Even if optional learning was disabled at the time, later recall
        # follows the actual supplied evidence on an intermediate question.
        first=records[0]["source"]
        second_question=f"work:{goal}:1"
        with agent.store() as db:
            self.assertIsNotNone(agent_recall.exact_record(db,second_question,agent,current_work=True))
        agent.memory(enabled=True)
        self.withdraw(agent,first)
        with agent.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,second_question,agent,current_work=True))
            self.assertIsNotNone(agent_recall.exact_record(db,f"work:{goal}:0",agent,current_work=True))
            links=agent_memory.iteration_context(db,goal,3,_receipt_links=True)
            self.assertIn(first,links["local_records"])

    def test_large_prior_answers_reopen_on_this_goal_with_or_without_memory(self):
        for enabled in (False,True):
            with self.subTest(memory=enabled):
                agent,goal=self.setup(enabled=enabled,steps=12)
                first=("A λ row with a quoted \"value\". "*1200)
                latest="C"*33000
                for n,body in enumerate((first,latest)):
                    question=self.question(Agent(agent.path),goal,f"Section {n+1}?")
                    Agent(agent.path).provide(goal,body,question_id=question)
                received=[]
                def respond(route,prompt,**kw):
                    self.assertLessEqual(len(prompt.encode()),64000)
                    self.assertEqual("local_recall" in [f["name"] for f in kw["functions"]],enabled)
                    records=[r for r in json.loads(prompt)["observations"] if r.get("source_kind")=="provided_input"]
                    if not received:
                        self.assertEqual(records[-1]["text"],latest)
                        self.assertTrue(records[0]["excerpt"])
                        received.append("")
                    else:
                        item,current=records
                        self.assertEqual(current["text"],latest)
                        start,end,total=item["range"]
                        self.assertEqual((start,total),(len("".join(received)),len(first)))
                        self.assertEqual(item["text"],first[start:end])
                        received.append(item["text"])
                        if end==total:
                            return agent_models.NativeTurn("Checked."),(30,8)
                    args=dict(choice="reconsider",text=dict(answer=1,offset=len("".join(received))),next="keep")
                    return agent_models.NativeTurn("",dict(id="page",name="work_tool",arguments=args)),(30,8)
                with patch.object(agent_models,"complete",side_effect=respond) as model:
                    for _ in range(10):
                        result=Agent(agent.path).run(goal=goal,steps=1)
                        if result["state"]!="ready":
                            break
                    self.assertEqual(result["state"],"completed",result)
                    self.assertEqual("".join(received),first)
                    self.assertEqual(Agent(agent.path).run(goal=goal),result)
                    self.assertEqual(model.call_count,len(received))
                with agent.store() as db:
                    self.assertEqual(bool(agent_memory.settings(db)),enabled)
                    self.assertTrue(agent_recall.iteration_receipt(db,goal))
                    key,=db.execute("SELECT id FROM memories WHERE provenance=?",(f"goal-input:{goal}:0",)).fetchone()
                    self.assertIn(key,result["receipt"]["provided_inputs"])
                self.withdraw(agent,key)
                with agent.store() as db:
                    self.assertIsNone(agent_recall.iteration_receipt(db,goal))

    def copy_tool(self,agent):
        from tests.test_agent_tools import module
        program=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)")
        made=agent.author(dict(name="copy",purpose="Read supplied text.",source=program,
            contract=dict(input="string",output="string"),tests=[dict(input=x,output=x) for x in ("a","line")]),
            objective="Read supplied text")
        self.assertTrue(made["ok"])

    def test_fresh_result_precedes_repeating_a_large_answer(self):
        from tests.test_agent_iterative import native_reply
        agent,_=self.setup(enabled=False)
        self.copy_tool(agent)
        value='"'*3200
        goal=agent.goal("Check my revision.",args=value,
                        loop=dict(route=practice.ROUTE,effort="low",steps=4,budget_micros=0))
        agent.provide(goal,"n"*58000,question_id=self.question(agent,goal))
        def read(route,prompt,**kw):
            self.assertEqual(json.loads(prompt)["observations"][-1]["text"],"n"*58000)
            key=next(k for k,v in json.loads(prompt)["methods"].items() if v.get("source")=="input")
            return native_reply(key,"Read.")
        with patch.object(agent_models,"complete",side_effect=read):
            self.assertEqual(Agent(agent.path).run(goal=goal,steps=2)["state"],"ready")
        _,prompt=self.finish(Agent(agent.path),goal)
        self.assertEqual(json.loads(prompt)["observations"][-1]["value"],value)
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
            self.assertTrue(agent_recall.iteration_receipt(db,goal))

    def test_recent_results_make_room_for_new_evidence(self):
        from tests.test_agent_iterative import native_reply
        agent,_=self.setup(enabled=True)
        self.copy_tool(agent)
        goal=agent.goal("Review these revisions.",args="w"*3200,
                        loop=dict(route=practice.ROUTE,effort="low",steps=8,budget_micros=0))
        def read(route,prompt,**kw):
            body=json.loads(prompt)
            source="result:1" if body["observations"] else "input"
            return native_reply(next(k for k,v in body["methods"].items() if v.get("source")==source),"Read.")
        with patch.object(agent_models,"complete",side_effect=read):
            self.assertEqual(agent.run(goal=goal,steps=4)["state"],"ready")
        question=self.question(agent,goal)
        agent.provide(goal,"n"*58000,question_id=question)
        _,prompt=self.finish(Agent(agent.path),goal)
        rows=json.loads(prompt)["observations"]
        self.assertEqual([r["source"] for r in rows[:-1]],["result:3"])
        self.assertEqual(rows[-1]["text"],"n"*58000)
        self.assertEqual(json.loads(prompt)["older_observations"],1)
        with agent.store() as db:
            original=agent_recall.exact_record(db,f"work:{goal}:1",agent,current_work=True)
            self.assertIn("w"*3200,original["text"])
            self.assertTrue(agent_recall.iteration_receipt(db,goal))

    def test_selected_page_precedes_repeating_a_large_answer(self):
        agent,goal=self.setup(enabled=True,steps=6)
        for answer in ("old "*8250,"new "*14750):
            question=self.question(Agent(agent.path),goal)
            Agent(agent.path).provide(goal,answer,question_id=question)
        with agent.store() as db:
            key,=db.execute("SELECT id FROM memories WHERE provenance=?",(f"goal-input:{goal}:0",)).fetchone()
        call=agent_models.NativeTurn("",dict(id="read",name="local_recall",arguments=dict(query="",cursor="",open=[key])))
        with patch.object(agent_models,"complete",return_value=(call,(30,8))) as model:
            self.assertEqual(Agent(agent.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertIn("new "*14750,model.call_args.args[1])
        _,prompt=self.finish(Agent(agent.path),goal)
        body=json.loads(prompt)
        page=[r["record"] for r in body.get("your_memory",{}).get("reminders",()) if r.get("source_id")==key]
        page.extend(body.get("local_history",{}).get("items",()))
        self.assertEqual(page[0]["id"],key)
        self.assertTrue(page[0]["text"].startswith("old "*100))
        self.assertTrue(body["local_history"]["cursor"])

    def test_stale_answer_cannot_consume_current_question(self):
        for enabled in (None,False,True):
            with self.subTest(memory=enabled):
                agent,goal=self.setup(enabled=enabled)
                first=self.question(agent,goal,"Which operating system?")
                agent.provide(goal,"Ubuntu 24.04",question_id=first)
                second=self.question(agent,goal,"Which database version?")
                self.assertNotEqual(first,second)
                cold=Agent(agent.path)
                self.assertEqual(current_question(cold,goal),second)
                self.assertEqual(cold.run(goal=goal)["question_id"],second)
                with cold.store() as db:
                    before=tuple(db.execute("SELECT step,state,reason FROM goals WHERE id=?",(goal,)).fetchone())
                    count=db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]
                self.assertEqual(cold.provide(goal,"Ubuntu 24.04",question_id=first),
                                 dict(goal=goal,state="help",question_id=second))
                with self.assertRaises(ValueError):
                    cold.provide(goal,"Wrong old answer",question_id=first)
                with cold.store() as db:
                    self.assertEqual(tuple(db.execute("SELECT step,state,reason FROM goals WHERE id=?",(goal,)).fetchone()),before)
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],count)
                    self.assertEqual(db.execute("SELECT count(*) FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],1)
                cold.provide(goal,"PostgreSQL 19",question_id=second)
                result,prompt=self.finish(cold,goal)
                observations=[r for r in json.loads(prompt)["observations"] if r.get("source_kind")=="provided_input"]
                self.assertEqual([r["text"] for r in observations],["Ubuntu 24.04","PostgreSQL 19"])
                self.assertEqual(cold.provide(goal,"Ubuntu 24.04",question_id=first),dict(goal=goal,state="completed"))

    def test_cli_replays_the_old_named_question_without_consuming_new_one(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from studio.agent import main
        agent,goal=self.setup(enabled=False)
        first=self.question(agent,goal,"Which system?")
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--db",str(agent.path),"provide",goal,"Ubuntu","--question-id",first]),0)
        self.assertEqual(json.loads(output.getvalue()),dict(goal=goal,state="ready"))
        second=self.question(agent,goal,"Which database?")
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--db",str(agent.path),"provide",goal,"Ubuntu","--question-id",first]),1)
        self.assertEqual(json.loads(output.getvalue()),dict(goal=goal,state="help",question_id=second))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--db",str(agent.path),"provide",goal,"PostgreSQL","--question-id",second]),0)
        self.assertEqual(json.loads(output.getvalue()),dict(goal=goal,state="ready"))
        _,prompt=self.finish(agent,goal)
        self.assertEqual([r["text"] for r in json.loads(prompt)["observations"] if r.get("source_kind")=="provided_input"],
                         ["Ubuntu","PostgreSQL"])

    def test_identical_question_and_answer_are_distinct_receipts(self):
        agent,goal=self.setup(enabled=True)
        first=self.question(agent,goal,"Confirm the region?")
        agent.provide(goal,"Quebec",question_id=first)
        second=self.question(agent,goal,"Confirm the region?")
        self.assertNotEqual(first,second)
        cold=Agent(agent.path)
        self.assertEqual(cold.provide(goal,"Quebec",question_id=first)["state"],"help")
        self.assertEqual(current_question(cold,goal),second)
        cold.provide(goal,"Quebec",question_id=second)
        _,prompt=self.finish(cold,goal)
        rows=[r for r in json.loads(prompt)["observations"] if r.get("source_kind")=="provided_input"]
        self.assertEqual([r["text"] for r in rows],["Quebec","Quebec"])
        self.assertEqual(len({r["source"] for r in rows}),2)

    def test_withdrawn_source_cannot_receive_orphan_answer(self):
        for enabled in (None,False,True):
            with self.subTest(memory=enabled):
                agent,goal=self.setup(enabled=enabled)
                first=self.question(agent,goal,"Which region?")
                agent.provide(goal,"Quebec",question_id=first)
                second=self.question(agent,goal,"Which city?")
                cold=Agent(agent.path)
                with cold.store() as db:
                    key,=db.execute("SELECT id FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()
                    before=tuple(db.execute("SELECT step,state,reason FROM goals WHERE id=?",(goal,)).fetchone())
                    calls=db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]
                self.withdraw(cold,key)
                with self.assertRaisesRegex(ValueError,"no longer current"):
                    cold.provide(goal,"Montreal",question_id=second)
                with cold.store() as db:
                    self.assertIsNone(agent_memory.iteration_context(db,goal,2))
                    self.assertIsNone(agent_recall.exact_record(db,f"work:{goal}:1",cold,current_work=True))
                    self.assertEqual(tuple(db.execute("SELECT step,state,reason FROM goals WHERE id=?",(goal,)).fetchone()),before)
                    self.assertEqual(db.execute("SELECT count(*) FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],1)
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],calls)
                    self.assertFalse(agent_recall.page(db,"Montreal",agent=cold)["items"])
                self.finish(cold,goal,state="help")

    def test_all_authorized_questions_with_core_notes(self):
        agent,goal=self.setup(enabled=True,steps=16)
        core=[agent.remember(f"Check platform metadata for variant {n}") for n in range(7)]
        agent.memory(core=core)
        for n in range(15):
            self.question(agent,goal,f"Which platform {n}?")
            agent.provide(goal,f"Platform variant {n} evidence.", question_id=current_question(agent, goal))
        result,prompt=self.finish(agent,goal)
        self.assertEqual(len(result["receipt"]["provided_inputs"]),15)
        self.assertEqual(len([r for r in json.loads(prompt)["observations"]
                              if r.get("source_kind")=="provided_input"]),15)

    def test_stop_is_not_question(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal,"Stopped.",function="stop_goal")
        with self.assertRaises(ValueError):
            agent.provide(goal,"Evidence", question_id=current_question(agent, goal))
        self.finish(agent,goal,state="help")

    def test_ordinary_question_and_stop(self):
        agent,_=self.setup(enabled=False)
        for function in ("request_input","stop_goal"):
            goal=agent.goal("Ordinary platform check")
            arg="question" if function=="request_input" else "reason"
            turn=agent_models.NativeTurn("",dict(id="actual-call",name=function,arguments={arg:"Need platform."}))
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))):
                self.assertEqual(agent.run(goal=goal,route=practice.ROUTE,decide=True)["state"],"help")
            if function=="stop_goal":
                with self.assertRaises(ValueError):
                    agent.provide(goal,"ALDER", question_id=current_question(agent, goal))
            else:
                agent.provide(goal,"ALDER", question_id=current_question(agent, goal))
                with agent.store() as db:
                    self.assertEqual(db.execute("SELECT brief,state FROM goals WHERE id=?",(goal,)).fetchone()[:],("ALDER","ready"))

    def test_ordinary_withdrawn_question_does_not_fall_back(self):
        agent,_=self.setup(enabled=True)
        note=agent.remember("Platform evidence may need a calibrated region.")
        agent.memory(core=[note])
        goal=agent.goal("Platform evidence")
        turn=agent_models.NativeTurn("",dict(id="actual-call",name="request_input",arguments={"question":"Which region?"}))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))):
            result=agent.run(goal=goal,route=practice.ROUTE,decide=True)
        self.assertEqual(result["state"],"help")
        self.assertIn("memory_context",result["receipt"])
        question=result["question_id"]
        self.withdraw(agent,note)
        cold=Agent(agent.path)
        current=next(g for g in cold.inspect()["goals"] if g["id"]==goal)
        self.assertNotIn("question_id",current)
        with self.assertRaises(ValueError):
            cold.provide(goal,"Quebec",question_id=question)
        with self.assertRaises(ValueError):
            cold.provide(goal,"Quebec",question_id=current["request_id"])
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT brief,state,step FROM goals WHERE id=?",(goal,)).fetchone()[:],
                             ("","help",1))

    def test_withdraw_before_continuation(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal)
        agent.provide(goal,"Withdrawn ALDER", question_id=current_question(agent, goal))
        with agent.store() as db:
            key,=db.execute("SELECT id FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()
        self.withdraw(agent,key)
        self.finish(agent,goal,state="held")

    def test_withdrawn_prior_answer_explains_hold_with_memory_off(self):
        agent,goal=self.setup(enabled=False)
        for question,answer in (("Which system?","Ubuntu"),("Which release?","24.04")):
            agent.provide(goal,answer,question_id=self.question(agent,goal,question))
        key,=agent.inspect()["checkpoints"][-1]["receipt"]["provided_inputs"]
        self.withdraw(agent,key)
        result,_=self.finish(Agent(agent.path),goal,state="held")
        self.assertIn("An earlier input to this goal can no longer be verified",result["reason"])
        self.assertEqual(agent.inspect()["goals"][0]["reason"],result["reason"])

    def test_bound(self):
        agent,goal=self.setup(enabled=False,brief="x"*58500)
        self.question(agent,goal)
        agent.provide(goal,"y"*7000, question_id=current_question(agent, goal))
        from tests.test_agent_iterative import native_reply
        with patch.object(agent_models,"complete",return_value=native_reply("reconsider")) as model:
            self.assertEqual(Agent(agent.path).run(goal=goal,steps=1)["state"],"ready")
            body=json.loads(model.call_args.args[1])
            self.assertEqual(body["observations"][-1]["text"],"y"*7000)
            self.assertTrue(body["brief"]["excerpt"])
        _,prompt=self.finish(Agent(agent.path),goal)
        self.assertEqual(json.loads(prompt)["brief"],"x"*58500)
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT text FROM memories WHERE provenance LIKE 'goal-input:%'").fetchone()[0],"y"*7000)
            self.assertEqual(db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()[0],3)

    def test_tool_value_and_brief_return_without_rerunning(self):
        from tests.test_agent_iterative import native_reply
        agent,_=self.setup(enabled=False)
        self.copy_tool(agent)
        value='"'*4000
        brief="b"*58000
        goal=agent.goal("Check the text.",args=value,text=brief,
                        loop=dict(route=practice.ROUTE,effort="low",steps=4,budget_micros=0))
        def read(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertLessEqual(len(prompt.encode()),64000)
            if body["remaining_steps"]==4:
                self.assertEqual(body["brief"],brief)
                return native_reply(next(k for k,v in body["methods"].items() if v["source"]=="input"))
            if body["remaining_steps"]==2:
                self.assertEqual(body["observations"][0]["value"],value)
                self.assertTrue(body["brief"]["excerpt"])
                return native_reply("reconsider",dict(answer="brief",offset=0))
            self.assertEqual(body["brief"],brief)
            return native_reply("answer","Checked.")
        with patch.object(agent_models,"complete",side_effect=read) as model:
            for _ in range(4):
                result=Agent(agent.path).run(goal=goal,steps=1)
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(model.call_count,3)
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
            self.assertTrue(agent_recall.iteration_receipt(db,goal))

    def test_quoted_answer_continues_from_first_visible_range(self):
        from tests.test_agent_iterative import native_reply
        answer=agent_store.encode([dict(station=f"S{i%100:02d}",state="ok") for i in range(1800)])
        self.assertLess(len(answer.encode()),59000)
        self.assertGreater(len(agent_store.encode(answer).encode()),64000)
        for enabled,brief in ((False,False),(True,False),(False,True),(True,True)):
            with self.subTest(memory=enabled,brief=brief):
                agent,goal=self.setup(enabled=enabled,steps=4,brief=answer if brief else "")
                if not brief:
                    agent.provide(goal,answer,question_id=self.question(agent,goal))
                pages=[]
                def read(route,prompt,**kw):
                    self.assertLessEqual(len(prompt.encode()),64000)
                    body=json.loads(prompt)
                    row=body["brief"] if brief else body["observations"][-1]
                    start,end,total=row["range"]
                    self.assertEqual((start,total),(len("".join(pages)),len(answer)))
                    self.assertEqual(row["text"],answer[start:end])
                    pages.append(row["text"])
                    if end==total:
                        return native_reply("answer","Checked.")
                    return native_reply("reconsider",dict(answer="brief" if brief else row["answer"],offset=end))
                with patch.object(agent_models,"complete",side_effect=read) as model:
                    self.assertEqual(Agent(agent.path).run(goal=goal,steps=1)["state"],"ready")
                    result=Agent(agent.path).run(goal=goal)
                    self.assertEqual(result["state"],"completed",result)
                    self.assertEqual("".join(pages),answer)
                    self.assertEqual(Agent(agent.path).run(goal=goal),result)
                    self.assertEqual(model.call_count,len(pages))
                with agent.store() as db:
                    if brief:
                        self.assertEqual(db.execute("SELECT brief FROM goals WHERE id=?",(goal,)).fetchone()[0],answer)
                    else:
                        key,=result["receipt"]["provided_inputs"]
                        self.assertEqual(agent_recall.exact_record(db,key)["text"],answer)
                    self.assertTrue(agent_recall.iteration_receipt(db,goal))

    def test_near_bound_fits_exact_evidence(self):
        agent,goal=self.setup(enabled=True,brief="x"*58500)
        self.question(agent,goal)
        agent.provide(goal,"y"*3000, question_id=current_question(agent, goal))
        _,prompt=self.finish(agent,goal)
        self.assertLessEqual(len(prompt.encode()),64000)
        self.assertEqual([x["text"] for x in json.loads(prompt)["observations"]
                         if x.get("source_kind")=="provided_input"],["y"*3000])

    def test_last_step_does_not_add_allowance(self):
        agent,goal=self.setup(enabled=False,steps=1)
        self.question(agent,goal)
        agent.provide(goal,"Last answer", question_id=current_question(agent, goal))
        result,_=self.finish(agent,goal,state="held")
        self.assertIn("allowance",result["reason"])

    def test_reserved_not_answerable(self):
        agent,goal=self.setup(enabled=False)
        self.question(agent,goal)
        with agent.store(write=True) as db:
            agent_store.reserve_goal(db,goal)
        with self.assertRaises(ValueError):
            agent.provide(goal,"Evidence", question_id=current_question(agent, goal))
