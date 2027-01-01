"""Signed provider-free autonomy trajectories. Scripted choices test mechanics, not intelligence."""
from tests.local_result_fixture import local_status
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Event
from unittest import TestCase

from studio import agent_context, agent_local, agent_messages, agent_models, agent_observation_turn, agent_reminders, agent_recall
from studio.agent import Agent
from tests import test_agent_meet_natural_turn as natural
from tests.native_work_fixture import actual_functions

TASK = "Finish the urgent release measurement"
PROGRESS = "Baseline 41 measured. One final comparison remains."


def call(name, args, key):
    return dict(id=key,name=name,arguments=args)


def answer(text, *calls):
    return agent_models.NativeTurn(text,tuple(calls) if calls else None),(30,8)


class AutonomyScenarios(TestCase):
    setUp = natural.NaturalMeetChoice.setUp
    step = natural.NaturalMeetChoice.step

    def approve(self, event_wake=False):
        self.agent.continuation(dict(route=natural.ROUTE,effort="low",steps=10,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=event_wake))

    def counts(self):
        f=self.fixture
        actual=[p["data"] for p in f.f.team.sent if p["action"]=="apps" and p["data"].get("action")=="call"
                and p["data"].get("tool")=="attend"]
        with f.db() as db:
            return actual,db.execute("SELECT count(*) FROM org_calls").fetchone()[0]

    def invite(self, **changes):
        f=self.fixture
        upcoming=replace(f.invite,start=f.f.now+20,end=f.f.now+900,**changes)
        f.f.now=upcoming.start
        self.assertFalse(f.sync({f.actor:upcoming}))
        rows=[r for r in f.observations() if r["coordination"]["type"]=="meet.started"]
        self.assertTrue(rows)
        ref=rows[-1]["coordination"]["object"].removeprefix("meet:")
        self.assertEqual(agent_messages.catch_up(self.agent,f.f.team.exchange),"caught_up")
        self.assertEqual(f.call("my_visit")["meet"]["reference"],ref)
        return upcoming,ref

    def preserve(self, goal, *, note=False):
        def first(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(packet["objective"],TASK)
            functions=actual_functions(kw)
            self.assertIn("reconsider",functions["work_tool"]["properties"]["choice"]["enum"])
            calls=[call("work_tool",dict(choice="reconsider",text=PROGRESS,next="keep"),"progress")]
            if note:
                self.assertIn("write_notepad",functions)
                calls.append(call("write_notepad",dict(text=PROGRESS),"note"))
            return answer("Work is underway.",*calls)
        self.assertEqual(self.step(goal,first)["state"],"ready")

    def context(self, prompt, kw, ref=None):
        packet=json.loads(prompt)
        self.assertIn(agent_context.SELF_GUIDANCE,kw["instructions"])
        self.assertIn('"status":"working"',kw["instructions"])
        if ref:
            self.assertIn(ref,str(list(natural.labelled(packet,"meet.started"))))
        functions=actual_functions(kw)
        self.assertIn("schedule_reminder",functions)
        with self.agent.store() as db:
            self.assertEqual("cancel_reminder" in functions,bool(agent_reminders.pending(db)))
        return packet,functions

    def attend(self, packet, functions, ref, *, intent):
        if "local_observations" in packet:
            choice="studio:meet"
            self.assertIn(choice,functions["studio_action"]["properties"]["choice"]["enum"])
            return call("studio_action",dict(choice=choice,input=dict(reference=ref,intent=intent)),"attendance")
        choice,=[k for k,v in packet["methods"].items() if v["name"]=="attend"]
        self.assertIn(choice,functions["work_tool"]["properties"]["choice"]["enum"])
        return call("work_tool",dict(choice=choice,text=dict(reference=ref,intent=intent),next="keep"),"attendance")

    def history(self, ids):
        cold=Agent(self.agent.path)
        with cold.store() as db:
            return agent_recall.model_page(db,cold,dict(query="",cursor="",open=ids))["items"]

    def test_nearly_finished_critical_work_can_defer_and_join_voluntarily_by_timer(self):
        self.approve()
        f=self.fixture
        task=self.agent.goal(TASK)
        self.preserve(task)
        upcoming,ref=self.invite()
        due=agent_local.now()+30
        reason="Recheck the still-current Meet "+ref+" after release measurement"
        explanation="The last comparison passed; I finished the release measurement."
        def defer(route,prompt,**kw):
            packet,_=self.context(prompt,kw,ref)
            self.assertEqual(packet["previous_decision"]["note"],PROGRESS)
            return answer("I will check back.",call("schedule_reminder",dict(at=due,reason=reason),"timer"))
        self.assertEqual(self.step(task,defer)["state"],"ready")
        def finish(route,prompt,**kw):
            self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
            return answer(explanation)
        self.assertEqual(self.step(task,finish)["text"],explanation)
        self.assertEqual(self.counts(),([],0))
        self.assertEqual(f.call("my_visit")["meet"]["state"],"offered")
        with self.agent.store() as db:
            reminder,=agent_reminders.pending(db)
        self.assertEqual((reminder["at"],reminder["reason"]),(due,reason))
        before=self.model.call_count
        self.assertEqual(self.step(reminder["id"])["retry_at"],due)
        self.assertEqual(self.model.call_count,before)
        f.f.now+=31
        def later(route,prompt,**kw):
            packet,functions=self.context(prompt,kw,ref)
            self.assertEqual(packet["objective"],reason)
            return answer("The meeting is still current. I will join.",self.attend(packet,functions,ref,intent="join"))
        self.assertEqual(self.step(reminder["id"],later)["state"],"ready")
        self.assertEqual(self.step(reminder["id"])["state"],"ready")
        self.assertEqual([x["arguments"] for x in self.counts()[0]],[dict(reference=ref,intent="join")])
        self.assertIn(f.actor,f.sync({f.actor:upcoming}))
        self.assertEqual(self.counts()[1],0)  # intent is not attendance
        self.assertEqual(self.step(reminder["id"],lambda *a,**k:answer("I requested admission; no call is confirmed."))["state"],"completed")
        items=self.history([task,reminder["id"]])
        self.assertIn(explanation,str(items))
        self.assertIn(reason,str(items))
        self.assertIn(str(due),str(items))
        self.assertIn("I requested admission; no call is confirmed.",str(items))

    def test_higher_priority_meeting_can_interrupt_then_leave_and_resume(self):
        from tests.test_app_meet_worker import admit
        self.approve()
        f=self.fixture
        task=self.agent.goal(TASK)
        self.preserve(task)
        upcoming,ref=self.invite()
        def join(route,prompt,**kw):
            packet,functions=self.context(prompt,kw,ref)
            self.assertEqual(packet["previous_decision"]["note"],PROGRESS)
            return answer("A colleague needs the measurement now; pause the final comparison and join.",
                          self.attend(packet,functions,ref,intent="join"))
        selected=self.step(task,join)
        self.assertEqual((selected["state"],selected.get("next")),("ready","tool"),selected)
        calls=self.model.call_count
        settled=self.step(task)
        self.assertEqual((settled["state"],settled.get("next")),("ready","model"),settled)
        self.assertEqual(self.model.call_count,calls)
        ready=f.sync({f.actor:upcoming})[f.actor]
        admit(f.f.service,ready)
        self.assertEqual(self.counts()[1],1)
        # Admission changes the current signed occurrence revision. Discover
        # the current reference through the ordinary agent's own native read,
        # not a privileged fixture query or the earlier Join reference.
        def inspect_visit(route,prompt,**kw):
            packet,functions=self.context(prompt,kw)
            self.assertEqual(packet["objective"],TASK)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="my_visit"]
            self.assertIn(key,functions["work_tool"]["properties"]["choice"]["enum"])
            return answer("Check my current visit before choosing how to resume.",
                          call("work_tool",dict(choice=key,text="",next="keep"),"visit"))
        def boundary(decision=None,*,next_kind):
            before=self.model.call_count
            result=self.step(task,decision)
            self.assertEqual((result["state"],result.get("next")),("ready",next_kind),result)
            self.assertEqual(self.model.call_count,before+int(decision is not None))
        before_reads=sum(p["action"]=="apps" and p["data"].get("action")=="call" and
                         p["data"].get("tool")=="my_visit" for p in f.f.team.sent)
        boundary(inspect_visit,next_kind="tool")
        boundary(next_kind="model")
        chosen=[]
        def leave(route,prompt,**kw):
            packet,functions=self.context(prompt,kw)
            self.assertEqual(packet["objective"],TASK)
            observed,=[item["result"]["data"]["meet"] for item in packet["studio_observations"]
                       if item["kind"]=="meet_visit"]
            current=observed["reference"]
            self.assertNotEqual(current,ref)  # actual changed reference after admission
            self.assertIn("leave",observed["actions"])
            chosen.append(current)
            return answer("The colleague has the measurement; return to the remaining comparison.",
                          self.attend(packet,functions,current,intent="leave"))
        boundary(leave,next_kind="tool")
        boundary(next_kind="model")
        self.assertEqual(len(chosen),1)
        reads=[p["data"] for p in f.f.team.sent if p["action"]=="apps" and
               p["data"].get("action")=="call" and p["data"].get("tool")=="my_visit"]
        self.assertEqual(len(reads),before_reads+1)
        self.assertEqual([x["arguments"] for x in self.counts()[0]],
                         [dict(reference=ref,intent="join"),dict(reference=chosen[0],intent="leave")])
        before=self.model.call_count
        final=self.step(task,lambda *a,**k:answer("The final comparison passed. Release measurement complete."))
        self.assertEqual(final["state"],"completed",final)
        self.assertEqual(self.model.call_count,before+1)
        with self.agent.store() as db:
            self.assertIn(PROGRESS,str([r[0] for r in db.execute("SELECT value FROM checkpoints WHERE goal=?",(task,))]))
        self.assertIn(final["text"],str(self.history([task])))

    def test_surprise_replacement_cancels_old_timer_and_actor_stays_out(self):
        self.approve()
        f=self.fixture
        task=self.agent.goal(TASK)
        self.preserve(task)
        _,old=self.invite()
        due=agent_local.now()+120
        def delay(route,prompt,**kw):
            packet,_=self.context(prompt,kw,old)
            return answer("I will keep working and check later.",
                call("work_tool",dict(choice="reconsider",text="An unexpected dependency needs a new comparison.",next="keep"),"new-work"),
                call("schedule_reminder",dict(at=due,reason="Check the original invitation "+old),"timer"))
        self.assertEqual(self.step(task,delay)["state"],"ready")
        with self.agent.store() as db:
            timer,=agent_reminders.pending(db)
        self.assertFalse(f.sync({}))
        _,replacement=self.invite(room="new-synthetic-room",link="https://meet.google.com/xyz-uvwx-rst")
        self.assertNotEqual(replacement,old)
        def adapt(route,prompt,**kw):
            packet,functions=self.context(prompt,kw,replacement)
            self.assertEqual(packet["objective"],TASK)
            self.assertIn(timer["id"],next(t["description"] for t in kw["functions"] if t["name"]=="cancel_reminder"))
            return answer("The original meeting was replaced. I can solve the dependency without interrupting this work.",
                self.attend(packet,functions,replacement,intent="leave"),
                call("cancel_reminder",dict(id=timer["id"]),"cancel"))
        self.assertEqual(self.step(task,adapt)["state"],"ready")
        self.assertEqual(self.step(task)["state"],"ready")
        self.assertEqual(self.step(task,lambda *a,**k:answer("The alternate comparison resolves the dependency."))["state"],"completed")
        self.assertEqual([x["arguments"] for x in self.counts()[0]],[dict(reference=replacement,intent="leave")])
        self.assertEqual(self.counts()[1],0)
        self.assertEqual(f.call("my_visit")["meet"]["state"],"staying out")
        f.f.now+=121
        before=self.model.call_count
        with self.agent.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(timer["id"],)).fetchone()[0],"failed")
        self.assertEqual(self.model.call_count,before)

    def test_independent_event_attention_sees_actual_other_running_goal_without_auto_join(self):
        self.approve(event_wake=True)
        f=self.fixture
        task=self.agent.goal(TASK)
        entered,release=Event(),Event()
        chosen=[]
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            if packet["objective"]==TASK:
                entered.set()
                if not release.wait(30):
                    raise AssertionError("Current work did not get released.")
                return answer("Urgent release measurement completed.")
            if "previous_local_results" in packet:
                self.assertEqual(local_status(packet["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
                return answer("I will check back after the urgent work.")
            self.assertIn(TASK,kw["instructions"])  # actual other running lease
            self.context(prompt,kw,chosen[0])
            self.assertIn("studio_action",actual_functions(kw))
            return answer("The meeting can wait while other current work finishes.",
                call("schedule_reminder",dict(at=agent_local.now()+60,reason="Review meeting after urgent work"),"timer"))
        self.model.side_effect=model
        with ThreadPoolExecutor(max_workers=1) as worker:
            running=worker.submit(lambda:Agent(self.agent.path).run(goal=task,steps=1))
            try:
                self.assertTrue(entered.wait(15))
                _,ref=self.invite()
                chosen.append(ref)
                self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
                with self.agent.store() as db:
                    self.assertEqual(agent_context.self_status(db,self.agent.actor,agent_local.now())["active_objectives"],[{"text":TASK}])
                self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
                self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
                self.assertEqual(self.counts(),([],0))
            finally:
                release.set()
            result=running.result(timeout=15)
        self.assertEqual(result["state"],"completed")
        with self.agent.store() as db:
            self.assertEqual(len(agent_reminders.pending(db)),1)
        self.assertEqual(f.call("my_visit")["meet"]["state"],"offered")

    def test_optional_working_note_survives_meeting_interruption(self):
        self.approve()
        f=self.fixture
        task=self.agent.goal(TASK)
        self.preserve(task,note=True)
        upcoming,ref=self.invite()
        def join(route,prompt,**kw):
            packet,functions=self.context(prompt,kw,ref)
            return answer("Join for the requested status.",self.attend(packet,functions,ref,intent="join"))
        self.assertEqual(self.step(task,join)["state"],"ready")
        self.assertEqual(self.step(task)["state"],"ready")
        self.assertIn(f.actor,f.sync({f.actor:upcoming}))
        self.assertFalse(f.sync({}))  # external cancellation, no fabricated call
        def recover(route,prompt,**kw):
            self.assertIn("local_recall",actual_functions(kw))
            return answer("Reopen my working note.",call("local_recall",dict(query="",cursor="",open=["working-notepad"]),"open"))
        self.assertEqual(self.step(task,recover)["state"],"ready")
        def finish(route,prompt,**kw):
            self.assertIn(PROGRESS,prompt)
            return answer("I resumed the last comparison from my own note.")
        self.assertEqual(self.step(task,finish)["state"],"completed")
        self.assertIn(PROGRESS,str(self.history(["working-notepad"])))

    def test_signed_meet_actual_result_should_be_reopenable_as_local_tool_observation(self):
        self.approve()
        task=self.agent.goal("Check the current meeting")
        _,ref=self.invite()
        def join(route,prompt,**kw):
            packet,functions=self.context(prompt,kw,ref)
            return answer("I will request admission because the meeting is current.",
                          self.attend(packet,functions,ref,intent="join"))
        self.assertEqual(self.step(task,join)["state"],"ready")
        self.assertEqual(self.step(task)["state"],"ready")
        actual,=self.counts()[0]
        self.assertEqual(actual["arguments"],dict(reference=ref,intent="join"))
        with self.agent.store() as db:
            step,=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='iterate_tool'",(task,)).fetchone()
            exact=db.execute("SELECT value FROM agent_studio_turn WHERE goal=?",(task,)).fetchone()
            self.assertIn(actual["request_id"],exact[0])
        ident=agent_recall.work_observation_id(task,step)
        item,=self.history([ident])
        self.assertEqual(item["source_kind"],"tool_result")
        self.assertEqual(item["audience"],"agent_private")
        self.assertIn("Admission is pending",item["text"])
