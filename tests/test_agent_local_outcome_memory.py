"""Independent cold turns see actual private outcomes after the original action settles."""
from tests.local_result_fixture import local_status
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail, agent_call_memory, agent_inference, agent_iterative, agent_local
from studio import agent_messages, agent_models, agent_observation_turn as attention, agent_recall, agent_reminders
from studio.agent import Agent
from tests import test_agent_owner_unified as owner, test_meet_local_recall as meet
from tests.borrowed_fixture import setup_fixture


PREAMBLE="Draft JUNO-8612: I expect both requests to succeed."
REJECTED="Rejected argument MORSE-5126"
ANSWER="The library opens at nine."


class LocalOutcomeMemory(TestCase):
    def mixed(self,route,prompt,**kw):
        task=json.loads(prompt)
        if results:=local_status(task.get("previous_local_results")):
            self.assertEqual(results,dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
            self.assertIn(PREAMBLE,prompt)
            self.assertNotIn(REJECTED,prompt)
            return agent_models.NativeTurn(ANSWER if not results["schedule_reminder"]["ok"] else "Saved."),(30,8)
        timer=dict(id="timer",name="schedule_reminder",arguments=dict(reason=REJECTED))
        note=dict(id="note",name="write_notepad",arguments=dict(text="Check the reading list."))
        return agent_models.native_turn(PREAMBLE,(timer,note),kw["functions"]),(30,8)

    def check(self,rows,source,*,saved=True):
        self.assertNotIn(REJECTED,json.dumps(rows))
        effects=[r for r in rows if r.get("source_kind")=="tool_result"]
        self.assertCountEqual([(r["tool"],r["ok"]) for r in effects],
                              [("schedule_reminder",False),("write_notepad",saved)])
        for row in effects:
            if not row["ok"]:
                self.assertEqual(json.loads(row["text"].splitlines()[-1]),dict(ok=False))
            self.assertEqual((row["source"],row["source_context"],row["audience"]),
                             ("work",source,"agent_private"))
        return {r["tool"]:r["id"] for r in effects}

    def lookup(self,cold,source):
        rows=[row for name in ("schedule_reminder","write_notepad")
              for row in cold.history(name)["personal"]["items"] if row.get("tool")==name]
        ids=self.check(rows,source)
        selector=dict(query="",cursor="",open=list(ids.values()))
        with cold.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            page,pin=agent_recall.capture_page(db,cold,selector)
            self.assertEqual(self.check(page["items"],source),ids)
            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),page)
            self.assertNotIn(REJECTED,json.dumps(agent_inference.export_state(db,cold.actor)))
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE instr(proposed,?)",(REJECTED,)).fetchone())
        return ids,selector

    def test_work_checkpoint_and_later_meet(self):
        f=setup_fixture(self,meet.Recall())
        a=f.agent
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=owner.ROUTE,private=True,calls=2,payer="own")
        a.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        commit=agent_iterative.Iterative._commit
        def before(worker,step,*args,**kw):
            if model.call_count>1:
                return commit(worker,step,*args,**kw)
            cold=Agent(a.path)
            with cold.store() as db:
                status=local_status(agent_inference.receipt(db,cold.actor,step.key)["local_results"])
                self.assertEqual(status,{"schedule_reminder":dict(ok=False)})
            self.assertFalse(cold.history("write_notepad")["personal"]["items"])
            return commit(worker,step,*args,**kw)
        with patch.object(agent_iterative.Iterative,"_commit",before),patch.object(
                agent_models,"complete",side_effect=self.mixed) as model:
            goal=a.goal("Check the opening time")
            result=a.run(goal=goal)
            self.assertEqual(result.get("text"),ANSWER,result)
            self.assertEqual(Agent(a.path).run(goal=goal),result)
            self.assertEqual(model.call_count,2)
        cold=Agent(a.path)
        ids,selector=self.lookup(cold,"work")
        grant=replace(f.grant,_agent=cold,_parent=cold)
        seen=agent_call_memory.ContextPins()
        self.assertTrue(grant.live_context(seen=seen))
        self.assertEqual(self.check(seen.bodies,"work"),ids)
        recalled=grant.local_recall(json.dumps(selector))
        self.assertEqual(self.check(recalled["result"]["items"],"work"),ids)
        self.assertTrue(grant.context_access(["work"],pins=recalled["pins"]))
        cold.memory(enabled=False)
        self.assertFalse(grant.context_access(["work"],pins=recalled["pins"]))

    def test_accepted_work_reads_private_preamble_and_result_before_choosing_its_answer(self):
        from tests.test_agent_work_authoring import WorkAuthoring
        f=setup_fixture(self,WorkAuthoring())
        f.a.memory(enabled=True)
        f.assign("Check the calendar.")
        def choose(route,prompt,**kw):
            if f.model.call_count==1:
                return self.mixed(route,prompt,**kw)
            results=local_status(json.loads(prompt)["previous_local_results"])
            return agent_models.NativeTurn(ANSWER if results["write_notepad"]["ok"] else "Nothing saved."),(30,8)
        f.model.side_effect=choose
        self.assertEqual(f.advance()["state"],"ready")
        self.assertEqual(f.advance()["decision"],"work-retained")
        self.assertIn(PREAMBLE,f.model.call_args.args[1])
        self.assertEqual(f.model.call_count,2)
        f.worker.assert_not_called()
        f.runner.assert_not_called()
        items=Agent(f.path).history("JUNO-8612")["personal"]["items"]
        draft,=[row for row in items if PREAMBLE in row["text"]]
        self.assertEqual((draft["source_kind"],draft["audience"]),("authored_text","agent_private"))

    def direct(self):
        f=setup_fixture(self,owner.OwnerUnified())
        # The fixture's 24 older messages must precede the new actions.
        self.enterContext(patch.object(agent_local,"now",return_value=f.msg["observation"]["at"]+60))
        f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        return f

    def test_owner_app_continuation_uses_signed_source(self):
        from studio import agent_app_tools, agent_app_turn
        menu=agent_app_tools.offer("Choose a read.",{"inspect:1":dict(action="open")})
        with patch.object(agent_app_turn.Turn,"_find",return_value=(dict(choices=["inspect:1"]),menu)):
            self.check_owner_continuation("apps")

    def test_owner_resource_continuation_uses_signed_source(self):
        from studio import agent_shared
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        with patch.object(agent_shared,"menu",return_value=[entry]):
            self.check_owner_continuation("resources")

    def check_owner_continuation(self,action):
        f=self.direct()
        f.begin_tool(action)
        f.model.side_effect=self.mixed
        infer=agent_inference.infer
        def replay(db,actor,prompt,**kw):
            result=infer(db,actor,prompt,**kw)
            self.assertEqual(infer(db,actor,prompt,**kw),result)
            for other in ("work","group"):
                with self.assertRaisesRegex(ValueError,"different inference"):
                    infer(db,actor,prompt,**dict(kw,local_effect_source=other))
            return result
        with patch.object(agent_inference,"infer",side_effect=replay):
            self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,**{action:True}),"ready")
            self.assertFalse(f.delivered)
            state=agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,**{action:True})
        self.assertEqual(state,"completed")
        self.assertEqual([m["text"] for m in f.delivered],[ANSWER])
        self.assertEqual(f.model.call_count,3)
        self.assertNotIn(PREAMBLE,str(f.requests))
        self.lookup(Agent(f.agent.path),"direct")

    def test_signed_direct_reply_then_unrelated_work_after_source_discard(self):
        f=self.direct()
        f.hide_anchor=True
        self.assertEqual(agent_messages.catch_up(f.agent,f.send),"caught_up")
        f.model.side_effect=self.mixed
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),"ready")
        self.assertFalse(f.delivered)
        self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"completed")
        self.assertNotIn(PREAMBLE,str(f.requests))
        self.assertEqual([m["text"] for m in f.delivered],[ANSWER])
        source=attention.qualify("studio_chat",f.msg["id"],f.scope,{})
        f.agent.consume_observations([source],retain=False)
        cold=Agent(f.agent.path)
        ids,_=self.lookup(cold,"direct")
        f.model.side_effect=lambda *_a,**_kw:(agent_models.NativeTurn("Unrelated answer."),(30,8))
        self.assertEqual(cold.run(goal=cold.goal("Check the weather"))["state"],"completed")
        self.assertEqual(f.model.call_count,3)
        prompt=f.model.call_args.args[1]
        self.assertNotIn(f.question,prompt)
        self.assertNotIn(PREAMBLE,prompt)
        recent=json.loads(prompt)["your_memory"]["recent_observations"]
        self.assertEqual(self.check(recent,"direct"),ids)

    def test_signed_direct_reader_sees_both_failures_without_a_committed_sibling(self):
        f=self.direct()
        def reject(route,prompt,**kw):
            if results:=local_status(json.loads(prompt).get("previous_local_results")):
                self.assertEqual(results,dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=False)))
                self.assertIn(PREAMBLE,prompt)
                return agent_models.NativeTurn(ANSWER),(30,8)
            timer=dict(id="later",name="schedule_reminder",arguments=dict(at=1,reason=REJECTED))
            note=dict(id="pad",name="write_notepad",arguments=dict(text=False))
            return agent_models.native_turn(PREAMBLE,(timer,note),kw["functions"]),(30,8)
        f.model.side_effect=reject
        result=f.agent.run(goal=f.agent.goal("Check library hours"))
        self.assertEqual(result["text"],ANSWER)
        cold=Agent(f.agent.path)
        f.hide_anchor=True
        f.model.side_effect=lambda *_a,**_kw:(agent_models.NativeTurn("Independent reply."),(30,8))
        self.assertEqual(agent_arrival_mail.idle(cold,f.send,mail_tools=True),"completed")
        self.assertEqual([m["text"] for m in f.delivered],["Independent reply."])
        self.assertEqual(f.model.call_count,3)
        prompt=f.model.call_args.args[1]
        self.assertNotIn(REJECTED,prompt)
        recent=json.loads(prompt)["your_memory"]["recent_observations"]
        self.check(recent,"work",saved=False)

    def test_group_preamble_and_local_effects_survive_only_on_original_worker_after_lost_ack(self):
        from studio import cloud_usage
        from tests.test_agent_mail_memory_accounting import LocalHistoryAccounting
        f=setup_fixture(self,LocalHistoryAccounting())
        f.ask(mode="lost-after")
        f.a.continuation(dict(route=f.route,effort="low",steps=4,budget_micros=30000))
        def model(route,prompt,**kw):
            task=json.loads(prompt)
            if provider.call_count==1:
                turn,_=self.mixed(route,prompt,**kw)
            else:
                self.assertIn(PREAMBLE,prompt)
                self.assertEqual(local_status(task["previous_local_results"]),
                                 dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
                turn=agent_models.NativeTurn("Checked.")
            return turn,cloud_usage.Usage((8,2),{},cost_micros=10)
        with patch.object(agent_models,"complete",side_effect=model) as provider:
            self.assertEqual(f.wake(),"ready")
            self.assertFalse(f.delivered)
            with self.assertRaises(TimeoutError):
                f.wake()
            self.assertEqual(f.wake(),"idle")
            self.assertEqual((provider.call_count,len(f.delivered),f.requests.count("deliver")),(2,1,1))
        cold=Agent(f.a.path)
        self.lookup(cold,"group")
        with cold.store() as db:
            original,=db.execute("SELECT request_id FROM agent_model_runs WHERE text=?",(PREAMBLE,)).fetchone()
            own=agent_recall.exact_record(db,"model:"+original,cold,current_work=True)
            self.assertEqual((own["source_kind"],own["audience"]),("authored_text","agent_private"))
            self.assertIn(PREAMBLE,own["text"])
        path=f.root/"export"
        cold.export(path)
        raw=path.read_text()
        for marker in (PREAMBLE,REJECTED,"own_requests","own_effects"):
            self.assertNotIn(marker,raw)
        restored=Agent.restore(f.root/"restored",path)
        with restored.store(write=True) as db:
            f.grant(db,restored.actor,f.route)
        self.assertEqual(f.stats(restored),f.stats(cold))

    def test_terminal_preamble_belongs_only_to_the_private_receipt(self):
        f=self.direct()
        goal=f.agent.goal("Check the library",loop=dict(route=owner.ROUTE,effort="low",steps=1,budget_micros=0))
        f.model.side_effect=self.mixed
        expected=dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True))
        key=agent_local.decision_key(f.agent.identity,goal)
        for worker in (f.agent,Agent(f.agent.path)):
            result=worker.run(goal=goal)
            self.assertEqual(result["state"],"failed")
            self.assertEqual(result["request_id"],key)
            self.assertEqual(local_status(result["local_results"]),expected)
            self.assertNotIn(PREAMBLE,str(result))
        f.model.assert_called_once()
        with f.agent.store() as db:
            row=db.execute("SELECT text FROM agent_model_runs WHERE request_id=?",(key,)).fetchone()
            self.assertEqual(row[0],PREAMBLE)
            self.assertEqual(agent_inference.receipt(db,f.agent.actor,key)["text"],"")
            self.assertNotIn(PREAMBLE,str(agent_inference.export_state(db,f.agent.actor)))
