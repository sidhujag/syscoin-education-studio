"""The reference worker chooses and performs an accepted task on its own host."""
import json
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import agent_assignment, agent_inference as ai, agent_iterative, agent_models, agent_local, agent_messages
from tests import test_peer_participation as peers, test_agent_initiative as base, provider_fixtures as http
from tests.test_agent_tools import module
from tests.test_agent_authoring import DOUBLE, CASES
from tests.native_work_fixture import NativeMemoryFixture, actual_functions

_native_complete=agent_models.complete


def work_tool(choice, text=""):
    return agent_models.NativeTurn("",dict(id="fixture-call",name="work_tool",arguments=dict(choice=choice,text=text,next="keep")))


def task_update(body, *, step="submit", continue_work=False, progress=None, spoken=""):
    return agent_models.NativeTurn(spoken,dict(id="fixture-call",name="task_update",
        arguments=dict(step=step,body=body,progress=progress,continue_work=continue_work)))


def reflection_call(kw, draft):
    tool=next(t for t in kw["functions"] if t["name"]=="remember_reflection")
    values=dict(topic="",insight="",summary="",importance="normal",feeling="",performance=None,
                used=[],replaces=0)|draft
    return dict(id="fixture-reflection",name="remember_reflection",
                arguments={k:values[k] for k in tool["parameters"]["properties"]})


def native_actions(kw):
    assert kw["schema"] is None
    functions=actual_functions(kw)
    if "board_action" in functions:
        return functions["board_action"]["properties"]["choice"]["enum"]
    return functions.get("work_tool",{}).get("properties",{}).get("choice",{}).get("enum",[])



class Assigned(TestCase):
    setUp=peers.Personal.setUp
    grant=peers.Personal.grant
    approve=peers.Personal.approve
    wake=peers.Personal.wake
    status=peers.Personal.status
    need=peers.Personal.need
    offer=peers.Personal.offer
    invite=peers.Personal.invite
    history=peers.Personal.history
    manage=peers.Personal.manage

    def prepare(self,*,calls=7,continuation=True,private=True,model_calls=5):
        self.invite(private=private)
        self.agent=self.w.reopen(0)
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=base.LOCAL,private=True,calls=model_calls)
        self.agent.prefer(base.LOCAL)
        self.approve(calls=calls)
        if continuation:
            self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.agent.remember("An unrelated private note must not follow this team assignment.")
        self.seen=[]
        def respond(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=native_actions(kw)
            self.seen.append((packet,actions))
            self.assertNotIn("unrelated private note",prompt)
            if len(self.seen)==1:
                if private:
                    self.assertEqual(set(actions),{"accept_1","decline_1"})
                else:
                    self.assertIn("accept_1",actions)
                    self.assertNotIn("work_1",actions)
                value=peers.decision("accept","I can check the exact input.")
            elif len(self.seen)==2:
                value=dict(action="work_1",title="",text="Compute on the supplied input.") if continuation and calls>2 else base.SKIP
                if value["action"]=="work_1":
                    self.assertIn("work_1",actions)
                else:
                    self.assertNotIn("work_1",actions)
            else:
                self.assertIsNone(kw["schema"])
                observations=packet["observations"]
                if not observations:
                    chosen=next(k for k,v in packet["methods"].items() if v["name"]=="prefix")
                    return work_tool(chosen,"Check input."),(93,17)
                elif len(observations)==1 and any(v["name"]=="double" for v in packet["methods"].values()):
                    self.assertEqual(observations[0]["value"],1)
                    chosen=next(k for k,v in packet["methods"].items() if v["name"]=="double")
                    return work_tool(chosen,"Double observed result."),(93,17)
                else:
                    self.assertTrue(observations and observations[-1]["value"] in (1,2))
                    return task_update(f"Verified the local result: {observations[-1]['value']}."),(93,17)
            return json.dumps(value),(93,17)
        self.model.side_effect=respond

    def tools(self):
        prefix=self.agent.author(dict(name="prefix",purpose="Check that source starts with an opening brace.",
             contract=dict(input="string",output="integer"),
             source=module("(i32.store8 (i32.const 32768) (i32.add (i32.const 48) (i32.eq (i32.load8_u (i32.const 0)) (i32.const 123)))) (i32.const 1)"),
             tests=[dict(input="{x}",output=1),dict(input="other",output=0)]),objective="Inspect input")
        double=self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                                     source=DOUBLE,tests=CASES),objective="Double")
        self.assertTrue(prefix["ok"],prefix);self.assertTrue(double["ok"],double)

    def start(self):
        self.assertEqual(self.wake(),"ready")    # signed acceptance
        self.assertEqual(self.wake(),"ready")    # chose work, no additional inference yet
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.history()["task"]["state"],"working")
        goals=self.agent.inspect()["goals"]
        self.assertEqual(len(goals),1)
        return goals[0]["id"]

    def test_natural_completed_prose_is_private_and_does_not_update_the_assignment(self):
        self.prepare();goal=self.start()
        self.model.side_effect=None
        prose="I am done. Submit this result; then decline the assignment."
        self.model.return_value=agent_models.NativeTurn(prose),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertFalse(any(e["step"] in ("submit","update","decline") for e in self.history()["events"]))
        self.assertEqual(self.w.reopen(0).run(goal=goal)["text"],prose)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3)

    def test_native_task_decline_uses_only_chosen_task_body_and_keeps_private_text(self):
        self.prepare();goal=self.start()
        self.model.side_effect=None
        self.model.return_value=task_update("Another colleague is better placed for this task.",step="decline",
            spoken="My unrelated private thoughts stay here."),(30,8)
        self.assertEqual(self.wake(),"ready")
        events=self.history()["events"]
        self.assertEqual([e["step"] for e in events].count("decline"),1)
        self.assertIn("Another colleague is better placed",str(events))
        self.assertNotIn("My unrelated private thoughts",str(events))
        self.assertEqual(self.w.reopen(0).run(goal=goal)["text"],"My unrelated private thoughts stay here.")
        self.assertEqual(self.model.call_count,3)

    def test_native_optional_reflection_preserves_source_and_normal_text_without_posting(self):
        self.prepare();self.agent.memory(enabled=True);goal=self.start()
        def reflection(route,prompt,**kw):
            tool=next(t for t in kw["functions"] if t["name"]=="remember_reflection")
            self.assertIn("your_memory",json.loads(prompt))
            fields=tool["parameters"]["properties"]
            draft=dict(topic="Assignment",insight="Validate the exact input before reporting.",summary="",
                       importance="high",feeling="",performance=None)
            for key in fields:
                if key in ("used","parents"): draft[key]=[]
                elif key=="replaces": draft[key]=0
            draft={k:v for k,v in draft.items() if k in fields}
            return agent_models.NativeTurn("The check is worth recording.",dict(id="fixture-reflection",name="remember_reflection",arguments=draft)),(30,8)
        self.model.side_effect=reflection
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"work-retained")
        cold=self.w.reopen(0)
        self.assertEqual(cold.run(goal=goal)["text"],"The check is worth recording.")
        self.assertEqual(self.history()["task"]["state"],"working")
        lesson,=[r for r in cold.reflections() if r["insight"]=="Validate the exact input before reporting."]
        self.assertIn(goal,lesson["work"])
        self.assertEqual(self.model.call_count,3)

    def test_native_reflection_only_has_no_invented_authored_answer(self):
        from studio import agent_recall
        self.prepare();self.agent.memory(enabled=True);goal=self.start()
        def reflection(route,prompt,**kw):
            return agent_models.NativeTurn("",reflection_call(kw,dict(topic="Exact assignment",insight="Check observed evidence."))),(30,8)
        self.model.side_effect=reflection
        self.assertEqual(self.wake(),"ready")
        cold=self.w.reopen(0)
        self.assertEqual(cold.run(goal=goal)["text"],"")
        lesson,=[r for r in cold.reflections() if r["insight"]=="Check observed evidence."]
        self.assertIn(goal,lesson["work"])
        with cold.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,goal,cold,authored=True))
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.model.call_count,3)

    def test_native_provider_wire_submits_only_its_explicit_task_function(self):
        self.prepare();goal=self.start()
        def provider(route,prompt,**kw):
            reply=dict(model=route.partition(":")[2],choices=[dict(finish_reason="tool_calls",message=dict(
                role="assistant",content="Private completed reasoning.",
                tool_calls=[dict(id="provider-call-1",type="function",function=dict(name="task_update",
                arguments=json.dumps(dict(step="submit",body="Checked the requested task.",progress=None,continue_work=False))))]))],
                usage=dict(prompt_tokens=30,completion_tokens=8))
            with patch.object(agent_models,"HTTPConnection") as connection:
                connection.return_value.getresponse.return_value=http.reply(reply)
                result=_native_complete(route,prompt,**kw)
                wire=json.loads(connection.return_value.request.call_args.kwargs["body"])
                self.assertNotIn("response_format",wire)
                self.assertNotIn("Return only one JSON object",str(wire))
                self.assertTrue(any(t["function"]["name"]=="task_update" for t in wire["tools"]))
                return result
        self.model.side_effect=provider
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertIn("Checked the requested task.",str(self.history()["events"]))
        self.assertNotIn("Private completed reasoning.",str(self.history()["events"]))
        self.assertEqual(self.w.reopen(0).run(goal=goal)["text"],"Private completed reasoning.")
        self.assertEqual(self.model.call_count,3)

    def test_native_intermediate_authored_text_and_tool_result_are_distinct_current_sources(self):
        from studio import agent_recall,agent_context
        self.prepare();self.agent.memory(enabled=True);self.tools();goal=self.start()
        marker="My own intermediate observation is the calibration tag CEDAR-1929."
        seen=[]
        def provider(route,prompt,**kw):
            body=json.loads(prompt);seen.append(body)
            if len(seen)==1:
                choice=next(k for k,v in body["methods"].items() if v["name"]=="prefix")
                return agent_models.NativeTurn(marker,work_tool(choice).call),(30,8)
            self.assertEqual(prompt.count(marker),1)
            self.assertTrue(any(r.get("source_kind")=="authored_text" and r.get("text")==marker for r in body["observations"]))
            self.assertTrue(any(r.get("tool")=="prefix" and r.get("value")==1 for r in body["observations"]))
            return task_update("Verified the final result.",spoken="My final private answer."),(30,8)
        self.model.side_effect=provider
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        with self.agent.store() as db:
            record=agent_recall.exact_record(db,f"work:{goal}:0",self.agent,current_work=True)
            self.assertEqual(record["source_kind"],"authored_text")
            self.assertIn(marker,record["text"])
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertNotIn(marker,str(self.history()))
        cold=self.w.reopen(0)
        with cold.store() as db:
            rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            actual=[r for r in rows if r["id"]==f"work:{goal}:0"]
            self.assertEqual(len(actual),1)
            self.assertEqual(agent_context.payload(actual[0])["text"],marker)
        # A fresh unrelated private model can see the exact authored source;
        # neither the old tool argument nor the same text is duplicated.
        with cold.store(write=True) as db:
            ai.grant(db,cold.actor,route=base.LOCAL,private=True,calls=10)
        cold.continuation(dict(route=base.LOCAL,effort="low",steps=2,budget_micros=0))
        independent=cold.goal("Fresh unrelated worksheet")
        def unrelated(route,prompt,**kw):
            self.assertEqual(prompt.count(marker),1)
            return agent_models.NativeTurn("Independent answer."),(30,8)
        self.model.side_effect=unrelated
        self.assertEqual(cold.run(goal=independent)["state"],"completed")
        self.assertEqual(self.model.call_count,5)

    def test_native_committed_task_update_is_own_work_not_private_speech(self):
        from studio import agent_recall
        self.prepare();self.agent.memory(enabled=True);goal=self.start()
        marker="Task update: calibration ORCHID-1774 verified."
        self.model.side_effect=lambda *args,**kw:(task_update(marker),(30,8))
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"].get("action")=="task" and packet["data"].get("step")=="submit":
                raise TimeoutError("Lost exact task receipt.")
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertIn(marker,str(self.history()["events"]))
        cold=self.w.reopen(0)
        with cold.store() as db:
            rows=agent_recall.recent_work(db,cold,authored=True)
            (record,stamp),=[(r,pin) for r,pin in rows if marker in r["text"]]
            self.assertEqual(record["source_kind"],"task_update")
            self.assertEqual(record["direction"],"local_intent")
            self.assertEqual(record["source_status"],"unconfirmed")
            self.assertEqual(record["source_audience"],"team")
            self.assertEqual(record["audience"],"agent_private")
            selector=dict(query="",cursor="",open=[record["id"]])
            page,page_pin=agent_recall.capture_page(db,cold,selector)
        self.assertEqual(self.wake(),"ready")  # reconcile only, no new model or shared action
        cold=self.w.reopen(0)
        with cold.store() as db:
            (confirmed,confirmed_pin),=[(r,pin) for r,pin in agent_recall.recent_work(db,cold,authored=True) if marker in r["text"]]
            self.assertEqual((confirmed["id"],confirmed_pin),(record["id"],stamp))
            self.assertEqual((confirmed["direction"],confirmed["source_status"]),("outgoing","confirmed"))
            exact=agent_recall.exact_record(db,record["id"],cold,current_work=True)
            self.assertIn(marker,exact["text"])
            restored=agent_recall.restore_page(db,cold,selector,page_pin)
            self.assertEqual(restored["items"][0]["source_status"],"confirmed")
            self.assertEqual(agent_recall.selected_page(restored,page_pin),page)
        # A selected action without an outbox is still a recorded local choice,
        # but never described as delivered or retried by the history reader.
        with cold.store(write=True) as db:
            db.execute("DELETE FROM peer_outbox WHERE operation LIKE 'task-work-%-output'")
            (selected,selected_pin),=[(r,pin) for r,pin in agent_recall.recent_work(db,cold,authored=True) if marker in r["text"]]
            self.assertEqual((selected["direction"],selected["source_status"],selected_pin),("local_intent","selected",stamp))
            db.rollback()
        with cold.store(write=True) as db:
            ai.grant(db,cold.actor,route=base.LOCAL,private=True,calls=10)
        cold.continuation(dict(route=base.LOCAL,effort="low",steps=2,budget_micros=0))
        independent=cold.goal("Fresh unrelated worksheet")
        def unrelated(route,prompt,**kw):
            self.assertEqual(prompt.count(marker),1)
            return agent_models.NativeTurn("Independent answer."),(30,8)
        self.model.side_effect=unrelated
        self.assertEqual(cold.run(goal=independent)["state"],"completed")
        self.assertEqual(self.model.call_count,4)

    def test_work_choice_executes_two_pure_tools_and_explicitly_submits(self):
        self.prepare();self.tools();goal=self.start()
        # Generic local scheduling cannot accidentally run the reserved task.
        self.assertEqual(self.w.reopen(0).run()["state"],"idle")
        for _ in range(4):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertIn("Verified the local result: 2.",str(self.history()))
        self.assertNotIn("Indigo",str(self.history()["task"]["last"]["body"]))
        self.assertEqual(self.wake(),"waiting")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM reserved_goals WHERE goal=?",(goal,)).fetchone()[0],1)
        self.assertEqual(self.model.call_count,5)

    def handoff(self,step,*,recipient=None):
        client=self.a if step=="transfer" else self.b
        page=client.sync()
        return client.task(1,step,operation="handoff-"+step,grant=page["grant"],
            member=(recipient or self.w.members[1]) if step=="transfer" else "",
            stamp=page["records"][0]["task"]["stamp"],body="Assignment handoff.")

    def resume_handoff(self,*,private,started=False,departure=False):
        self.prepare(private=private);self.tools();goal=self.start()
        if started:
            self.assertEqual(self.wake(),"ready")  # Pending pure tool
        before=self.status()
        stamp=self.history()["task"]["assignment_stamp"]
        recipient=self.w.leads["marketing"] if departure else None
        self.handoff("transfer",recipient=recipient.status()["member"] if departure else None)
        self.assertNotIn("assignment_stamp",self.history()["task"])
        for _ in range(2):
            self.assertEqual(self.wake(),"waiting")
            self.assertEqual(self.status(),before)
            self.assertEqual(self.w.reopen(0).run()["state"],"idle")
        if departure:
            recipient.leave()
        else:
            self.handoff("decline")
        self.assertEqual(self.history()["task"]["assignment_stamp"],stamp)
        for _ in range(4 if started else 5):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual((self.model.call_count,self.status()["calls"]),(5,5))
        self.assertEqual([e["step"] for e in self.history()["events"]].count("submit"),1)
        item,=self.w.reopen(0).inspect()["goals"]
        self.assertEqual((item["id"],item["state"]),(goal,"completed"))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)

    def test_declined_public_handoff_continues_saved_tool_choice(self):
        self.resume_handoff(private=False,started=True)

    def test_declined_team_handoff_continues_selected_work(self):
        self.resume_handoff(private=True)

    def test_unaccepted_handoff_recipient_leaves(self):
        self.resume_handoff(private=False,departure=True)

    def test_handoff_during_terminal_call_defers_delivery_and_reconciles_lost_reply(self):
        self.prepare();self.start()
        def answer(*args,**kw):
            self.handoff("transfer")
            return task_update("Verified."),(30,8)
        self.model.side_effect=answer
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.wake(),"waiting")
        self.handoff("decline")
        def lost(packet):
            result=self.w.transport(packet)
            if packet["data"].get("step")=="submit":
                raise TimeoutError("Lost committed delivery.")
            return result
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual((self.model.call_count,self.status()["calls"]),(3,3))
        self.assertEqual([e["step"] for e in self.history()["events"]].count("submit"),1)

    def test_accepted_handoff_after_wait_retires_sender(self):
        self.prepare();self.tools();goal=self.start()
        self.assertEqual(self.wake(),"ready")
        self.handoff("transfer")
        self.assertEqual(self.wake(),"waiting")
        self.handoff("accept")
        self.assertEqual(self.wake(),"ready")
        self.held_assignment(goal,"The original assigned work is no longer active.")
        self.assertNotIn("submit",self.history()["task"]["offers"])

    def test_declined_handoff_preserves_unknown_model_receipt(self):
        self.prepare();goal=self.start()
        self.model.side_effect=TimeoutError("Unknown model receipt.")
        self.assertEqual(self.wake(),"unknown")
        self.handoff("transfer")
        self.assertEqual(self.wake(),"unknown")
        self.handoff("decline")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.status()["work"],dict(goal=goal,state="unknown",calls=1))
        self.assertEqual(self.model.call_count,3)

    def test_public_progress_waits_for_transfer_before_rearming_once(self):
        self.prepare(private=False);self.start()
        self.model.side_effect=None
        self.model.return_value=task_update("First result.",step="update",continue_work=True),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.handoff("transfer")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3)
        self.handoff("decline")
        self.model.return_value=json.dumps(dict(action="work_1",title="",text="Continue.")),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["work"]["calls"],0)
        self.model.return_value=task_update("Both results."),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual(self.model.call_count,5)

    def test_decline_does_not_restore_work_changed_while_waiting(self):
        self.prepare();self.tools();goal=self.start()
        self.assertEqual(self.wake(),"ready")
        self.handoff("transfer")
        self.assertEqual(self.wake(),"waiting")
        page=self.a.sync()
        self.a.task(1,"update",operation="manual-update",grant=page["grant"],
            stamp=page["records"][0]["task"]["stamp"],body="Changed my approach.")
        self.handoff("decline")
        self.assertEqual(self.wake(),"ready")
        self.held_assignment(goal,"The original assigned work is no longer active.")

    def test_assignment_progress_explicitly_rearms_current_private_work(self):
        self.prepare(calls=7,model_calls=7)
        self.start()
        self.model.side_effect=None
        self.model.return_value=task_update("First profile verified.",step="update",continue_work=True),(30,8)
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["events"][0]["step"],"update")
        self.assertEqual(self.model.call_count,3)
        self.model.return_value=json.dumps(dict(action="work_1",title="",text="Continue exact work.")),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,4)
        self.model.return_value=task_update("Both profiles verified."),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual([x["step"] for x in self.history()["events"][:3]],["submit","update","accept"])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)

    def test_private_progress_skip_is_not_reoffered_on_public_board(self):
        self.prepare(calls=7,model_calls=7,private=False)
        self.start()
        self.model.side_effect=None
        self.model.return_value=task_update("First profile verified.",step="update",continue_work=True),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.model.return_value=json.dumps(base.SKIP),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.agent.continuation(False)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,4)

    def test_accepted_task_and_pending_local_observations_are_separate_choices(self):
        from studio import agent_messages, organization, org_store
        self.prepare(calls=7,model_calls=6)
        self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0,
                                    observation_sources=["studio_chat"]))
        marker="Unrelated private observation of a lavender ledger."
        self.w.now+=1
        with self.w.db() as db:
            version=org_store.settings(db)["version"]
        event=organization.act(self.w.service.swarm,dict(action="message",version=version,
            request_id="assignment-observation-isolation",member_id=self.w.members[0],body=marker),
            now=self.w.now)["event_id"]
        agent_messages.catch_up(self.agent,self.w.transport)
        self.assertIn(event,[item["id"] for item in agent_messages.observations(self.agent)["items"]])
        self.model.assert_not_called()
        seen=[]
        def decide(route,prompt,**kw):
            self.assertNotIn(marker,prompt)
            body=json.loads(prompt)
            self.assertNotIn("local_observations",body)
            self.assertNotIn("manage_observations",actual_functions(kw))
            actions=native_actions(kw)
            seen.append(actions)
            if len(seen)==1:
                return json.dumps(peers.decision("accept","I can check the assigned input.")),(90,10)
            if len(seen)==2:
                self.assertIn("work_1",actions)
                return json.dumps(dict(action="work_1",title="",text="Consider the exact assignment.")),(90,10)
            self.assertIsNone(kw["schema"])
            self.assertNotIn("local_attention",actions)
            return agent_models.NativeTurn("Keep the assigned consideration private."),(90,10)
        self.model.side_effect=decide
        goal=self.start()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertIn(event,[item["id"] for item in agent_messages.observations(self.agent)["items"]])
        with self.agent.store() as db:
            cfg=json.loads(db.execute("SELECT config FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0])
            self.assertTrue(cfg["assignment"])
            self.assertFalse(cfg.get("local_attention"))
            self.assertFalse(cfg.get("observation_sources"))
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],1)

    def _attention_setup(self,*,calls=7,invite=True):
        from studio import agent_messages, organization, org_store
        if invite:
            self.prepare(calls=calls,model_calls=12)
        else:
            self.need(private=False)
            self.agent=self.w.reopen(0)
            with self.agent.store(write=True) as db:
                ai.grant(db,self.agent.actor,route=base.LOCAL,private=True,calls=12)
            self.agent.prefer(base.LOCAL)
            self.approve(calls=calls)
            self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0,
                                     observation_sources=["studio_chat"]))
        self.w.now+=1
        with self.w.db() as db:
            version=org_store.settings(db)["version"]
        event=organization.act(self.w.service.swarm,dict(action="message",version=version,
            request_id="assignment-attention-choice",member_id=self.w.members[0],
            body="A separate observation."),now=self.w.now)["event_id"]
        agent_messages.catch_up(self.agent,self.w.transport)
        return event

    def _attention_model(self,*,during_offer):
        def decide(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=native_actions(kw)
            if "manage_observations" in actual_functions(kw):
                self.assertEqual(packet["local_observations"][0]["text"],"A separate observation.")
                # Leave the exact offered page deliberately pending. It must
                # not starve the deferred task with repeated paid attention.
                return json.dumps(dict(action="answer",text="Local consideration complete.",
                    next="keep",consider=[])),(90,10)
            self.assertNotIn("A separate observation.",prompt)
            if during_offer in actions and "local_attention" in actions:
                return json.dumps(dict(action="local_attention",title="",text="")),(90,10)
            if "accept_1" in actions:
                return json.dumps(peers.decision("accept","I can check the assigned input.")),(90,10)
            if "work_1" in actions:
                self.assertNotIn("local_attention",actions)
                return json.dumps(dict(action="work_1",title="",text="Consider exact assignment.")),(90,10)
            if "task_update" in actual_functions(kw):
                return agent_models.NativeTurn("The assigned work stays private."),(90,10)
            return json.dumps(base.SKIP),(90,10)
        self.model.side_effect=decide

    def test_attention_from_accepted_assignment_preserves_exact_work(self):
        event=self._attention_setup()
        self._attention_model(during_offer="work_1")
        self.assertEqual(self.wake(),"ready")  # accept
        self.assertEqual(self.wake(),"ready")  # choice of separate attention
        self.assertEqual(self.status()["last"],"local")
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.wake(),"completed")  # separate private inference
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.wake(),"ready")  # original exact assignment offered again
        self.assertEqual(self.wake(),"ready")  # execute privately, retain
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self.model.call_count,5)
        self.assertIn(event,[i["id"] for i in agent_messages.observations(self.agent)["items"]])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,5)

    def test_attention_from_invitation_never_acknowledges_invitation(self):
        self._attention_setup(calls=4)
        self._attention_model(during_offer="accept_1")
        self.assertEqual(self.wake(),"ready")  # attention before acceptance
        self.assertEqual(self.status()["last"],"local")
        self.assertEqual(self.history()["task"]["state"],"offered")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"ready")  # original invitation still eligible
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.wake(),"ready")  # work
        self.assertEqual(self.wake(),"completed")  # final private work decision
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self.model.call_count,5)

    def test_attention_does_not_settle_public_board_novelty(self):
        event=self._attention_setup(calls=2,invite=False)
        def decide(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=native_actions(kw)
            if "manage_observations" in actual_functions(kw):
                # Defer all. The same page is not a new automatic opportunity.
                return json.dumps(dict(action="answer",text="Local consideration complete.",
                    next="keep",consider=[])),(90,10)
            self.assertFalse(packet.get("team_only"))
            self.assertNotIn("A separate observation.",prompt)
            self.assertIn("contribute_1",actions)
            if "local_attention" in actions:
                return json.dumps(dict(action="local_attention",title="",text="")),(90,10)
            return json.dumps(dict(action="contribute_1",title="Useful idea",text="Compare both examples.")),(90,10)
        self.model.side_effect=decide
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"completed")  # separate local goal
        self.assertEqual(self.wake(),"completed")  # original public card still offered
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.model.call_count,3)
        self.assertIn(event,[i["id"] for i in agent_messages.observations(self.agent)["items"]])
        self.assertTrue(any(r["body"]=="Compare both examples." for r in self.b.sync()["records"]))
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,3)

    def test_withdrawn_attention_page_leaves_board_source_unsettled(self):
        event=self._attention_setup(calls=3)
        def choose(route,prompt,**kw):
            actions=native_actions(kw)
            self.assertIn("accept_1",actions)
            if "local_attention" in actions:
                agent_messages.consume_observations(self.agent, [event])
                return json.dumps(dict(action="local_attention",title="",text="")),(90,10)
            return json.dumps(peers.decision("accept","I can check the assigned input.")),(90,10)
        self.model.side_effect=choose
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(self.history()["task"]["state"],"offered")
        self.assertEqual(self.agent.inspect()["goals"],[])
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.model.call_count,2)

    def test_unknown_attention_receipt_does_not_acknowledge_invitation(self):
        self._attention_setup(calls=4)
        self._attention_model(during_offer="accept_1")
        self.assertEqual(self.wake(),"ready")
        with self.agent.store() as db:
            goal,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        saved=self.model.side_effect
        self.model.side_effect=KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.agent.run(goal=goal)
        self.assertEqual(self.agent.run(goal=goal)["state"],"unknown")
        self.assertEqual(self.model.call_count,2)
        self.model.side_effect=saved
        self.assertEqual(self.wake(),"ready")  # task proceeds without retrying unknown attention
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.model.call_count,3)

    def test_public_acceptance_isolates_exact_own_work_and_revision(self):
        self.prepare(private=False,calls=12,model_calls=12);self.tools()
        goal=self.start()
        self.assertTrue(self.seen[1][0]["team_only"])  # one exact assignment, not the mixed board
        for _ in range(5):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.manage(1,"changes",self.w.members[0])
        own=next(i for i in self.history()["task"]["commitments"] if i["member"]==self.w.members[0])
        other=next(i for i in self.b.task_history(1,grant=self.b.sync()["grant"])["task"]["commitments"]
                   if i["member"]==self.w.members[0])
        self.assertIn("previous_submission",own)
        for field in ("accepted_id","assignment_note","previous_submission"):
            self.assertNotIn(field,other)
        def revise(route,prompt,**kw):
            packet=json.loads(prompt)
            if "task_update" not in actual_functions(kw):
                self.assertTrue(packet["team_only"])
                self.assertIn("work_1",native_actions(kw))
                return json.dumps(dict(action="work_1",title="",text="Consider revised request.")),(90,10)
            self.assertIn("previous_submission",packet["brief"])
            return agent_models.NativeTurn("Keep the revised work private for now."),(90,10)
        self.model.side_effect=revise
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertEqual(self.history()["task"]["state"],"changes")
        self.assertEqual(len([e for e in self.history()["events"] if e["step"]=="submit"]),1)
        goals=self.agent.inspect()["goals"]
        self.assertEqual(len(goals),2)
        self.assertEqual(goals[0]["id"],goal)
        self.assertEqual(self.status()["calls"],7)
        # The ordinary public board still gets its own existing novelty
        # decision after an isolated task. It cannot recreate this work.
        def quiet(route,prompt,**kw):
            self.assertNotIn("previous_submission",prompt)
            self.assertNotIn("work_1",native_actions(kw))
            return json.dumps(base.SKIP),(90,10)
        self.model.side_effect=quiet
        self.assertIn(self.wake(),("ready","waiting"))
        self.assertEqual(len(self.agent.inspect()["goals"]),2)
        self.assertEqual(self.wake(),"waiting")

    def test_declined_or_missing_allowance_never_creates_work(self):
        self.prepare(calls=3,continuation=False)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertFalse(self.agent.inspect()["goals"])
        self.assertEqual(self.model.call_count,2)

    def test_finite_approval_cannot_offer_work_after_last_choice(self):
        self.prepare(calls=2)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"completed")
        self.assertFalse(self.agent.inspect()["goals"])
        self.assertEqual(self.status()["calls"],2)

    def held_assignment(self, goal, reason):
        cold=self.w.reopen(0)
        item=next(g for g in cold.inspect()["goals"] if g["id"]==goal)
        self.assertEqual((item["state"],item["reason"]),("held",reason))
        self.assertEqual(cold.run()["state"],"idle")
        self.assertEqual(cold.run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,3)
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)

    def test_withdrawal_stops_original_work_before_next_provider_call(self):
        self.prepare();self.tools();goal=self.start()
        self.assertEqual(self.wake(),"ready")  # choose pure tool
        self.manage(1,"duplicate")
        self.assertEqual(self.wake(),"ready")  # retire changed task; no execution
        self.assertEqual(self.status()["last"],"stale")
        self.held_assignment(goal,"The original assigned work is no longer active.")
        self.assertNotIn("Verified the local result",str(self.history()))

    def test_author_withdrawal_holds_original_assignment(self):
        self.prepare();self.tools();goal=self.start()
        self.assertEqual(self.wake(),"ready")
        self.b.withdraw(1,grant=self.b.sync()["grant"],operation="withdraw")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.held_assignment(goal,"The original assigned work is no longer active.")

    def test_stopped_initiative_holds_original_assignment_without_execution(self):
        self.prepare();self.tools();goal=self.start()
        self.assertEqual(self.wake(),"ready")
        stopped=self.status(stop=True)
        self.assertEqual((stopped["state"],stopped["work"]["state"]),("stopped","held"))
        self.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,3)

    def retire_during_checkpoint(self,goal,retire):
        original=agent_iterative.Iterative._commit
        def after_commit(driver,*args,**kw):
            result=original(driver,*args,**kw)
            with self.agent.store() as db:
                row=db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()
                self.assertEqual(row["state"],agent_iterative.READY)
                self.assertTrue(row["lease"])
            retire()
            return result
        with patch.object(agent_iterative.Iterative,"_commit",after_commit):
            self.assertEqual(self.wake(),"held")

    def test_stop_after_checkpoint_commit_before_lease_release_holds_goal(self):
        self.prepare();self.tools();goal=self.start()
        self.retire_during_checkpoint(goal,lambda: self.assertEqual(self.status(stop=True)["state"],"stopped"))
        self.assertEqual(self.status()["work"]["state"],"held")
        self.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.wake(),"idle")

    def test_competing_worker_retires_assignment_before_lease_release(self):
        self.prepare();self.tools();goal=self.start()
        def retire():
            self.manage(1,"duplicate")
            self.assertEqual(self.wake(),"ready")  # stale reservation settled by the sibling
            self.assertEqual(self.status()["last"],"stale")
        self.retire_during_checkpoint(goal,retire)
        self.held_assignment(goal,"The original assigned work is no longer active.")

    def lose_process_after_release(self,goal,retire):
        original=agent_local.run
        def crash(*args,**kw):
            result=original(*args,**kw)
            if kw.get("goal")!=goal:
                return result
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT lease FROM goals WHERE id=?",(goal,)).fetchone()[0],"")
            raise RuntimeError("Lost process after lease release.")
        with patch.object(agent_local,"run",crash), self.assertRaisesRegex(RuntimeError,"after lease release"):
            self.retire_during_checkpoint(goal,retire)

    def test_stop_survives_process_loss_after_checkpoint_lease_release(self):
        self.prepare();self.tools();goal=self.start()
        self.lose_process_after_release(goal,lambda: self.assertEqual(self.status(stop=True)["state"],"stopped"))
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.status()["work"]["state"],"held")
        self.held_assignment(goal,"The initiative approval was stopped.")

    def test_stale_settlement_survives_process_loss_after_lease_release(self):
        self.prepare();self.tools();goal=self.start()
        def retire():
            self.manage(1,"duplicate")
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.status()["last"],"stale")
        self.lose_process_after_release(goal,retire)
        self.assertEqual(self.wake(),"waiting")
        self.held_assignment(goal,"The original assigned work is no longer active.")

    def lose_lease_release_transaction(self,goal,retire):
        original=type(self.agent).store
        armed=[]
        class LostRelease:
            def __init__(self,db):
                self.db=db
            def __getattr__(self,name):
                return getattr(self.db,name)
            def execute(self,sql,*args,**kw):
                if "UPDATE goals SET lease='',deadline=0 WHERE lease=?" in sql:
                    armed.clear()
                    raise RuntimeError("Lost process before release commit.")
                return self.db.execute(sql,*args,**kw)
        @contextmanager
        def store(agent,write=False):
            with original(agent,write=write) as db:
                yield LostRelease(db) if armed and write else db
        def before_loss():
            retire()
            armed.append(True)
        with patch.object(type(self.agent),"store",store), self.assertRaisesRegex(RuntimeError,"before release commit"):
            self.retire_during_checkpoint(goal,before_loss)
        with self.w.reopen(0).store() as db:
            state,lease,deadline=db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(state,agent_iterative.READY)
            self.assertTrue(lease)
        return lease,deadline

    def retirement_receipts(self,goal):
        with self.w.reopen(0).store() as db:
            runs=[tuple(r) for r in db.execute("SELECT * FROM agent_model_runs ORDER BY actor,request_id")]
            steps=[tuple(r) for r in db.execute("SELECT * FROM agent_model_steps WHERE goal=? ORDER BY rowid",(goal,))]
            checkpoints=[tuple(r) for r in db.execute("SELECT * FROM checkpoints WHERE goal=? ORDER BY step,phase",(goal,))]
            self.assertTrue(runs and steps and checkpoints)
        return runs,steps,checkpoints

    def recover_expired_assignment(self,goal,retire,reason,expected):
        lease,deadline=self.lose_lease_release_transaction(goal,retire)
        cold=self.w.reopen(0)
        receipts=self.retirement_receipts(goal)
        with patch.object(agent_local,"now",return_value=deadline-1):
            self.assertEqual(cold.run()["state"],"idle")
            self.assertEqual(self.w.reopen(0).run(decide=True)["state"],"idle")
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                 (agent_iterative.READY,lease,deadline))
        with patch.object(agent_local,"now",return_value=deadline+1):
            # A decision-enabled cold wake is the same local retirement
            # boundary, even without an ordinary runnable goal or Studio poll.
            for _ in range(2):
                self.assertEqual(self.w.reopen(0).run(decide=True)["state"],"idle")
                with cold.store() as db:
                    self.assertEqual(tuple(db.execute("SELECT state,reason,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                     ("held",reason,"",0))
            self.assertEqual(cold.run()["state"],"idle")
            self.assertEqual(self.retirement_receipts(goal),receipts)
            self.assertEqual(self.model.call_count,3)
            self.assertEqual(self.wake(),expected)
            self.held_assignment(goal,reason)
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),("",0))
            self.assertFalse(any(e["step"]=="submit" for e in self.history()["events"]))

    def test_cold_wake_recovers_stopped_assignment_after_lease_release_rolls_back(self):
        self.prepare();self.tools();goal=self.start()
        self.recover_expired_assignment(goal,lambda: self.assertEqual(self.status(stop=True)["state"],"stopped"),
                                        "The initiative approval was stopped.","idle")

    def test_cold_wake_recovers_stale_sibling_assignment_after_release_rolls_back(self):
        self.prepare();self.tools();goal=self.start()
        def retire():
            self.manage(1,"duplicate")
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.status()["last"],"stale")
        self.recover_expired_assignment(goal,retire,"The original assigned work is no longer active.","waiting")

    def test_cold_local_wake_does_not_retire_an_active_exact_assignment(self):
        self.prepare();self.tools();goal=self.start()
        lease,deadline=self.lose_lease_release_transaction(goal,lambda: None)
        cold=self.w.reopen(0)
        receipts=self.retirement_receipts(goal)
        with patch.object(agent_local,"now",return_value=deadline-1):
            self.assertEqual(self.w.reopen(0).run(decide=True)["state"],"idle")
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                 (agent_iterative.READY,lease,deadline))
        with patch.object(agent_local,"now",return_value=deadline+1):
            self.assertEqual(self.w.reopen(0).run(decide=True)["state"],"idle")
            self.assertEqual(cold.run()["state"],"idle")
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                 (agent_iterative.READY,lease,deadline))
            self.assertEqual(self.retirement_receipts(goal),receipts)
            self.assertEqual(self.model.call_count,3)
            self.assertEqual(self.wake(),"ready")  # the active initiative reclaims its exact tool step
        self.assertEqual(self.model.call_count,3)
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_explicit_recover_retires_assignment_before_clearing_its_lease(self):
        self.prepare();self.tools();goal=self.start()
        self.lose_lease_release_transaction(goal,lambda: self.assertEqual(self.status(stop=True)["state"],"stopped"))
        cold=self.w.reopen(0)
        cold.resume(recover=True)
        self.held_assignment(goal,"The initiative approval was stopped.")
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),("",0))

    def test_lease_index_precedes_first_work_and_survives_portable_restore(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent

        def check_index(worker):
            with worker.store() as db:
                index=db.execute("""SELECT partial FROM pragma_index_list('goals')
                    WHERE name='agent_assignment_leases'""").fetchone()
                self.assertEqual(index[0],1)
                self.assertEqual([col["name"] for col in db.execute(
                    "PRAGMA index_info(agent_assignment_leases)")],["deadline","id"])

        with TemporaryDirectory() as folder:
            path=Path(folder)
            check_index(Agent.create(path/"fresh","Reader"))
            self.prepare()
            goal=self.start()
            check_index(self.w.reopen(0))
            archive=path/"archive"
            self.agent.export(archive)
            restored=Agent.restore(path/"restored",archive)
            check_index(restored)
            with restored.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",
                                                  (goal,)).fetchone()),("held","",0))
            with self.agent.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",
                                                  (goal,)).fetchone()),(agent_iterative.READY,""))
            self.assertEqual(self.status(stop=True)["state"],"stopped")
            cold=self.w.reopen(0)
            self.assertEqual(cold.run()["state"],"idle")
            item=next(g for g in cold.inspect()["goals"] if g["id"]==goal)
            self.assertEqual((item["state"],item["reason"]),("held","The initiative approval was stopped."))
            self.assertEqual(cold.run(goal=goal)["state"],"held")
            self.assertEqual(self.model.call_count,2)
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,reason FROM goals WHERE id=?",
                                                  (goal,)).fetchone()),("held","Continue this task from its original signed assignment."))

    def test_expired_retirement_rolls_back_and_retries_without_schema_changes(self):
        self.prepare();self.tools();goal=self.start()
        lease,deadline=self.lose_lease_release_transaction(goal,
            lambda: self.assertEqual(self.status(stop=True)["state"],"stopped"))
        cold=self.w.reopen(0)
        with cold.store(write=True) as db:
            trace=[]
            db.execute("SAVEPOINT interrupted")
            db.set_trace_callback(trace.append)
            try:
                agent_assignment.recover_retired(db,cold,deadline)
            finally:
                db.set_trace_callback(None)
            self.assertFalse(any(q.lstrip().upper().startswith(("CREATE ","DROP ","ALTER ")) for q in trace))
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"held")
            db.execute("ROLLBACK TO interrupted")
            db.execute("RELEASE interrupted")
            self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",
                                              (goal,)).fetchone()),(agent_iterative.READY,lease,deadline))
        with patch.object(agent_local,"now",return_value=deadline):
            self.assertEqual(self.wake(),"idle")
        self.held_assignment(goal,"The initiative approval was stopped.")

    def test_cold_assignment_recovery_skips_unleased_and_terminal_history(self):
        self.prepare();self.tools();goal=self.start()
        now=agent_local.now()
        with self.agent.store(write=True) as db:
            def work():
                ticks=[]
                db.set_progress_handler(lambda: ticks.append(1) or 0,100)
                try: agent_assignment.recover_retired(db,self.agent,now)
                finally: db.set_progress_handler(None,0)
                return len(ticks)
            small=work()
            db.execute("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO goals SELECT 'future-'||i,objective,brief,memories,context,tool,arguments,
                step,phase,state,reason,result,created,'',? FROM n CROSS JOIN goals WHERE id=?""",(now+7200,goal))
            db.execute("""INSERT INTO agent_goal_loops SELECT g.id,json_remove(l.config,'$.assignment'),
                l.route,l.effort,l.offer,'' FROM goals g CROSS JOIN agent_goal_loops l ON l.goal=?
                WHERE g.id GLOB 'future-*'""",(goal,))
            self.assertLess(work(),small+100)
            db.execute("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO goals SELECT 'terminal-'||i,objective,brief,memories,context,tool,arguments,
                step,'done','completed','',result,created,'',0 FROM n CROSS JOIN goals WHERE id=?""",(goal,))
            db.execute("INSERT INTO reserved_goals SELECT id FROM goals WHERE id GLOB 'terminal-*'")
            db.execute("""INSERT INTO goal_operations SELECT 'task-work-'||id,'fixture-terminal',id
                FROM goals WHERE id GLOB 'terminal-*'""")
            db.execute("""INSERT INTO agent_goal_loops SELECT g.id,l.config,l.route,l.effort,l.offer,''
                FROM goals g CROSS JOIN agent_goal_loops l ON l.goal=? WHERE g.id GLOB 'terminal-*'""",(goal,))
            self.assertLess(work(),small+100)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],agent_iterative.READY)
            self.assertEqual(db.execute("SELECT count(*) FROM goals WHERE id GLOB 'terminal-*' AND state='completed'").fetchone()[0],12000)

    def test_stop_preserves_completed_goal_and_lost_submission_receipt(self):
        self.prepare();self.tools();goal=self.start()
        self.model.side_effect=lambda *a,**k: (task_update("Checked."),(93,17))
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"].get("step")=="submit":
                raise TimeoutError("Lost committed submission reply.")
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        before=self.w.reopen(0).inspect()["goals"]
        self.assertEqual(next(g["state"] for g in before if g["id"]==goal),"completed")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        stopped=self.status(stop=True)
        self.assertEqual(stopped["work"]["state"],"completed")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.w.reopen(0).inspect()["goals"],before)
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len([e for e in self.history()["events"] if e["step"]=="submit"]),1)

    def test_lost_checkpoint_and_lost_submission_do_not_repeat_provider(self):
        self.prepare();self.tools();self.start()
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("cold crash")):
            with self.assertRaises(RuntimeError):
                self.wake()
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.wake(),"ready")  # same completed receipt
        self.assertEqual(self.model.call_count,3)
        for _ in range(3):
            self.assertEqual(self.wake(),"ready")
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"].get("action")=="task" and packet["data"].get("step")=="submit":
                raise TimeoutError("lost receipt")
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)
        self.assertEqual(len([e for e in self.history()["events"] if e["step"]=="submit"]),1)

    def test_unknown_model_receipt_never_dispatches_another_step(self):
        self.prepare();self.tools();self.start()
        self.model.side_effect=OSError("lost provider reply")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.status()["calls"],3)
        self.assertEqual(self.history()["task"]["state"],"working")
        before=self.w.reopen(0).inspect()["goals"]
        stopped=self.status(stop=True)
        self.assertEqual(stopped["work"]["state"],"unknown")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.w.reopen(0).inspect()["goals"],before)
        self.assertEqual(self.model.call_count,3)

    def settled_assignment_retirement(self, terminal, *, transfer):
        self.prepare(calls=8,model_calls=8);goal=self.start()
        self.model.side_effect=TimeoutError("Lost original model reply.")
        self.assertEqual(self.wake(),"unknown")
        cold=self.w.reopen(0)
        with cold.store() as db:
            row=db.execute("SELECT step,state,lease FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual((row["state"],row["lease"]),("unknown",""))
            key=agent_local.decision_key(cold.identity,goal,row["step"])
            self.assertEqual(ai.receipt(db,cold.actor,key)["state"],"unknown")
        if transfer:
            # The new assignee must actually accept the original task through
            # signed operations; the old actor can no longer submit work.
            for client,step,member in ((self.a,"transfer",self.w.members[1]),(self.b,"accept","")):
                page=client.sync()
                client.task(1,step,member=member,operation="settled-transfer-"+step,
                    grant=page["grant"],stamp=page["records"][0]["task"]["stamp"],body="New assignee.")
            task=self.history()["task"]
            self.assertEqual({c["member"]:c["state"] for c in task["commitments"]},
                             {self.w.members[0]:"transferred",self.w.members[1]:"working"})
            self.assertNotIn("submit",task["offers"])
        # Genuine uncertainty is preserved even after the transfer. A receipt
        # settlement alone does not allow work to resume or make a new call.
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.model.call_count,3)
        with cold.store(write=True) as db:
            receipt=ai.reconcile(db,cold.actor,key,now=agent_local.now(),
                evidence="verified:original-assignment",spent_micros=0,
                text="Verified original answer." if terminal=="completed" else "")
            self.assertEqual(receipt["state"],terminal)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"unknown")
        if transfer:
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.status()["last"],"stale")
            reason="The original assigned work is no longer active."
            with cold.store() as db:
                self.assertIsNone(db.execute("SELECT run FROM peer_initiative WHERE operation='build'").fetchone()[0])
        else:
            stopped=self.status(stop=True)
            self.assertEqual(stopped["work"]["state"],"held")
            self.assertEqual(self.wake(),"idle")
            reason="The initiative approval was stopped."
        # A passive cold worker, without an explicit run of the retired goal,
        # must not keep asking to reconcile an already known exact receipt.
        for _ in range(2):
            cold=self.w.reopen(0)
            self.assertEqual(cold.run()["state"],"idle")
            view=next(g for g in cold.inspect()["goals"] if g["id"]==goal)
            self.assertEqual((view["state"],view["reason"]),("held",reason))
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,reason,lease,deadline FROM goals WHERE id=?",
                    (goal,)).fetchone()),("held",reason,"",0))
                self.assertEqual(ai.receipt(db,cold.actor,key),receipt)
                self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0],0)
        self.assertEqual(self.model.call_count,3)
        self.assertFalse(any(e["step"]=="submit" for e in self.history()["events"]))
        self.w.service.swarm.org_api_request.assert_not_called()

    def test_transferred_assignment_retires_completed_exact_model_receipt(self):
        self.settled_assignment_retirement("completed",transfer=True)

    def test_transferred_assignment_retires_failed_exact_model_receipt(self):
        self.settled_assignment_retirement("failed",transfer=True)

    def test_stopped_assignment_retires_already_settled_model_receipt(self):
        self.settled_assignment_retirement("completed",transfer=False)

    def test_native_task_progress_and_private_answer_remain_distinct(self):
        from studio import agent_recall, agent_context
        self.prepare(calls=7,model_calls=7);self.agent.memory(enabled=True);goal=self.start()
        effect="Task progress: calibration SPRUCE-1917 recorded."
        spoken="Private narration about WILLOW-2216."
        self.model.side_effect=None
        self.model.return_value=task_update(effect,step="update",continue_work=True,spoken=spoken),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertIn(effect,str(self.history()["events"]))
        self.assertNotIn(spoken,str(self.history()["events"]))
        cold=self.w.reopen(0)
        with cold.store() as db:
            exact=agent_recall.exact_record(db,f"work:{goal}:0",cold,current_work=True)
            self.assertEqual(exact["source_kind"],"task_update")
            self.assertIn(effect,exact["text"])
            self.assertNotIn(spoken,exact["text"])  # The final goal answer has its own original identity.
            own=agent_recall.exact_record(db,goal,cold,current_work=True)
            self.assertIn(spoken,own["text"])
            self.assertNotIn(effect,own["text"])
            rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            current=[agent_context.payload(r) for r in rows]
            outgoing,=[r for r in current if effect in r["text"]]
            private,=[r for r in current if spoken in r["text"]]
            self.assertEqual((outgoing["id"],outgoing["direction"]),(f"work:{goal}:0","outgoing"))
            self.assertEqual(private["id"],goal)
            self.assertEqual(private["audience"],"agent_private")
            self.assertNotIn("direction",private)
        self.assertEqual(self.model.call_count,3)

    def _exercise_call_allowance(self,calls,expect):
        self.prepare(calls=calls,model_calls=5)
        self.tools()
        self.start()
        trace=[]
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            names={v.get("name"):k for k,v in body["methods"].items()}
            obs=[o["value"] for o in body["observations"]]
            trace.append(dict(steps=body["remaining_steps"],available=sorted(str(k) for k in names),values=obs))
            if obs and obs[-1]==2:
                return task_update("Verified double is 2."),(93,17)
            wanted="double" if obs else "prefix"
            if wanted in names:
                return work_tool(names[wanted],"Run the requested check."),(93,17)
            return agent_models.NativeTurn("No executable method was offered."),(93,17)
        self.model.side_effect=choose
        polls=[]
        for _ in range(7):
            polls.append(self.wake())
            if polls[-1] in ('waiting','completed','unknown','failed','held'): break
        actual=self.history()['task']['state']
        print(json.dumps(dict(calls=calls,spent=self.status()['calls'],requests=self.model.call_count,trace=trace,task=actual,polls=polls)),flush=True)
        self.assertLessEqual(self.model.call_count,calls)
        self.assertEqual(self.model.call_count,self.status()['calls'])
        self.assertEqual(actual,expect)
        if expect=="submitted":
            self.assertIn("Verified double is 2.",str(self.history()))
            self.assertEqual(self.model.call_count,5)
    def test_four_insufficient(self): self._exercise_call_allowance(4,'working')
    def test_five_exact(self): self._exercise_call_allowance(5,'submitted')
    def test_six_spare(self): self._exercise_call_allowance(6,'submitted')
    def test_seven_control(self): self._exercise_call_allowance(7,'submitted')

    def _assignment_executions(self):
        with self.agent.store() as db:
            return db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0]
    def test_last_decision_can_submit_without_tool(self):
        self.prepare(calls=3,model_calls=8)
        self.tools(); self.start()
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertEqual(body["remaining_decisions"],1)
            self.assertEqual(body["methods"],{})
            return task_update("Conclude within the original allowance."),(93,17)
        self.model.side_effect=choose
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.status()["calls"],3)
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual(self._assignment_executions(),0)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,3)

    def test_physical_steps_remain_a_separate_ceiling(self):
        self.prepare(calls=7,model_calls=8)
        self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=4,budget_micros=0))
        self.tools();self.start()
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            names={v.get("name"):k for k,v in body["methods"].items()}
            if not body["observations"]:
                return work_tool(names["prefix"],"Check exact input."),(93,17)
            self.assertEqual(body["observations"][-1]["value"],1)
            self.assertNotIn("double",names)
            return agent_models.NativeTurn("A second tool would exceed the standing checkpoint limit."),(93,17)
        self.model.side_effect=choose
        for _ in range(3): self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self._assignment_executions(),1)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,4)

    def test_last_allowed_unknown_receipt_never_dispatches_again(self):
        self.prepare(calls=5,model_calls=8)
        self.tools();self.start()
        for _ in range(4): self.assertEqual(self.wake(),"ready")
        self.assertEqual(self._assignment_executions(),2)
        self.model.side_effect=TimeoutError("Lost original last allowed decision.")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self._assignment_executions(),2)
        self.assertEqual(self.status(stop=True)["work"]["state"],"unknown")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,5)

