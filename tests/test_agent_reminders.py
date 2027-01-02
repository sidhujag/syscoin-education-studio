"""Local timer intents share the ordinary private goal and native receipt."""
from tests.local_result_fixture import local_status
import json
from unittest import TestCase
from unittest.mock import Mock,patch

from studio import agent_local, agent_models, agent_reminders
from studio.agent import Agent
from tests import test_agent_iterative as fixture

A = fixture.A


class BuiltInWork(TestCase):
    def test_continuation_does_not_offer_native_actions_to_extractive_work(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_inference

        with TemporaryDirectory() as folder:
            path=Path(folder)/"worker"
            worker=Agent.create(path,"Reader")
            with worker.store(write=True) as db:
                agent_inference.grant(db,worker.actor,route=A,payer="own",calls=8,private=True)
            worker.continuation(dict(route=A,effort="low",steps=4,budget_micros=0))
            question="Which trail is open?"
            answer="The cedar trail is open."
            for preference,local_only,expected in ((A,True,"local:extractive"),
                    ("bm25:passages",False,"bm25:passages"),("local:extractive",False,"local:extractive")):
                with self.subTest(preference=preference):
                    worker.prefer(preference)
                    goal=worker.goal(question,text=answer,local_only=local_only)
                    with patch.object(agent_models,"complete",wraps=agent_models.complete) as run:
                        result=Agent(path).run(goal=goal)
                    self.assertEqual(run.call_count,1)
                    self.assertEqual(run.call_args.args[0],expected)
                    self.assertFalse(run.call_args.kwargs.get("functions"))
                    self.assertEqual((result["state"],result["text"]),("completed",answer))
            with worker.store() as db:
                self.assertFalse(agent_reminders.pending(db))


class Reminders(TestCase):
    setUp = fixture.Loops.setUp
    grant = fixture.Loops.grant
    response = fixture.Loops.response

    def approve(self):
        self.a.continuation(dict(route=A, effort="low", steps=4, budget_micros=0))

    def pending(self):
        with self.a.store() as db:
            return agent_reminders.pending(db)

    @staticmethod
    def call(at,reason="Revisit the pending question"):
        return dict(id="timer",name="schedule_reminder",arguments=dict(at=at,reason=reason))

    def local_then_answer(self,call,answer):
        self.provider.side_effect=[(agent_models.NativeTurn("Checking.",call),(30,8)),self.response("answer",answer)]

    def test_parallel_reminders_keep_individual_results_through_lost_checkpoint_and_wake(self):
        from studio import agent_inference, agent_iterative
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        clock=self.enterContext(patch.object(agent_local,"now",return_value=now))
        elapsed=self.enterContext(patch.object(agent_inference,"time",Mock(wraps=agent_inference.time)))
        elapsed.monotonic_ns.return_value=0
        goal=self.a.goal("Plan the two follow-up checks")
        args=[dict(reason="Rejected text"),dict(at=now+10,reason="First check"),
              dict(at=now,reason="Already due"),dict(at=now+60,reason="Next check"),{}]
        statuses=[False,True,False,True,False]
        expected=dict(schedule_reminder=dict(ok=False,results=statuses))
        def ask(route,prompt,**kw):
            elapsed.monotonic_ns.return_value=11_000_000_000
            calls=[dict(type="function_call",call_id=f"clock-{i}",name="schedule_reminder",arguments=json.dumps(value))
                   for i,value in enumerate(args)]
            return agent_models._openai_native(calls,kw["functions"]),(30,8)
        self.provider.side_effect=ask
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                self.a.run(goal=goal,steps=1)
        cold=Agent(self.path)
        first,later=self.pending()
        self.assertEqual([first["at"],later["at"]],[now+10,now+60])
        request=agent_local.decision_key(cold.identity,goal,0)
        with cold.store() as db:
            self.assertEqual(local_status(agent_inference.receipt(db,cold.actor,request)["local_results"]),expected)
            self.assertNotIn("Rejected text",db.execute("SELECT proposed FROM agent_model_runs").fetchone()[0])
        effects={r["id"]:r for r in cold.history("schedule_reminder")["personal"]["items"]}
        rows=[effects[f"effect:{request}:{i}"] for i in range(len(args))]
        self.assertEqual([r["ok"] for r in rows],statuses)
        self.assertIn(first["id"],rows[1]["text"])
        self.assertIn(later["id"],rows[3]["text"])
        clock.return_value=now+11
        self.provider.side_effect=None
        self.provider.return_value=self.response("answer","Checked.")
        self.assertEqual(cold.run(goal=goal)["state"],"completed")
        self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),expected)
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"completed")
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(Agent(self.path).run()["goal"],first["id"])
        self.assertEqual(self.pending(),[later])
        clock.return_value=now+60
        self.assertEqual(Agent(self.path).run()["goal"],later["id"])
        self.assertEqual(Agent(self.path).run()["state"],"idle")
        self.assertEqual(self.provider.call_count,4)

    def test_parallel_cancellation_keeps_exact_ids_and_unrelated_work(self):
        self.approve()
        now=1800000000
        self.enterContext(patch.object(agent_local,"now",return_value=now))
        with self.a.store(write=True) as db:
            gen,_=agent_reminders.approval(db,self.a.actor)
            a,b,c=[agent_reminders.schedule(db,self.a.actor,gen,str(i),dict(at=now+100+i,reason="Check"),now=now)
                   for i in range(3)]
        goal=self.a.goal("Cancel two pending checks")
        calls=[dict(id=f"cancel-{i}",name="cancel_reminder",arguments=dict(id=target))
               for i,target in enumerate((b,goal,b,a))]
        self.provider.side_effect=[(agent_models.NativeTurn("",tuple(calls)),(30,8)),self.response("answer","Done.")]
        result=self.a.run(goal=goal)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),
                         dict(cancel_reminder=dict(ok=False,results=[True,False,False,True])))
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual([r["id"] for r in self.pending()],[c])
        self.assertEqual(self.provider.call_count,2)

    def test_parallel_calls_still_require_distinct_ids_and_offered_independent_actions(self):
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        with self.a.store() as db:
            from studio import agent_notepad
            tools=agent_reminders.contract(db,self.a.actor,now)+agent_notepad.contract(db,self.a.actor)
        first=self.call(now+5)
        note=dict(id="note",name="write_notepad",arguments=dict(text="Draft"))
        cancel=dict(id="cancel",name="cancel_reminder",arguments=dict(id="missing"))
        for calls in ((first,self.call(now+10)),(note,dict(note,id="again")),(first,cancel)):
            with self.subTest(calls=calls),self.assertRaises(ValueError):
                agent_models.native_turn("",calls,tools)
        bad=[dict(first,id=str(index),arguments={}) for index in range(2)]
        turn=agent_models.native_turn("",bad,tools)
        self.assertIsNone(turn.call)
        self.assertEqual(agent_models.native_turn("",turn.call,tools,rejected=turn.rejected),turn)
        self.assertEqual(len(turn.rejected),2)

    def test_interleaved_timer_positions_survive_staged_edit_and_cold_replay(self):
        from studio import agent_inference, agent_iterative, agent_notepad, agent_recall
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        self.enterContext(patch.object(agent_local,"now",return_value=now))
        with self.a.store(write=True) as db:
            gen,_=agent_reminders.approval(db,self.a.actor)
            first,last=[agent_reminders.schedule(db,self.a.actor,gen,str(i),dict(at=now+100+i,reason="Old"),now=now)
                        for i in range(2)]
        goal=self.a.goal("Review a mixed batch")
        request=agent_local.decision_key(self.a.identity,goal,0)
        schedule,cancel=agent_reminders.FUNCTIONS
        valid=dict(at=now+60,reason="Check release")
        events=[(schedule,valid,True),(cancel,dict(id=first),True),(schedule,{},False),
                (cancel,dict(id=first),False),(schedule,dict(valid,at=now),False),(cancel,{},False),
                (schedule,valid,True),(cancel,dict(id=last),True),(schedule,dict(valid,at=now+90),True),
                (cancel,dict(id=goal),False),(schedule,dict(valid,at=now+120),True)]
        calls=[dict(id=f"timer-{i}",name=name,arguments=args) for i,(name,args,_) in enumerate(events)]
        calls.insert(1,dict(id="note",name=agent_notepad.NAME,arguments=dict(text="First draft")))
        def ask(route,prompt,**kw):
            return agent_models.native_turn("",calls,kw["functions"]),(30,8)
        self.provider.side_effect=ask
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                self.a.run(goal=goal,steps=1)
        def snapshot():
            cold=Agent(self.path)
            with cold.store() as db:
                record=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0])
                attempts=record["own_requests"]
                positions=[r["position"] for r in attempts]
                self.assertEqual(positions,sorted(set(positions)))
                applied={r["key"]:r for r in record["own_effects"]}
                for r in attempts:
                    if r["key"] in applied:
                        self.assertEqual(applied[r["key"]]["position"],r["position"])
                expected=[(name,ok) for name,_,ok in events]
                if "own_pending_effect" not in record:
                    expected.append((agent_notepad.NAME,False))
                rows=agent_recall.recent_work(db,cold,authored=True,limit=20)
                self.assertEqual([(r["tool"],r["ok"]) for r,_ in rows if r.get("tool")],expected[::-1])
                ids=[f"effect:{request}:{i}" for i in reversed(range(len(expected)))]
                self.assertEqual([r["id"] for r,_ in rows if r.get("tool")],ids)
            paged=[]
            cursor=""
            while True:
                page=cold.history(limit=2,cursor=cursor)["personal"]
                paged.extend(r["id"] for r in page["items"] if r.get("tool"))
                cursor=page.get("cursor")
                if not cursor:
                    break
            self.assertEqual(paged,ids)
            return attempts
        before=snapshot()
        self.assertEqual(len(self.pending()),4)
        with self.a.store(write=True) as db:
            agent_notepad.write(db,self.a.actor,dict(text="Intervening correction"),now=now)
        cold=Agent(self.path)
        self.assertEqual(cold.run(goal=goal,steps=1)["state"],"ready")
        self.provider.assert_called_once()
        after=snapshot()
        self.assertEqual(before[:-1],after[:-1])
        self.assertGreater(after[-1]["position"],before[-1]["position"])
        self.provider.side_effect=None
        self.provider.return_value=self.response("answer","Reviewed.")
        result=cold.run(goal=goal)
        self.assertEqual(result["state"],"completed")
        flags=local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"])
        self.assertEqual(flags[agent_notepad.NAME],dict(ok=False))
        for name in (schedule,cancel):
            self.assertEqual(flags[name],dict(ok=False,results=[ok for tool,_,ok in events if tool==name]))
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(snapshot(),after)
        self.assertEqual(len(self.pending()),4)

    def test_independent_timer_and_actual_work_continue_then_wake_after_restart(self):
        self.approve()
        now=1800000000
        first=self.a.goal("Finish this unrelated computation")
        due=now+60
        with patch.object(agent_local,"now",return_value=now) as clock:
            def model(route,prompt,**kw):
                body=json.loads(prompt)
                functions={f["name"] for f in kw["functions"]}
                if self.provider.call_count==1:
                    self.assertIn("schedule_reminder",functions)
                    actual=dict(id="work",name="work_tool",arguments=dict(choice="reconsider",text="Try a second view.",next="keep"))
                    return agent_models.NativeTurn("I'll finish this first.",(actual,self.call(due))), (30,8)
                if self.provider.call_count==2:
                    self.assertEqual(body["previous_decision"]["note"],"Try a second view.")
                    return self.response("answer","The answer is 2.")
                self.assertIn("Revisit the pending question",prompt)
                return self.response("answer","I revisited the question.")
            self.provider.side_effect=model
            self.assertEqual(self.a.run()["state"],"completed")
            self.assertEqual(self.provider.call_count,2)
            reminder,=self.pending()
            self.assertEqual(reminder["at"],due)
            self.assertNotEqual(first,reminder["id"])
            restarted=Agent(self.path)
            self.assertEqual(restarted.run()["state"],"idle")
            self.assertEqual(restarted.run(goal=reminder["id"])["retry_at"],due)
            self.assertEqual(self.provider.call_count,2)
            clock.return_value=due
            self.assertEqual(restarted.run()["text"],"I revisited the question.")
            self.assertEqual(restarted.run()["state"],"idle")
            self.assertEqual(self.provider.call_count,3)
            self.assertFalse(self.pending())

    def test_due_work_alternates_with_earlier_goals_across_restarts(self):
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            plans=[self.a.goal("Plan the next check") for _ in range(3)]
            tasks=[self.a.goal(f"Review {i}") for i in range(3)]
            # Deliberately schedule out of order, including an exact tie.
            for i,offset in enumerate((50,20,20)):
                self.local_then_answer(self.call(now+offset,f"Check {i}"),"Scheduled.")
                self.assertEqual(self.a.run()["goal"],plans[i])
            timers=self.pending()
            self.assertEqual([r["reason"] for r in timers],["Check 1","Check 2","Check 0"])
            self.provider.side_effect=None
            self.provider.return_value=self.response("answer","Finished.")
            clock.return_value=now+50
            for timer,task in zip(timers,tasks):
                for goal in (timer["id"],task):
                    result=Agent(self.path).run(decide=goal==task)
                    self.assertEqual((result["goal"],result["state"]),(goal,"completed"))
                    if goal==timer["id"]:
                        self.assertIn(timer["reason"],self.provider.call_args.args[1])
            self.assertEqual(self.provider.call_count,12)
            self.assertEqual(Agent(self.path).run()["state"],"idle")

    def test_newer_retry_deadline_cannot_starve_an_already_due_goal(self):
        self.grant(fixture.B,calls=1)
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            self.a.goal("Plan tomorrow")
            older=self.a.goal("Narrow allowance",loop=dict(route=fixture.B,effort="low",steps=2,budget_micros=0))
            self.local_then_answer(self.call(now+60),"Scheduled.")
            self.assertEqual(self.a.run()["state"],"completed")
            timer,=self.pending()
            first=self.a.run()
            self.assertEqual((first["goal"],first["retry_at"]),(older,now+86400))
            # A separate task used the shared payer before the next automatic
            # poll. The older route still lacks capacity, the timer has room.
            self.provider.side_effect=None
            self.provider.return_value=self.response("answer","Reviewed.")
            clock.return_value=now+86400
            named=self.a.goal("Independent named work")
            self.assertEqual(self.a.run(goal=named)["state"],"completed")
            self.assertEqual(Agent(self.path).run()["goal"],timer["id"])
            retried=self.a.run()
            self.assertEqual((retried["goal"],retried["retry_at"]),(older,now+172800))
            self.assertEqual(self.provider.call_count,4)

    def test_timer_does_not_supply_unrelated_result_and_invalid_timer_requires_a_final_answer(self):
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now):
            self.a.goal("Need a real answer")
            self.provider.return_value=agent_models.NativeTurn("",self.call(now+60)),(30,8)
            self.assertEqual(self.a.run(steps=1)["state"],"ready")
            self.assertEqual(len(self.pending()),1)
            for at in (now,now-1):
                goal=self.a.goal("Another real answer")
                self.local_then_answer(self.call(at),"Actual text.")
                self.assertEqual(self.a.run(goal=goal)["text"],"Actual text.")
                self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),
                                 dict(schedule_reminder=dict(ok=False)))
                self.assertEqual(len(self.pending()),1)

    def test_valid_timer_due_during_its_own_inference_keeps_original_deadline(self):
        from types import SimpleNamespace
        from studio import agent_inference
        self.approve()
        now=1800000000
        due=now+10
        ticks=[0]
        fake_time=SimpleNamespace(monotonic_ns=lambda:ticks[0],time=lambda:now+ticks[0]/1e9)
        with patch.object(agent_local,"now",return_value=now) as clock, patch.object(agent_inference,"time",fake_time):
            first=self.a.goal("Check in ten seconds")
            def delayed(route,prompt,**kw):
                if "previous_local_results" in json.loads(prompt):
                    self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
                    return self.response("answer","Scheduled.")
                offered=next(f for f in kw["functions"] if f["name"]=="schedule_reminder")
                self.assertIn(f"offer {now}",offered["description"])
                ticks[0]=11_000_000_000
                return agent_models.NativeTurn("Scheduling.",self.call(due,"Check the later evidence")),(30,8)
            self.provider.side_effect=delayed
            result=self.a.run(goal=first)
            self.assertEqual((result["state"],result["text"]),("completed","Scheduled."))
            self.assertEqual(len(self.pending()),1,"A valid timer became due while its own inference was running")
            pending,=self.pending()
            self.assertEqual(pending["at"],due)
            self.assertEqual(pending["reason"],"Check the later evidence")
            self.assertNotEqual(pending["id"],first)
            effects=[r for r in self.a.history("schedule_reminder")["personal"]["items"] if r.get("tool")=="schedule_reminder"]
            self.assertEqual(len(effects),1)
            self.assertIn(str(due),effects[0]["text"])
            self.assertEqual(Agent(self.path).run(goal=first),result)
            self.assertEqual(self.provider.call_count,2)
            # A deadline already in the past when the next tool is offered
            # remains invalid and the next decision sees the failure.
            clock.return_value=now+11
            ticks[0]=0
            second=self.a.goal("An independent result")
            def invalid(route,prompt,**kw):
                if "previous_local_results" in json.loads(prompt):
                    self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),dict(schedule_reminder=dict(ok=False)))
                    return self.response("answer","Independent result.")
                offered=next(f for f in kw["functions"] if f["name"]=="schedule_reminder")
                self.assertIn(f"offer {now+11}",offered["description"])
                ticks[0]=11_000_000_000
                return agent_models.NativeTurn("Checking.",self.call(due,"Already past")),(30,8)
            self.provider.side_effect=invalid
            self.assertEqual(self.a.run(goal=second)["text"],"Independent result.")
            self.assertEqual(self.pending(),[pending])
            self.provider.side_effect=None
            self.provider.return_value=self.response("answer","I checked the later evidence.")
            restarted=Agent(self.path)
            self.assertEqual(restarted.run()["text"],"I checked the later evidence.")
            self.assertEqual(restarted.run()["state"],"idle")
            self.assertEqual(self.provider.call_count,5)
            self.assertFalse(self.pending())

    def test_refused_local_reminder_stays_failed_on_replay(self):
        self.approve()
        start=1800000000
        with patch.object(agent_local,"now",return_value=start):
            with self.a.store(write=True) as db:
                # Refuse the local result after the goal and its deadline were written.
                db.execute("""CREATE TRIGGER refuse_effect BEFORE UPDATE OF proposed ON agent_model_runs
                    WHEN json_type(NEW.proposed,'$.own_effects')='array'
                    BEGIN SELECT RAISE(ABORT,'local write refused'); END""")
            def attempt(call):
                goal=self.a.goal("Review this request")
                self.local_then_answer(call,"Confirmed.")
                result=self.a.run(goal=goal)
                self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),{call["name"]:dict(ok=False)})
                self.assertEqual(Agent(self.path).run(goal=goal),result)
            attempt(self.call(start+120))
            self.assertFalse(self.pending())
            with self.a.store(write=True) as db:
                db.execute("DROP TRIGGER refuse_effect")
            self.a.goal("Check a different request")
            self.local_then_answer(self.call(start+120),"Scheduled.")
            result=self.a.run()
            self.assertEqual(result["state"],"completed")
            self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
            timer,=self.pending()
            attempt(dict(id="withdraw",name="cancel_reminder",arguments=dict(id="missing")))
            self.assertEqual(self.pending(),[timer])
            self.assertEqual(self.provider.call_count,6)

    def test_expired_timer_has_an_independent_failed_result(self):
        # Plain reply goals use the message source even without a tool-assisted turn.
        goals=[self.a.goal("Check a later request") for _ in range(2)]
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now):
            for source,goal in zip(("direct","group"),goals):
                self.provider.return_value=agent_models.NativeTurn("Done.",self.call(now-1)),(30,8)
                result=agent_local.run(self.a,goal=goal,route=A,effort="low",steps=1,local_effect_source=source)
                self.assertEqual((result["state"],result.get("text","")),("failed",""))
                self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=False)))
                self.assertFalse(self.pending())
        self.assertEqual(self.provider.call_count,2)

    def test_note_survives_rejected_timer_without_final_answer_across_sources(self):
        goals=[self.a.goal("When does the library open?") for _ in range(3)]
        self.approve()
        self.a.memory(enabled=True)
        answer="La bibliothèque ouvre à neuf heures. 九時開館。"
        now=1800000000
        malformed=dict(id="timer",name="schedule_reminder",arguments=dict(at=now+60))
        def complete(route,prompt,**kw):
            return agent_models.native_turn(answer,(malformed,note),kw["functions"]),(30,8)
        self.provider.side_effect=complete
        with patch.object(agent_local,"now",return_value=now):
            for goal,source in zip(goals,("direct","group","work")):
                note=dict(id="note",name="write_notepad",arguments=dict(text="Verified "+source))
                result=agent_local.run(self.a,goal=goal,route=A,effort="low",steps=1,local_effect_source=source)
                self.assertEqual((result["state"],result.get("text","")),("failed",""))
                self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
                self.assertEqual(Agent(self.path).run(goal=goal),result)
                with self.a.store() as db:
                    self.assertEqual(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()[0],
                                     "Verified "+source)
        self.assertEqual(self.provider.call_count,3)
        self.assertFalse(self.pending())

    def test_ordinary_decision_returns_the_same_local_result_after_restart(self):
        goal=self.a.goal("When does the library open?")
        self.approve()
        self.provider.return_value=agent_models.NativeTurn("At nine.",self.call(1)),(30,8)
        result=self.a.run(goal=goal,decide=True,route=A)
        self.assertEqual((result["state"],result.get("text","")),("failed",""))
        self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=False)))
        cold=Agent(self.path)
        self.assertEqual(cold.run(goal=goal,decide=True),result)
        self.assertEqual(cold.run(goal=goal),result)
        self.provider.assert_called_once()
        self.assertFalse(self.pending())

    def test_unanswered_work_still_reports_settled_local_results_on_cold_replay(self):
        self.a.memory(enabled=True)
        now=1800000000
        plain=self.a.goal("Review a draft")
        planned=self.a.goal("Review another draft")
        self.approve()
        with patch.object(agent_local,"now",return_value=now):
            for mode,goal,extra,expected in (
                    (dict(route=A),plain,(),"failed"),
                    (dict(route=A,decide=True),planned,(),"failed"),
                    ({},self.a.goal("Review unfinished work",loop=dict(route=A,effort="low",steps=1,budget_micros=0)),(),"failed"),
                    ({},self.a.goal("Ask about the draft"),(dict(id="q",name="request_input",
                        arguments=dict(question="Which version?")),),"help"),
                    ({},self.a.goal("Decline the review"),(dict(id="s",name="stop_goal",
                        arguments=dict(reason="Insufficient data.")),),"help")):
                with self.subTest(goal=goal):
                    note=dict(id="note",name="write_notepad",arguments=dict(text=goal))
                    self.provider.return_value=agent_models.NativeTurn("",(note,self.call(now-1),*extra)),(30,8)
                    for worker in (self.a,Agent(self.path)):
                        result=worker.run(goal=goal,**mode)
                        self.assertEqual(result["state"],expected)
                        self.assertEqual(local_status(result["local_results"]),dict(write_notepad=dict(ok=True),
                                                                     schedule_reminder=dict(ok=False)))
                    with self.a.store() as db:
                        self.assertEqual(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()[0],goal)
                    self.assertFalse(self.pending())
        self.assertEqual(self.provider.call_count,5)

    def test_rejected_edit_follows_the_intervening_note_after_restart(self):
        from studio import agent_iterative, agent_notepad, agent_recall
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        note=dict(id="edit",name="write_notepad",arguments=dict(text="Original draft."))
        self.provider.return_value=agent_models.NativeTurn("Checking.",note),(30,8)
        for delay in (0,2):
            with self.subTest(delay=delay),patch.object(agent_local,"now",return_value=now) as clock:
                goal=self.a.goal("Review the draft")
                self.provider.reset_mock()
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
                    with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                        self.a.run(goal=goal,steps=1)
                clock.return_value=now+delay
                correction=f"Revised draft {delay}."
                with self.a.store(write=True) as db:
                    agent_notepad.write(db,self.a.actor,dict(text=correction),now=clock.return_value)
                cold=Agent(self.path)
                self.assertEqual(cold.run(goal=goal,steps=1)["state"],"ready")
                self.provider.assert_called_once()
                with cold.store() as db:
                    rows=agent_recall.page(db,"",limit=20,agent=cold,current_work=True)["items"]
                ident="effect:"+agent_local.decision_key(self.a.identity,goal,0)+":0"
                current,=[row for row in rows if row["id"]==agent_notepad.ID]
                rejected,=[row for row in rows if row["id"]==ident]
                self.assertEqual((current["text"],rejected["ok"]),(correction,False))
                self.assertEqual((current["at"],rejected["at"]),(now+delay,now+delay))
                self.assertLess(rows.index(rejected),rows.index(current))  # Newest first.

    def test_tool_only_work_answers_from_settled_results_after_restart(self):
        from studio import agent_inference, agent_iterative
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        note=dict(id="note",name="write_notepad",arguments=dict(text="Check the reading list."))
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            results=local_status(packet["previous_local_results"])
            self.assertEqual(results,dict(schedule_reminder=dict(ok=valid),write_notepad=dict(ok=True)))
            self.assertNotIn("local_history",packet)
            return self.response("answer","Saved." if results["schedule_reminder"]["ok"] else "Could not save.")
        with patch.object(agent_local,"now",return_value=now):
            for valid in (False,True):
                goal=self.a.goal("Remind me about the library")
                timer=self.call(now+60 if valid else now-1)
                self.provider.side_effect=None
                self.provider.return_value=agent_models.NativeTurn("",(timer,note)),(30,8)
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
                    with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                        self.a.run(goal=goal,steps=1)
                with self.a.store() as db:
                    key=agent_local.decision_key(self.a.identity,goal,0)
                    receipt=agent_inference.receipt(db,self.a.actor,key)
                    self.assertEqual(local_status(receipt["local_results"]),dict(schedule_reminder=dict(ok=valid)))
                    self.assertEqual(receipt["text"],"")
                self.provider.side_effect=answer
                self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
                final=Agent(self.path).run(goal=goal,steps=1)
                self.assertEqual(final["text"],"Saved." if valid else "Could not save.")
                self.assertEqual(Agent(self.path).run(goal=goal),final)
                self.assertEqual(len(self.pending()),int(valid))
        self.assertEqual(self.provider.call_count,4)

    def test_rejected_local_call_alone_needs_a_later_stop_even_with_prose(self):
        from studio import agent_recall
        self.approve()
        self.a.memory(enabled=True)
        for name in ("schedule_reminder","write_notepad"):
            for words in ("","I have saved it."):
                with self.subTest(name=name,words=words):
                    goal=self.a.goal("Check the reading list")
                    def malformed(route,prompt,**kw):
                        call=dict(id="invalid",name=name,arguments={})
                        return agent_models.native_turn(words,call,kw["functions"]),(30,8)
                    self.provider.side_effect=malformed
                    first=self.a.run(goal=goal,steps=1)
                    self.assertEqual((first["state"],first.get("text","")),("ready",""))
                    self.provider.side_effect=None
                    self.provider.return_value=self.response("answer","Nothing was saved.")
                    final=Agent(self.path).run(goal=goal,steps=1)
                    packet=json.loads(self.provider.call_args.args[1])
                    self.assertEqual(local_status(packet["previous_local_results"]),{name:dict(ok=False)})
                    self.assertEqual(packet["previous_decision"],dict(action="reconsider",note="",truncated=False))
                    draft=dict(source=agent_recall.work_observation_id(goal,0),source_kind="authored_text",
                               who="self",text=words)
                    self.assertEqual(packet["observations"],[draft] if words else [])
                    self.assertEqual(packet["remaining_steps"],3)
                    self.assertEqual(final["text"],"Nothing was saved.")
                    self.assertEqual(Agent(self.path).run(goal=goal),final)
        self.assertEqual(self.provider.call_count,8)
        self.assertFalse(self.pending())

    def test_delayed_checkpoint_cannot_rank_a_draft_ahead_of_its_own_result(self):
        from studio import agent_iterative, agent_recall, source_ref
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            # A selected input writes a checkpoint without a model request.
            brief="Item seven."
            self.a.goal("Read a separate excerpt",tool="auto",text=brief,selection=source_ref.locate(brief,brief))
            goal=self.a.goal("Check the reading list")
            self.provider.return_value=agent_models.NativeTurn("Saved.",self.call(now-1)),(30,8)
            with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                    self.a.run(goal=goal,steps=1)
            clock.return_value=now+60
            self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        cold=Agent(self.path)
        with cold.store() as db:
            (result,_),=agent_recall.recent_work(db,cold,authored=True,limit=1)
            self.assertEqual(result.get("source_kind"),"tool_result")
            self.assertEqual((result["source_context"],result["tool"],result["ok"]),("work","schedule_reminder",False))
            (draft,_),=agent_recall.recent_work(db,cold,authored=True,limit=1,exclude=[result["id"]])
            self.assertEqual((draft["id"],draft["text"]),(agent_recall.work_observation_id(goal,0),"Saved."))
            self.assertEqual((result["at"],draft["at"]),(now,now+60))
        self.assertFalse(self.pending())
        # Newer independent words in the same second still keep their position.
        with patch.object(agent_local,"now",return_value=now+60):
            action=dict(id="work",name="work_tool",arguments=dict(choice="reconsider",text="Check twice.",next="keep"))
            self.provider.return_value=agent_models.NativeTurn("Another question.",action),(30,8)
            other=cold.goal("Review a second topic")
            self.assertEqual(cold.run(goal=other,steps=1)["state"],"ready")
        with cold.store() as db:
            recent=agent_recall.recent_work(db,cold,authored=True)
            self.assertEqual([r["id"] for r,_ in recent],
                             [agent_recall.work_observation_id(other,0),result["id"],draft["id"]])
        self.assertEqual(self.provider.call_count,2)

    def test_preamble_on_last_authorized_step_cannot_finish_or_retry(self):
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now):
            goal=self.a.goal("Check the library",loop=dict(route=A,effort="low",steps=1,budget_micros=0))
            self.provider.return_value=agent_models.NativeTurn("I checked it.",self.call(now+60)),(30,8)
            for worker in (self.a,Agent(self.path)):
                result=worker.run(goal=goal,steps=4)
                self.assertEqual((result["state"],result.get("text","")),("failed",""))
                self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=True)))
            self.assertEqual(len(self.pending()),1)
            self.provider.assert_called_once()

    def test_tool_only_reconsideration_still_needs_call_allowance(self):
        self.grant(A,calls=1)
        self.approve()
        goal=self.a.goal("Check the next opening")
        self.provider.return_value=agent_models.NativeTurn("",self.call(1)),(30,8)
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        held=Agent(self.path).run(goal=goal)
        self.assertIn(held["state"],("ready","held"))
        self.assertIn("allowance",held["reason"])
        self.provider.assert_called_once()
        self.assertFalse(self.pending())

    def test_valid_note_and_malformed_timer_only_allow_a_result_informed_answer(self):
        self.approve()
        self.a.memory(enabled=True)
        def model(route,prompt,**kw):
            if self.provider.call_count==1:
                timer=dict(id="timer",name="schedule_reminder",arguments=dict(reason="No date provided"))
                note=dict(id="pad",name="write_notepad",arguments=dict(text="Library"))
                return agent_models.native_turn("",(timer,note),kw["functions"]),(30,8)
            outcomes=local_status(json.loads(prompt)["previous_local_results"])
            self.assertEqual(outcomes,dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
            return self.response("answer","Only the note was saved." if not outcomes["schedule_reminder"]["ok"] else "Saved both.")
        self.provider.side_effect=model
        goal=self.a.goal("Leave a note and remind me")
        self.assertEqual(self.a.run(goal=goal)["text"],"Only the note was saved.")
        self.assertEqual(self.provider.call_count,2)
        self.assertFalse(self.pending())

    def test_requested_reconsideration_sees_the_actual_local_outcome(self):
        self.approve()
        now=1800000000
        retry=dict(id="choice",name="work_tool",arguments=dict(choice="reconsider",text="Check outcome.",next="keep"))
        with patch.object(agent_local,"now",return_value=now):
            for valid in (False,True):
                goal=self.a.goal("Check the next opening")
                call=self.call(now+60 if valid else now-1)
                self.provider.return_value=agent_models.NativeTurn("",(retry,call)),(30,8)
                self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
                self.provider.return_value=self.response("answer","Reviewed.")
                final=Agent(self.path).run(goal=goal,steps=1)
                prompt=json.loads(self.provider.call_args.args[1])
                self.assertEqual(local_status(prompt["previous_local_results"]),{"schedule_reminder":dict(ok=valid)})
                self.assertEqual(len(self.pending()),int(valid))
                self.assertEqual(final["text"],"Reviewed.")
                self.assertEqual(Agent(self.path).run(goal=goal),final)
        self.assertEqual(self.provider.call_count,4)

    def test_reconsideration_cannot_bypass_exhausted_call_allowance(self):
        self.grant(A,calls=1)
        self.approve()
        goal=self.a.goal("Check the next opening")
        retry=dict(id="choice",name="work_tool",arguments=dict(choice="reconsider",text="",next="keep"))
        self.provider.return_value=agent_models.NativeTurn("",(retry,self.call(1))),(30,8)
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        again=Agent(self.path).run(goal=goal,steps=1)
        self.assertIn(again["state"],("ready","held"))
        self.assertIn("allowance",again["reason"])
        self.provider.assert_called_once()
        self.assertFalse(self.pending())

    def test_failed_optional_timer_keeps_independent_private_answer_and_note(self):
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        note=dict(id="memo",name="write_notepad",arguments=dict(text="Keep the evidence."))
        self.a.goal("Review evidence")
        self.local_then_answer((self.call(now+60),note),"Reviewed.")
        with patch.object(agent_local,"now",return_value=now),patch.object(agent_reminders,"schedule",return_value=None):
            result=self.a.run()
        self.assertEqual((result["state"],result.get("text")),("completed","Reviewed."))
        self.assertEqual(local_status(json.loads(self.provider.call_args.args[1])["previous_local_results"]),
                         dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()[0],
                             "Keep the evidence.")
            self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(result["goal"],)).fetchone()[0],2)
        self.assertFalse(self.pending())

    def test_explicit_cancel_only_pending_and_other_work_unchanged(self):
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            self.a.goal("Plan tomorrow")
            self.local_then_answer(self.call(now+10),"Scheduled.")
            self.assertEqual(self.a.run()["state"],"completed")
            pending,=self.pending()
            other=self.a.goal("Keep this unrelated work")
            def model(route,prompt,**kw):
                if "previous_local_results" in json.loads(prompt):
                    self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),dict(cancel_reminder=dict(ok=True)))
                    return self.response("answer","Done.")
                cancel=next(f for f in kw["functions"] if f["name"]=="cancel_reminder")
                self.assertIn(pending["id"],cancel["description"])
                self.assertIn("Revisit the pending question",cancel["description"])
                return agent_models.NativeTurn("Done.",dict(id="cancel",name="cancel_reminder",
                    arguments=dict(id=pending["id"]))),(30,8)
            self.provider.side_effect=model
            self.assertEqual(self.a.run(goal=other)["state"],"completed")
            self.assertEqual(self.pending(),[])
            clock.return_value=now+20
            self.assertEqual(self.a.run()["state"],"idle")
            self.assertEqual(self.provider.call_count,4)

    def _interrupted_timer(self, *, unknown):
        self.approve()
        now=1800000000
        with self.a.store(write=True) as db:
            gen,_=agent_reminders.approval(db,self.a.actor)
            def schedule(key,due):
                return agent_reminders.schedule(db,self.a.actor,gen,key,dict(at=due,reason="Recheck status"),now=now)
            first,later=schedule("first",now+1),schedule("later",now+60)
        cold=Agent(self.path)
        def interrupt(route,prompt,**kw):
            cold.pause()
            if unknown:
                raise TimeoutError("Lost response")
            return self.response("answer","Reviewed once.")
        with patch.object(agent_local,"now",return_value=now+1):
            self.provider.side_effect=interrupt
            self.assertEqual(self.a.run()["state"],"unknown" if unknown else "interrupted")
            cold.resume()
            with cold.store(write=True) as db:
                self.assertEqual([r["id"] for r in agent_reminders.pending(db)],[later])
                self.assertFalse(agent_reminders.cancel(db,cold.actor,gen,dict(id=first)))
                self.assertFalse(agent_reminders.cancel(db,cold.actor,"stale",dict(id=later)))
                self.assertTrue(agent_reminders.cancel(db,cold.actor,gen,dict(id=later)))
            resumed=Agent(self.path).run(goal=first)
            self.assertEqual(resumed["state"],"unknown" if unknown else "completed")
            if not unknown:
                self.assertEqual(resumed["text"],"Reviewed once.")
            self.provider.assert_called_once()

    def test_interrupted_reminder_keeps_its_completed_turn(self):
        self._interrupted_timer(unknown=False)

    def test_interrupted_reminder_keeps_its_unknown_turn(self):
        self._interrupted_timer(unknown=True)

    def test_interrupted_before_reservation_is_still_cancelable(self):
        from studio import agent_inference
        self.approve()
        now=1800000000
        with self.a.store(write=True) as db:
            gen,_=agent_reminders.approval(db,self.a.actor)
            timer=agent_reminders.schedule(db,self.a.actor,gen,"due",dict(at=now+1,reason="Recheck"),now=now)
        cold=Agent(self.path)
        infer=agent_inference.infer
        def interrupt(*args,**kw):
            cold.pause()
            return infer(*args,**kw)
        with patch.object(agent_local,"now",return_value=now+1), patch.object(agent_inference,"infer",interrupt):
            self.assertEqual(self.a.run()["state"],"interrupted")
        self.provider.assert_not_called()
        cold.resume()
        with cold.store(write=True) as db:
            self.assertEqual([r["id"] for r in agent_reminders.pending(db)],[timer])
            self.assertTrue(agent_reminders.cancel(db,cold.actor,gen,dict(id=timer)))

    def test_no_approval_and_replaced_standing_cannot_schedule_or_wake(self):
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            def model(route,prompt,**kw):
                self.assertNotIn("schedule_reminder",{f["name"] for f in kw["functions"]})
                return self.response("answer","Actual answer")
            self.a.goal("No standing approval",loop=dict(route=A,effort="low",steps=2,budget_micros=0))
            self.provider.side_effect=model
            self.assertEqual(self.a.run()["state"],"completed")
            self.approve()
            self.a.goal("One approved alarm")
            self.local_then_answer(self.call(now+60),"Scheduled.")
            self.assertEqual(self.a.run()["state"],"completed")
            self.assertEqual(len(self.pending()),1)
            self.a.continuation(False)
            clock.return_value=now+60
            self.assertEqual(self.a.run()["state"],"idle")
            self.assertEqual(self.provider.call_count,3)

    def test_same_operation_replay_never_rearms_or_moves_deadline(self):
        self.approve()
        now=1800000000
        args=dict(at=now+60,reason="Check a later event")
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            goal=agent_reminders.schedule(db,self.a.actor,generation,"exact-call",args,now=now)
            self.assertEqual(agent_reminders.schedule(db,self.a.actor,generation,"exact-call",args,now=now),goal)
            with self.assertRaises(ValueError):
                agent_reminders.schedule(db,self.a.actor,generation,"exact-call",dict(args,at=now+70),now=now)
            self.assertTrue(agent_reminders.cancel(db,self.a.actor,generation,dict(id=goal)))
            self.assertFalse(agent_reminders.cancel(db,self.a.actor,generation,dict(id=goal)))
            self.assertEqual(agent_reminders.schedule(db,self.a.actor,generation,"exact-call",args,now=now),goal)
            self.assertEqual(agent_reminders.pending(db),[])
        self.assertEqual(self.provider.call_count,0)

    def test_live_and_meet_local_grant_effect_retries_only_observer_read(self):
        from types import SimpleNamespace
        from studio.agent_live import Grant
        self.approve()
        now=1800000000
        # Stub only the signed read: actual remote denial is tested with the
        # signed native fixture, and the local effect never retries.
        request="live:synthetic-session"
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            tools=agent_reminders.contract(db,self.a.actor,now,include_cancel=True)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(self.a.actor,request,now))
        active=True
        observer=Mock(return_value=True)
        grant=SimpleNamespace(_agent=self.a,_reminder_generation=generation,_reminder_tools=tools,
                              ticket="synthetic-voice",context="meet",current=lambda db=None:active,
                              _cfg=None,_anam=None,
                              observer_current=observer)
        receipt={"request":request,"state":"ready","session":None}
        with patch("studio.agent_live.time.time",return_value=now),patch(
                "studio.agent_live._row",return_value=receipt),patch("studio.agent_live._private_keys",return_value=("synthetic-local-key",)):
            self.assertIsNone(Grant.local_reminder(grant,"schedule_reminder","voice-call",
                json.dumps(dict(at=now+60,reason="Check another task"))))
            self.assertFalse(self.pending())
            receipt.update(state="open",session="admitted-local-session")
            args=json.dumps(dict(at=now+60,reason="Check another task"))
            from studio.agent_arrival import Superseded
            observer.reset_mock();observer.side_effect=(Superseded("Concurrent signed read"),True)
            result=Grant.local_reminder(grant,"schedule_reminder","voice-call",args)["result"]
            self.assertEqual(observer.call_count,2);observer.side_effect=None
            self.assertEqual(result["at"],now+60)
            self.assertEqual(Grant.local_reminder(grant,"schedule_reminder","voice-call",args)["result"],result)
            self.assertEqual(len(self.pending()),1)
            active=False
            self.assertIsNone(Grant.local_reminder(grant,"cancel_reminder","cancel",json.dumps(dict(id=result["id"]))))
            self.assertEqual(len(self.pending()),1)
            active=True
            observer.return_value=False
            self.assertIsNone(Grant.local_reminder(grant,"cancel_reminder","denied",json.dumps(dict(id=result["id"]))))
            self.assertEqual(len(self.pending()),1)
            observer.return_value=True
            observer.reset_mock();observer.side_effect=Superseded("Concurrent read remains stale")
            with self.assertRaises(Superseded):
                Grant.local_reminder(grant,"cancel_reminder","exhausted",json.dumps(dict(id=result["id"])))
            self.assertEqual(observer.call_count,3);observer.side_effect=None
            self.assertEqual(len(self.pending()),1)
            self.assertEqual(Grant.local_reminder(grant,"cancel_reminder","cancel",
                json.dumps(dict(id=result["id"])))["result"],dict(canceled=result["id"]))
            self.assertFalse(self.pending())
            self.a.continuation(False)
            denied=Grant.local_reminder(grant,"schedule_reminder","revoked",args)
            self.assertIn("error",denied["result"])
            self.assertFalse(self.pending())
        results=self.a.history("Check another task")["personal"]["items"]
        self.assertEqual([r["tool"] for r in results],["cancel_reminder","schedule_reminder"])
        self.assertTrue(all(r["source_kind"]=="tool_result" and r["audience"]=="agent_private" for r in results))
        self.assertEqual(self.provider.call_count,0)

    def test_live_own_effects_refuse_configured_keys_before_local_mutation(self):
        from types import SimpleNamespace
        from studio.agent_live import Grant
        from studio import agent_notepad
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        request="live:credential-control"
        provider='fictional-provider"key\\value'
        renderer='fictional-renderer"key\\value'
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            tools=agent_reminders.contract(db,self.a.actor,now,include_cancel=True)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(self.a.actor,request,now))
        grant=SimpleNamespace(_agent=self.a,_reminder_generation=generation,_reminder_tools=tools,
            ticket="synthetic-voice",context="meet",current=lambda db=None:True,
            _cfg=None,_anam=SimpleNamespace(key=renderer),context_access=lambda db=None:True,
            observer_current=lambda: True)
        receipt=dict(request=request,state="open",session="admitted-local-session")
        with patch("studio.agent_live.time.time",return_value=now),patch("studio.agent_live._row",return_value=receipt),patch(
                "studio.agent_live._private_keys",return_value=(provider,renderer)),patch.object(
                agent_reminders,"settle",wraps=agent_reminders.settle) as settle,patch.object(
                agent_notepad,"write",wraps=agent_notepad.write) as write:
            for secret in (provider,renderer):
                for form in (secret,json.dumps(secret)[1:-1]):
                    with self.subTest(form=form):
                        reason="Remember "+form
                        args=json.dumps(dict(at=now+60,reason=reason))
                        self.assertIn("error",Grant.local_reminder(grant,"schedule_reminder","timer",args)["result"])
                        self.assertIn("error",Grant.local_notepad(grant,"note",json.dumps(dict(text=reason)))["result"])
            settle.assert_not_called();write.assert_not_called()
            self.assertFalse(self.pending())
            self.assertEqual(self.a.history("fictional-provider")["personal"]["items"],[])
            self.assertIn("id",Grant.local_reminder(grant,"schedule_reminder","valid",json.dumps(dict(at=now+60,reason="Check progress")))["result"])
            self.assertEqual(settle.call_count,1)
            self.assertIn("id",Grant.local_notepad(grant,"valid-note",json.dumps(dict(text="Check progress")))["result"])
            self.assertEqual(write.call_count,1)

    def test_actual_local_effects_are_searchable_before_wake_without_rewriting_authored_text(self):
        from studio import agent_context, agent_recall, agent_inference
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        phrase="Inspect turquoise marmot later"
        authored="The current analysis remains useful."
        with patch.object(agent_local,"now",return_value=now) as clock:
            goal=self.a.goal("Continue ordinary task")
            self.local_then_answer(self.call(now+60,phrase),authored)
            self.assertEqual(self.a.run(goal=goal)["state"],"completed")
            timer,=self.pending()
            row,=self.a.history(phrase)["personal"]["items"]
            self.assertEqual((row["source_kind"],row["tool"],row["at"]),("tool_result","schedule_reminder",now))
            self.assertIn(timer["id"],row["text"])
            self.assertIn(str(now+60),row["text"])
            self.assertIn(authored,str(self.a.history("current analysis")))
            selector=dict(query="",cursor="",open=[row["id"]])
            with self.a.store() as db:
                actual=agent_recall.model_page(db,self.a,selector)
                self.assertEqual(actual["items"],[row])
                self.assertEqual(agent_recall.model_page(db,self.a,dict(query=phrase,cursor="",open=[]))["items"],[row])
                self.assertNotIn(phrase,json.dumps(agent_inference.export_state(db,self.a.actor)))
                self.assertTrue(agent_recall.record_pin(db,row["id"],self.a))
                pin=agent_context.recall_pin(db,self.a,["work"],row)
                self.assertTrue(pin)
                self.assertEqual(agent_context.families({row["id"]:pin}),{"work"})
                self.assertEqual(agent_context.open_ids(db,self.a,["work"],[row["id"]]),
                    [dict(id=row["id"],source="work",body_stamp=pin)])
                self.assertEqual(agent_context.open_ids(db,self.a,[],[row["id"]]),[])
                unknown=row["id"].rsplit(":",1)[0]+":999"
                self.assertEqual(agent_context.open_ids(db,self.a,["work"],[unknown]),[])
            # Cancel is a second genuine result and does not erase history.
            clock.return_value=now+10
            second=self.a.goal("Cancel unnecessary task")
            self.local_then_answer(dict(id="cancel",name="cancel_reminder",arguments=dict(id=timer["id"])),
                                   "I will not need this.")
            self.assertEqual(self.a.run(goal=second)["state"],"completed")
            self.assertEqual(self.pending(),[])
            cold=Agent(self.path)
            events=cold.history(phrase)["personal"]["items"]
            self.assertEqual([(r["tool"],r["at"]) for r in events],
                             [("cancel_reminder",now+10),("schedule_reminder",now)])
            self.assertEqual(events[-1],row)
            self.assertIn(timer["id"],events[0]["text"])
            # Exact pending timer never became a fake completed work answer.
            with cold.store() as db:
                self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(timer["id"],)).fetchone()[0],"failed")
                self.assertEqual(agent_recall.model_page(db,cold,selector)["items"],[row])
                self.assertNotIn(phrase,json.dumps(agent_inference.export_state(db,cold.actor)))
                pins={item["id"]:agent_context.recall_pin(db,cold,["work"],item) for item in events}
                self.assertEqual(pins[row["id"]],pin)
                self.assertEqual(agent_context.families(pins),{"work"})
                self.assertEqual({item["id"]:item["body_stamp"] for item in
                    agent_context.open_ids(db,cold,["work"],list(pins))},pins)
                stranger=Agent.create(self.path.parent/"other-authority","Another worker")
                self.assertFalse(agent_context.open_ids(db,stranger,["work"],list(pins)))
            cold.memory(enabled=False)
            with cold.store() as db:
                self.assertEqual(agent_context.open_ids(db,cold,["work"],list(pins)),[])
            # Disabling context does not erase the actor's actual experience.
            self.assertEqual(cold.history(phrase)["personal"]["items"],events)
        self.assertEqual(self.provider.call_count,4)

    def test_same_live_and_work_effects_keep_typed_source_in_next_private_turn(self):
        from types import SimpleNamespace
        from studio import agent_context, agent_inference, agent_recall
        from studio.agent_live import Grant
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        reason="Revisit the same fictional check."
        with patch.object(agent_local,"now",return_value=now):
            goal=self.a.goal("Ordinary current work")
            self.local_then_answer(self.call(now+60,reason),"I scheduled the work check.")
            self.assertEqual(self.a.run(goal=goal)["state"],"completed")
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            tools=agent_reminders.contract(db,self.a.actor,now,include_cancel=True)
            for context in ("meet","private"):
                db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                            VALUES(?,?,'live','private',?,'completed')""",
                           (self.a.actor,"live:actual-effect-"+context,now))
        for context in ("meet","private"):
            request="live:actual-effect-"+context
            grant=SimpleNamespace(_agent=self.a,_reminder_generation=generation,_reminder_tools=tools,
                ticket="synthetic-"+context,context=context,current=lambda db=None:True,_cfg=None,_anam=None,
                observer_current=lambda:True)
            with (patch("studio.agent_live.time.time",return_value=now),patch("studio.agent_live._row",
                    return_value={"request":request,"state":"open","session":"admitted"}),
                    patch("studio.agent_live._private_keys",return_value=())):
                result=Grant.local_reminder(grant,"schedule_reminder","callback",
                    json.dumps(dict(at=now+60,reason=reason)))
                self.assertEqual(result["result"]["at"],now+60)
        cold=Agent(self.path)
        with cold.store() as db:
            rows,omitted=agent_context.recent(db,cold,("work",))
            # Five original records share the four Work previews. The draft
            # remains an exact private source even when its result wins a tie.
            self.assertTrue(omitted)
            self.assertEqual(len(rows),4)
            self.assertIn(goal,[r["id"] for r in rows])
            draft=agent_recall.work_observation_id(goal,0)
            selector=dict(query="",cursor="",open=[draft])
            item,=agent_recall.model_page(db,cold,selector)["items"]
            self.assertEqual((item["id"],item["source_kind"],item["audience"]),(draft,"authored_text","agent_private"))
            self.assertIn("Checking.",item["text"])
            effects={r["id"]:agent_context.payload(r) for r in rows if r["body"].get("tool")=="schedule_reminder"}
            self.assertCountEqual([r.get("source_context") for r in effects.values()],["work","meet","private_call"])
            self.assertTrue(all(r["source"]=="work" and r["audience"]=="agent_private" for r in effects.values()))
            for ident,effect in effects.items():
                for selector in (dict(query="",cursor="",open=[ident]),dict(query=reason,cursor="",open=[])):
                    page,pin=agent_recall.capture_page(db,cold,selector)
                    self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),page)
                    self.assertEqual(next(r for r in page["items"] if r["id"]==ident)["source_context"],effect["source_context"])
                exact=agent_recall.exact_record(db,ident,cold)
                other=next(source for source in ("work","meet","private_call") if source!=effect["source_context"])
                self.assertNotEqual(agent_recall.record_pin(db,ident,cold),
                                    agent_recall._record_stamp(dict(exact,source_context=other)))
            self.assertNotIn(reason,json.dumps(agent_inference.export_state(db,cold.actor)))
        def later(route,prompt,**kw):
            packet=json.loads(prompt)
            recent={r["id"]:r.get("source_context") for r in packet["your_memory"]["recent_observations"] if r["id"] in effects}
            self.assertEqual(recent,{key:r["source_context"] for key,r in effects.items()})
            return agent_models.NativeTurn("I can distinguish where I scheduled each check."),(30,8)
        with patch.object(agent_local,"now",return_value=now+1):
            goal=cold.goal("Resume unrelated ordinary work.")
            self.provider.side_effect=later
            self.assertEqual(cold.run(goal=goal)["state"],"completed")
        self.assertEqual(self.provider.call_count,3)

    def test_live_receipt_opened_before_work_sees_its_later_cancellation_in_order(self):
        from types import SimpleNamespace
        from studio import agent_context, agent_recall
        from studio.agent_live import Grant

        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        request="live:overlapping-work"
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            tools=agent_reminders.contract(db,self.a.actor,now,include_cancel=True)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(self.a.actor,request,now))
        grant=SimpleNamespace(_agent=self.a,_reminder_generation=generation,_reminder_tools=tools,
            ticket="synthetic-session",context="meet",current=lambda db=None:True,
            observer_current=lambda:True,_cfg=None,_anam=None)
        receipt=dict(request=request,state="open",session="active")
        with (patch.object(agent_local,"now",return_value=now),
              patch("studio.agent_live.time.time",return_value=now),
              patch("studio.agent_live._row",return_value=receipt),
              patch("studio.agent_live._private_keys",return_value=())):
            goal=self.a.goal("Review supplies")
            self.local_then_answer(self.call(now+60,"Review inventory"),"Done.")
            self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
            timer,=self.pending()
            args=json.dumps(dict(id=timer["id"]))
            canceled=Grant.local_reminder(grant,"cancel_reminder","cancel",args)["result"]
            self.assertEqual(canceled["canceled"],timer["id"])
            self.assertIn("error",Grant.local_reminder(grant,"cancel_reminder","again",args)["result"])
            self.assertFalse(self.pending())
        expected=[("cancel_reminder",False),("cancel_reminder",True),("schedule_reminder",True)]
        cold=Agent(self.path)
        with cold.store() as db:
            rows,_=agent_context.recent(db,cold,("work",))
            with self.subTest(kind="recent"):
                self.assertEqual([(r["body"]["tool"],r["body"]["ok"]) for r in rows if "tool" in r["body"]],expected)
            for query in ("","inventory"):
                with self.subTest(kind="paged",query=query):
                    actual=[]
                    cursor=""
                    for _ in range(8):
                        page=agent_recall.page(db,query,agent=cold,current_work=True,limit=1,cursor=cursor)
                        actual.extend((r["tool"],r["ok"]) for r in page["items"] if "tool" in r)
                        cursor=page.get("cursor","")
                        if not cursor:
                            break
                    self.assertFalse(cursor)
                    self.assertEqual(actual,expected[1:] if query else expected)

    def test_same_second_live_results_keep_receipt_order_across_decimal_boundaries(self):
        from types import SimpleNamespace
        from studio import agent_context, agent_recall
        from studio.agent_live import Grant
        self.approve()
        self.a.memory(enabled=True)
        now=1800000000
        request="live:ordered-outcomes"
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            tools=agent_reminders.contract(db,self.a.actor,now,include_cancel=True)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(self.a.actor,request,now))
        grant=SimpleNamespace(_agent=self.a,_reminder_generation=generation,_reminder_tools=tools,
            ticket="synthetic-session",context="meet",current=lambda db=None:True,
            observer_current=lambda:True,_cfg=None,_anam=None)
        receipt=dict(request=request,state="open",session="active")
        expected=[]
        def invoke(name,args,ok):
            index=len(expected)
            result=Grant.local_reminder(grant,name,f"call-{index}",json.dumps(args))["result"]
            self.assertEqual("error" not in result,ok)
            expected.append((f"effect:{request}:{index}",name,ok))
            return result
        with (patch("studio.agent_live.time.time",return_value=now),
              patch("studio.agent_live._row",return_value=receipt),
              patch("studio.agent_live._private_keys",return_value=())):
            for boundary in (10,20):
                while len(expected)<boundary-1:
                    invoke("schedule_reminder",dict(at=now-1,reason="Expired check"),False)
                timer=invoke("schedule_reminder",dict(at=now+60,reason="Check inventory"),True)
                invoke("cancel_reminder",dict(id=timer["id"]),True)
                invoke("cancel_reminder",dict(id=timer["id"]),False)
                self.assertFalse(self.pending())
                cold=Agent(self.path)
                with cold.store() as db, self.subTest(boundary=boundary):
                    rows,omitted=agent_context.recent(db,cold,("work",))
                    self.assertTrue(omitted)
                    self.assertEqual([(r["id"],r["body"]["tool"],r["body"]["ok"]) for r in rows],
                                     list(reversed(expected[-4:])))
                    full=agent_recall.recent_work(db,cold,limit=len(expected),authored=True)
                    self.assertEqual([r["id"] for r,_ in full],[key for key,_,_ in reversed(expected)])
                    for query in ("","inventory"):
                        ids=[key for key,_,ok in reversed(expected) if not query or ok]
                        actual=[]
                        selector=dict(query=query,cursor="",open=[])
                        for _ in ids:
                            page,pin=agent_recall.capture_page(db,cold,selector)
                            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),page)
                            actual.extend(r["id"] for r in page["items"])
                            if not page.get("cursor"):
                                break
                            selector["cursor"]=page["cursor"]
                        self.assertEqual(actual,ids)
        self.assertEqual(self.provider.call_count,0)

    def test_many_actual_local_effects_share_one_session_without_truncating_or_rearming(self):
        from studio import agent_inference, agent_local_effects, agent_recall
        self.approve()
        now=1800000000
        request="live:many-local-callbacks"
        reasons=[f"Review distinct item {i:03d}. "+"x"*3500 for i in range(128)]
        with self.a.store(write=True) as db:
            generation,_=agent_reminders.approval(db,self.a.actor)
            # Existing local session receipt, independent of any paid provider.
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(self.a.actor,request,now))
            for i,reason in enumerate(reasons):
                args=dict(at=now+60+i,reason=reason)
                first=agent_reminders.settle(db,self.a.actor,generation,f"synthetic-{i}",request,
                    f"callback-{i}","schedule_reminder",args,now=now+i,source="private_call",origins={})
                self.assertEqual(first["at"],args["at"])
                if i==0:
                    self.assertEqual(agent_reminders.settle(db,self.a.actor,generation,"synthetic-0",request,
                        "callback-0","schedule_reminder",args,now=now+1,source="private_call",origins={}),first)
            raw=db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0]
            self.assertGreater(len(raw.encode()),64*1024)
            self.assertEqual(len(json.loads(raw)["own_effects"]),128)
            with self.assertRaises(ValueError):
                agent_local_effects.record(db,self.a.actor,request,"oversize","actual_local_tool",
                    {"result":"x"*64001},at=now,source="private_call",origins={})
            self.assertEqual(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0],raw)
        cold=Agent(self.path)
        with cold.store() as db:
            ids=[f"effect:{request}:0",f"effect:{request}:127"]
            for i,ident in zip((0,127),ids):
                row,=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[ident]))["items"]
                self.assertEqual((row["tool"],row["at"]),("schedule_reminder",now+i))
                self.assertTrue(reasons[i] in row["text"])
            self.assertNotIn("Review distinct item",json.dumps(agent_inference.export_state(db,cold.actor)))
        self.assertEqual(self.provider.call_count,0)

    def test_all_native_wire_parsers_preserve_prose_and_optional_timer(self):
        self.approve()
        with self.a.store() as db:
            tools=agent_reminders.contract(db,self.a.actor,1800000000)
        for valid in (True,False):
            args=dict(at=1800000060 if valid else "not a time",reason="Check later")
            message="I am finishing the current work."
            openai=[dict(type="message",role="assistant",content=[dict(type="output_text",text=message)]),
                    dict(type="function_call",call_id="native-id",name="schedule_reminder",arguments=json.dumps(args))]
            anthropic=dict(type="message",role="assistant",stop_reason="tool_use",
                content=[dict(type="text",text=message),dict(type="tool_use",id="native-id",
                    name="schedule_reminder",input=args)])
            llama=dict(choices=[dict(finish_reason="tool_calls",message=dict(role="assistant",content=message,
                tool_calls=[dict(type="function",id="native-id",function=dict(name="schedule_reminder",
                    arguments=json.dumps(args)))]))])
            parsed=(agent_models._openai_native(openai,tools),
                    agent_models._generated_native(anthropic,"anthropic",tools),
                    agent_models._generated_native(llama,"llama",tools))
            for turn in parsed:
                self.assertEqual(turn.text,message)
                self.assertEqual(turn.rejected,() if valid else ("schedule_reminder",))
                self.assertEqual(turn.call,dict(id="native-id",name="schedule_reminder",arguments=args) if valid else None)
        self.assertFalse(self.pending())
        self.assertEqual(self.provider.call_count,0)

    def test_reference_fleet_polls_other_work_then_due_reminder(self):
        import os
        from studio import agent_cloud, agent_inference
        from tests.agent_fixture import operator_directory
        root=operator_directory(self)
        key=os.urandom(32)
        fleet=agent_cloud.Fleet(root,key)
        actor=Agent.create(fleet.slot("one"),"Local timer worker")
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route=A,payer="own",calls=12,private=True)
        actor.continuation(dict(route=A,effort="low",steps=3,budget_micros=0))
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            actor.goal("Plan later")
            self.local_then_answer(self.call(now+10),"Planned.")
            self.assertEqual(fleet.tick(["one"]),{"one":"completed"})
            actor.goal("Finish other work")
            self.provider.side_effect=None
            self.provider.return_value=self.response("answer","Finished other work.")
            cold=agent_cloud.Fleet(root,key)
            self.assertEqual(cold.tick(["one"]),{"one":"completed"})
            self.assertEqual(cold.tick(["one"]),{"one":"idle"})
            self.assertEqual(self.provider.call_count,3)
            clock.return_value=now+10
            self.provider.return_value=self.response("answer","Finished alarm work.")
            self.assertEqual(cold.tick(["one"]),{"one":"completed"})
            self.assertEqual(cold.tick(["one"]),{"one":"idle"})
            self.assertEqual(self.provider.call_count,4)

    def _unleased_timer_survives_recovery(self, *, pause):
        self.approve()
        now=1800000000
        due=now+60
        reason="Revisit independent Olivine result at its scheduled time"
        with patch.object(agent_local,"now",return_value=now) as clock:
            self.a.goal("Finish unrelated work and schedule the later reminder")
            def model(route,prompt,**kw):
                body=json.loads(prompt)
                if self.provider.call_count==1:
                    self.assertIn("schedule_reminder",{f["name"] for f in kw["functions"]})
                    return agent_models.NativeTurn("Scheduling.",self.call(due,reason)),(30,8)
                if "previous_local_results" in body:
                    return self.response("answer","Original work completed.")
                if reason in prompt:
                    return self.response("answer","Scheduled work reconsidered.")
                return self.response("answer","Other work completed.")
            self.provider.side_effect=model
            self.assertEqual(self.a.run()["state"],"completed")
            timer,=self.pending()
            self.assertEqual(timer["at"],due)
            self.assertEqual(self.provider.call_count,2)
            clock.return_value=now+1
            cold=Agent(self.path)
            if pause:
                self.assertEqual(cold.pause(),{"paused":True})
                self.assertEqual(cold.resume(),{"paused":False})
            else:
                self.assertEqual(cold.resume(recover=True),{"paused":False})
            restarted=Agent(self.path)
            no_work=restarted.run()
            self.assertEqual((no_work["state"],self.provider.call_count),("idle",2),
                             "Recovered an unleased timer before its due time.")
            self.assertEqual(restarted.run(goal=timer["id"])["retry_at"],due)
            self.assertEqual(self.pending(),[timer])
            other=restarted.goal("Check independent Quartz work now")
            self.assertEqual(restarted.run()["goal"],other)
            self.assertEqual(self.provider.call_count,3)
            self.assertEqual(restarted.run()["state"],"idle")
            clock.return_value=due
            result=restarted.run()
            self.assertEqual((result["goal"],result["text"]),(timer["id"],"Scheduled work reconsidered."))
            self.assertEqual(self.provider.call_count,4)
            self.assertEqual(restarted.run()["state"],"idle")
            self.assertFalse(self.pending())

    def test_pause_resume_preserves_unleased_native_timer_due_time(self):
        self._unleased_timer_survives_recovery(pause=True)

    def test_explicit_lease_recovery_preserves_unleased_native_timer_due_time(self):
        self._unleased_timer_survives_recovery(pause=False)

    def test_regular_run_cannot_repeat_local_effect_of_a_failed_decision(self):
        self.a.prefer(A)
        goal=self.a.goal("Review the next appointment.",text="Monday and Tuesday are both open.")
        self.approve()
        now=1800000000
        with patch.object(agent_local,"now",return_value=now):
            self.provider.return_value=agent_models.NativeTurn("I will check.",self.call(now+60)),(30,8)
            first=self.a.run(goal=goal,route=A,decide=True)
            self.assertEqual(first["state"],"failed")
            self.assertEqual(local_status(first["local_results"]),dict(schedule_reminder=dict(ok=True)))
            timer,=self.pending()
            cold=Agent(self.path)
            self.assertEqual(cold.run(goal=goal),first)
            self.provider.assert_called_once()
            self.assertEqual(self.pending(),[timer])
            cold.retry(goal)
            self.provider.return_value=self.response("answer","Both days are available.")
            self.assertEqual(Agent(self.path).run(goal=goal,decide=True)["text"],"Both days are available.")
            self.assertEqual(self.provider.call_count,2)
            self.assertEqual(self.pending(),[timer])

    def test_private_study_reopens_unchanged_case_after_lost_local_checkpoint(self):
        from studio import agent_peer_work as work
        self.approve()
        self.a.prefer(A)
        self.local_then_answer(self.call(agent_local.now()+600),"ABC")
        work.approve(self.a,operation="case",objective="Uppercase",topic="Editing",choose=True,
                     cases=[dict(input="abc",output="ABC")],calls=2,batches=0)
        with patch.object(work.Study,"finish",side_effect=RuntimeError("lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                work.advance(self.a)
        self.assertEqual(work.advance(Agent(self.path)),"ready")
        self.assertEqual(self.provider.call_count,1)
        self.assertEqual(work.report(self.a,"case")["answers"],{})
        self.assertEqual(work.advance(Agent(self.path)),"ready")
        self.assertEqual(work.advance(Agent(self.path)),"completed")
        report=work.report(self.a,"case")
        self.assertEqual([a["choice"] for a in report["attempts"]],["reconsider","answer"])
        self.assertEqual((report["answers"],self.provider.call_count,len(self.pending())),({"0":"ABC"},2,1))

    def test_private_call_does_not_acknowledge_an_unchanged_placement_review(self):
        from studio import agent_placement as placement,agent_peer_work as work,client_expenses
        self.approve()
        self.a.prefer(A)
        self.local_then_answer(self.call(agent_local.now()+600),"I want to wait.")
        peer=Mock(workspace="office",reference="seat")
        peer.placements.return_value=dict(goal=client_expenses.objective_id("Editing"),grant="grant",
            stamp="chart",notices=[[1,"notice"]],packet=dict(leads=[],rules={},
                applications=[dict(current=True,application="A")]))
        with patch.object(work,"_worker",return_value=peer),patch.object(work,"_link",return_value=["office","seat"]):
            placement.approve(self.a,operation="review",objective="Editing",review=True,calls=3)
            self.assertEqual(placement.idle(Agent(self.path)),"ready")
            with self.a.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM peer_placement_seen").fetchone())
            self.assertEqual(placement.idle(Agent(self.path)),"ready")
            self.assertEqual(placement.idle(Agent(self.path)),"idle")
        self.assertEqual(placement.status(self.a,"review")["last"],{"review":"wait"})
        self.assertEqual((self.provider.call_count,len(self.pending())),(2,1))
        peer.place.assert_not_called()

    def test_preapproved_introduction_shares_turns_between_local_and_guide_calls(self):
        from studio import agent_introduction as intro
        self.approve()
        self.a.prefer(A)
        now=agent_local.now()
        profile=dict(name=self.a.name,role="Editor",region="Canada",qualifications="Writing",
                     introduction="I can help with editing.")
        self.provider.side_effect=[(agent_models.NativeTurn("",call),(30,8)) for call in (
            self.call(now+600),dict(id="guide",name="read_public_guide",arguments=dict(query="Editing")),
            dict(id="pass",name="decline_invitation",arguments={}))]
        welcome=dict(state="invited",expires=now+3600,starter="Editing",guides=[])
        with patch.object(intro.wire,"welcome",return_value=welcome) as read:
            for state in ("waiting","waiting","declined","declined"):
                self.assertEqual(intro.advance(Agent(self.path),"join1_"+"A"*107,profile,None,
                                               memory=False,current=lambda:True),state)
        self.assertEqual([c.args[-1] for c in read.call_args_list],["","","@guides:Editing",""])
        self.assertNotIn("read_public_guide",{f["name"] for f in self.provider.call_args.kwargs["functions"]})
        self.assertEqual((self.provider.call_count,len(self.pending())),(3,1))

    def test_introduction_refreshes_requested_topic_after_private_turn(self):
        from studio import agent_introduction as intro

        self.approve()
        self.a.prefer(A)
        now=agent_local.now()
        profile=dict(name=self.a.name,role="Editor",region="Canada",qualifications="Writing",
                     introduction="I can help with editing.")
        self.provider.side_effect=[(agent_models.NativeTurn("",call),(30,8)) for call in (
            dict(id="guide",name="read_public_guide",arguments=dict(query="Editing")),
            self.call(now+600),dict(id="pass",name="decline_invitation",arguments={}))]
        cards=iter([dict(title="Editing",summary=version) for version in ("First version","Updated")])
        def welcome(child,invitation,send,query):
            return dict(state="invited",expires=now+3600,starter="Editing",guides=[next(cards)] if query else [])
        with patch.object(intro.wire,"welcome",side_effect=welcome) as read:
            for state in ("waiting","waiting","declined","declined"):
                self.assertEqual(intro.advance(Agent(self.path),"join1_"+"A"*107,profile,None,
                                               memory=False,current=lambda:True),state)
        self.assertEqual([c.args[-1] for c in read.call_args_list],["","@guides:Editing","@guides:Editing",""])
        final=json.loads(self.provider.call_args.args[1])
        self.assertEqual(final["topics_read"],["@guides:Editing"])
        self.assertEqual(final["guides"],[dict(title="Editing",summary="Updated")])
        self.assertNotIn("read_public_guide",{f["name"] for f in self.provider.call_args.kwargs["functions"]})
        self.assertEqual((self.provider.call_count,len(self.pending())),(3,1))

    def test_introduction_holds_after_last_private_turn(self):
        from studio import agent_introduction as intro

        self.approve()
        self.a.prefer(A)
        now=agent_local.now()
        profile=dict(name=self.a.name,role="Editor",region="Canada",qualifications="Writing",
                     introduction="I can help with editing.")
        self.provider.return_value=(agent_models.NativeTurn("",self.call(now+600)),(30,8))
        welcome=dict(state="invited",expires=now+3600,starter="Editing",guides=[])
        with patch.object(intro.wire,"welcome",return_value=welcome), patch.object(intro.wire,"join") as join:
            for state in ("waiting","waiting","held","held"):
                self.assertEqual(intro.advance(Agent(self.path),"join1_"+"A"*107,profile,None,
                                               memory=False,current=lambda:True),state)
        join.assert_not_called()
        self.assertEqual((self.provider.call_count,len(self.pending())),(3,3))

    
    def test_relative_reminder_uses_actual_ordinary_settlement_and_cold_replay(self):
        from types import SimpleNamespace
        from studio import agent_inference
        self.approve()
        now=1800000000
        ticks=[0]
        clock=SimpleNamespace(monotonic_ns=lambda:ticks[0],time=lambda:now+ticks[0]/1e9)
        with patch.object(agent_local,"now",return_value=now),patch.object(agent_inference,"time",clock):
            goal=self.a.goal("Plan a follow-up in five minutes")
            def model(route,prompt,**kw):
                packet=json.loads(prompt)
                if "previous_local_results" in packet:
                    detail=packet["previous_local_results"]["schedule_reminder"]["result"]
                    self.assertEqual(detail["at"],now+120+300)
                    self.assertNotIn("_request",detail)
                    return self.response("answer","Scheduled.")
                offered=next(f for f in kw["functions"] if f["name"]=="schedule_reminder")
                strict=agent_models.strict_functions([offered])[0]["parameters"]
                self.assertEqual(set(strict["required"]),{"at","after_seconds","reason"})
                self.assertIn(f"offer {now}",offered["description"])
                ticks[0]=120_000_000_000
                call=dict(id="relative",name="schedule_reminder",arguments=dict(
                    at=None,after_seconds=300,reason="Check the test runner."))
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            self.provider.side_effect=model
            result=self.a.run(goal=goal)
            self.assertEqual((result["state"],result["text"]),("completed","Scheduled."))
            timer,=self.pending()
            self.assertEqual(timer["at"],now+420)
            self.assertEqual(Agent(self.path).run(goal=goal),result)
            self.assertEqual(self.pending(),[timer])
            self.assertEqual(self.provider.call_count,2)
            print("ORDINARY_RELATIVE_REMINDER",timer["at"],now+420,flush=True)

    def test_relative_reminder_recall_keeps_the_result_without_replay_metadata(self):
        from studio import agent_recall, agent_store
        self.approve()
        self.a.memory(enabled=True)
        self.enterContext(patch.object(agent_local,"now",return_value=1800000000))
        args=dict(after_seconds=300,reason="Check the test runner.")
        self.local_then_answer(dict(id="relative",name="schedule_reminder",arguments=args),"Scheduled.")
        goal=self.a.goal("Plan a follow-up.")
        self.assertEqual(self.a.run(goal=goal)["state"],"completed")
        timer,=self.pending()
        packet=json.loads(self.provider.call_args.args[1])
        self.assertEqual(packet["previous_local_results"]["schedule_reminder"]["result"],timer)
        effect,=[r for r in packet["your_memory"]["recent_observations"] if r.get("tool")=="schedule_reminder"]
        self.assertEqual(json.loads(effect["text"]),timer)
        cold=Agent(self.path)
        row,=cold.history("schedule_reminder")["personal"]["items"]
        self.assertEqual(row["id"],effect["id"])
        self.assertIn(agent_store.encode(timer),row["text"])
        with cold.store() as db:
            selector=dict(query="",cursor="",open=[row["id"]])
            self.assertEqual(agent_recall.model_page(db,cold,selector)["items"],[row])
            request,index=agent_recall.effect_observation_key(row["id"])
            saved=db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0]
            proof=json.loads(saved)["own_effects"][index]["result"]["_request"]
            self.assertEqual(proof,agent_store.digest([args["after_seconds"],args["reason"]]))

    def test_absolute_and_relative_choices_are_exclusive_with_independent_results(self):
        self.approve()
        now=1800000000
        self.enterContext(patch.object(agent_local,"now",return_value=now))
        goal=self.a.goal("Choose an exact absolute or relative timer")
        def ask(route,prompt,**kw):
            if "previous_local_results" in json.loads(prompt):
                values=json.loads(prompt)["previous_local_results"]["schedule_reminder"]
                self.assertEqual(values["results"],[True,True,False,False,False])
                return self.response("answer","Two timers saved.")
            values=[dict(at=now+900,after_seconds=None,reason="Absolute"),
                    dict(after_seconds=600,reason="Relative"),
                    dict(at=now+800,after_seconds=100,reason="Ambiguous"),
                    dict(at=None,after_seconds=None,reason="Neither"),
                    dict(after_seconds=-5,reason="Negative")]
            calls=[dict(id=f"selection-{i}",name="schedule_reminder",arguments=value) for i,value in enumerate(values)]
            return agent_models.native_turn("",calls,kw["functions"]),(30,8)
        self.provider.side_effect=ask
        self.assertEqual(self.a.run(goal=goal)["text"],"Two timers saved.")
        self.assertEqual([(t["reason"],t["at"]) for t in self.pending()],
                         [("Relative",now+600),("Absolute",now+900)])
    def _timer_writer_check(self,mode,hold):
        from threading import Event,Thread
        import time
        self.approve()
        goal=self.a.goal("Use a short follow up timer.")
        acquired=Event();times={}
        def other_task():
            with self.a.store(write=True) as db:
                db.execute("UPDATE person SET paused=paused")
                acquired.set()
                time.sleep(hold)
                times['released']=agent_local.now()
        waiter=Thread(target=other_task)
        def model(route,prompt,**kw):
            if 'previous_local_results' in json.loads(prompt):
                return self.response('answer','Scheduled.')
            times['request']=agent_local.now()
            args={'reason':'Check the pending job.'}
            if mode=='absolute':args.update(at=times['request']+12)
            else:args.update(after_seconds=2)
            turn=agent_models.native_turn('',dict(id='followup',name='schedule_reminder',arguments=args),kw['functions'])
            waiter.start();assert acquired.wait(3)
            return turn,(30,8)
        self.provider.side_effect=model
        try:
            result=self.a.run(goal=goal)
        finally:
            if waiter.ident is not None:
                waiter.join()
        self.assertEqual(result['state'],'completed')
        item,=self.pending()
        times['due']=item['at']
        times['now']=agent_local.now()
        print(mode,hold,times,flush=True)
        cold=Agent(self.path)
        self.assertEqual(cold.run(goal=goal),result)
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.pending(),[item])
        if mode=='absolute':self.assertEqual(item['at'],times['request']+12)
        else:
            self.assertGreaterEqual(item['at'],times['released']+2)
            self.assertLessEqual(item['at'],times['now']+2)
    def test_absolute_delayed_writer(self):self._timer_writer_check('absolute',3.1)
    def test_relative_delayed_writer(self):self._timer_writer_check('relative',3.1)
    def test_relative_no_delay(self):self._timer_writer_check('relative',0)


class BoardTimer(TestCase):
    def check(self,team,delay):
        from types import SimpleNamespace
        from studio import agent_inference as ai, agent_initiative as initiative
        from tests import test_peer_tasks as board
        from tests.borrowed_fixture import setup_fixture
        from tests.native_work_fixture import actual_functions

        t=setup_fixture(self,board.Tasks())
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        a=t.bob.agent
        route="llama:test"
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=route,private=True)
        a.prefer(route)
        a.continuation(dict(route=route,effort="low",steps=5,budget_micros=0))
        initiative.volunteer(a,operation="participate",objective=board.placement.GOAL,
                             focus="Check the build",calls=8,transport=t.p.exchange)
        t.act(t.ada,"offer",t.bob)
        offered=1800000000
        ticks=[0]
        clock=SimpleNamespace(monotonic_ns=lambda:ticks[0]*10**9,time=lambda:offered+ticks[0])
        snapshot=initiative._snapshot
        delayed=[]
        def read(*args,**kwargs):
            result=snapshot(*args,**kwargs)
            if not delayed:
                delayed.append(True)
                ticks[0]+=delay
            return result
        turns=[]
        def model(route,prompt,**kw):
            turns.append(json.loads(prompt))
            if len(turns)>1:
                return agent_models.NativeTurn("The follow-up check is complete."),(22,31)
            self.assertEqual(ticks[0],delay)
            self.assertEqual(bool(turns[0].get("team_only")),team)
            tools=actual_functions(kw)
            self.assertIn("board_action",tools)
            self.assertIn("schedule_reminder",tools)
            self.assertIn(f"offer {offered}",next(x["description"] for x in kw["functions"] if x["name"]=="schedule_reminder"))
            ticks[0]+=2
            calls=[dict(id="relative",name="schedule_reminder",arguments=dict(after_seconds=3,reason="Relative")),
                   dict(id="fixed",name="schedule_reminder",arguments=dict(at=offered+40,reason="Fixed"))]
            return agent_models.native_turn("I will revisit the evidence later.",calls,kw["functions"]),(22,31)
        with patch.object(agent_local,"now",side_effect=clock.time),patch.object(ai,"time",clock),patch.object(initiative,"_snapshot",side_effect=read),patch.object(agent_models,"complete",side_effect=model):
            self.assertEqual(initiative.idle(Agent(a.path),t.p.exchange),"ready")
            self.assertEqual(ticks[0],delay+2)
            with a.store() as db:
                timers=agent_reminders.pending(db)
                receipt=db.execute("SELECT ended,elapsed_ms,proposed FROM agent_model_runs ORDER BY rowid LIMIT 1").fetchone()
                self.assertEqual((receipt["ended"],receipt["elapsed_ms"]),(offered+2,2000))
                effects=json.loads(receipt["proposed"])["own_effects"]
            cold=Agent(a.path)
            early=cold.run()
            self.assertEqual([x["at"]-offered for x in timers],[delay+5,40])
            self.assertEqual([x["at"]-offered for x in effects],[delay+2]*2)
            self.assertEqual(early["state"],"idle")
            self.assertEqual(len(turns),1)
            ticks[0]=delay+5
            result=cold.run()
            self.assertEqual(result["goal"],timers[0]["id"])
            self.assertEqual(result["state"],"completed")
            self.assertEqual(len(turns),2)
            self.assertEqual(Agent(a.path).run()["state"],"idle")
            self.assertEqual(len(turns),2)
            with a.store() as db:
                self.assertEqual(agent_reminders.pending(db),timers[1:])

    def test_public_delay(self): self.check(False,5)
    def test_team_delay(self): self.check(True,5)
    def test_public_no_delay(self): self.check(False,0)
    def test_team_no_delay(self): self.check(True,0)

