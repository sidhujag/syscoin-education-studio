"""SQLite and native model choices. The guest runner and delivery are inert doubles."""
from tests.local_result_fixture import local_status
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_assignment as tasks, agent_authoring, agent_inference, agent_iterative as loop
from studio import agent_models, agent_peer_work, agent_reminders, agent_studio_turn, agent_wasm
from studio.agent import Agent
from studio.agent_store import encode, digest


class WorkAuthoring(TestCase):
    def setUp(self):
        for op in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(op,side_effect=AssertionError("Local fixture only")))
        self.enterContext(patch.object(agent_authoring,"find_spec",return_value=True))
        self.runner=self.enterContext(patch.object(agent_wasm,"run",side_effect=self.measure))
        self.model=self.enterContext(patch.object(agent_models,"complete"))
        self.worker=self.enterContext(patch.object(agent_peer_work,"_worker"))
        self.worker.return_value.task.return_value={"id":17}
        self.path=Path(self.enterContext(TemporaryDirectory()))/"worker"
        self.a=Agent.create(self.path,"Ari")
        self.route="llama:test"
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=self.route,private=True)
            db.execute("CREATE TABLE peer_initiative(operation,state,run)")
        self.a.prefer(self.route)
        self.approve()

    def approve(self,steps=5):
        self.a.continuation(dict(route=self.route,effort="low",steps=steps,budget_micros=0))

    def measure(self,source,contract,inputs,**kw):
        self.assertEqual(source,"inert fixture")
        self.assertEqual(contract,dict(input="string",output="integer"))
        cases=[dict(value=int(re.search(r"Build (\d+)",s)[1]),fuel=1) for s in inputs]
        return dict(module_sha256=digest(source),elapsed_ns=1,cases=cases)

    def assign(self,body="Build 735."):
        cfg=dict(calls=12,link="offline",member="ari",grant="a"*64,goal="build",objective="Report the build number.",allow_paid=False)
        self.card=dict(id=9,body=body,task=dict(offers=dict(submit=[""],decline=[""],update=[""])))
        with self.a.store(write=True) as db:
            generation,=db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",
                                   (self.a.actor,self.route)).fetchone()
            run=dict(prompt=encode(dict(records=[self.card],team_only=True)),stamps={"9":"task-v1","assignment":"rev1"},
                     route=self.route,effort="low",key="one",generation=generation)
            run["work_offer"]=tasks.offer(db,self.a,cfg,{"spent":1},run)
            db.execute("INSERT INTO peer_initiative VALUES('work','active',?)",(encode(run),))
        self.advance=lambda source="current":tasks.advance(Agent(self.path),SimpleNamespace(transport=None),cfg,run,
            current=lambda db:True,ready=lambda db:True,source_state=lambda:source,initiative="work")
        self.assertEqual(self.advance()["state"],"ready")
        with self.a.store() as db:
            return tasks._goal(db,run["work_offer"])

    def reminder(self,reason):
        with self.a.store(write=True) as db:
            generation,config=agent_reminders.approval(db,self.a.actor)
            return agent_reminders.schedule(db,self.a.actor,generation,"mine",dict(at=123,reason=reason),now=100)

    def row(self,goal):
        with self.a.store() as db:
            return dict(db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone())

    def choose(self,route,prompt,**kw):
        packet=json.loads(prompt)
        functions={m["name"]:m["parameters"] for m in kw["functions"]}
        choices=functions.get("work_tool",{}).get("properties",{}).get("choice",{}).get("enum",[])
        self.assertNotIn("inert fixture",prompt)
        if not packet["observations"]:
            self.assertIn("author",choices)
            spec=dict(name="extract",purpose="Read a build number.",source="inert fixture",output_type="integer",
                      tests=[dict(input="Build 31",output=31),dict(input="Build 62",output=62)])
            choice,text="author",spec
        elif len(packet["observations"])==1:
            self.assertTrue(packet["observations"][0]["authored"])
            choice,=[k for k,v in packet["methods"].items() if v["name"]=="extract"]
            self.assertIn(choice,choices)
            self.assertIn(choice.replace("use:", "revise:"),choices)
            text=""
        else:
            number=packet["observations"][-1]["value"]
            self.assertEqual(number,735)
            answer=f"The build number is {number}."
            if "task_update" in functions:
                call=dict(id="submit",name="task_update",arguments=dict(step="submit",body=answer,progress=None,continue_work=False))
                return agent_models.NativeTurn("",call),(20,4)
            return agent_models.NativeTurn(answer),(20,4)
        call=dict(id="work",name="work_tool",arguments=dict(choice=choice,text=text,next="keep"))
        return agent_models.NativeTurn("",call),(20,4)

    def test_task_pins_creation_then_use_then_only_explicit_submission(self):
        goal=self.assign()
        self.model.side_effect=self.choose
        for expected in (0,1,1,2):
            self.assertEqual(self.advance()["state"],"ready")
            self.assertEqual(self.runner.call_count,expected)
            self.worker.assert_not_called()
        self.assertEqual(self.runner.call_args.args[2],[encode(self.card)])
        self.assertEqual(self.advance()["decision"],"posted")
        self.worker.return_value.task.assert_called_once()
        sent=self.worker.return_value.task.call_args.kwargs
        self.assertEqual((sent["target"],sent["stamp"],sent["step"],sent["body"]),(9,"task-v1","submit","The build number is 735."))
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.row(goal)["step"],5)

    def test_task_local_call_cannot_submit_its_preamble(self):
        goal=self.assign()
        timer=dict(id="timer",name="schedule_reminder",arguments=dict(reason="No date"))
        submit=dict(id="submit",name="task_update",
                    arguments=dict(step="submit",body="Build 735.",progress=None,continue_work=False))
        self.model.side_effect=[(agent_models.NativeTurn("Private draft.",timer),(20,4)),
                                (agent_models.NativeTurn("",submit),(20,4))]
        self.assertEqual(self.advance()["state"],"ready")
        self.worker.assert_not_called()
        self.assertEqual(self.advance()["decision"],"posted")
        self.assertEqual(local_status(json.loads(self.model.call_args.args[1])["previous_local_results"]),
                         dict(schedule_reminder=dict(ok=False)))
        self.worker.return_value.task.assert_called_once()
        self.assertEqual(self.worker.return_value.task.call_args.kwargs["body"],"Build 735.")
        self.assertNotIn("Private draft.",str(self.worker.mock_calls))
        self.assertEqual((self.model.call_count,self.row(goal)["step"]),(2,2))

    def test_reminder_uses_chosen_reason_and_keeps_result_private(self):
        reason="Build 735. Extract its number."
        goal=self.reminder(reason)
        self.model.side_effect=self.choose
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"The build number is 735.")
        self.assertEqual(self.runner.call_args.args[2],[reason])
        self.assertEqual(self.runner.call_count,2)
        self.worker.assert_not_called()

    def test_typed_work_stays_distinct_from_automatic_work(self):
        raw=encode(dict(studio_inputs={"service":{"max_micros":100}},studio_release={"publish":True}))
        method={"use:1":dict(source="input",contract=dict(input="string"),tool=dict(id="old"))}
        for goal in (self.assign(raw),self.reminder(raw)):
            row=self.row(goal)
            self.assertEqual(agent_studio_turn._typed(row),{})
            self.assertEqual(set(loop._authoring_menu(row,method,set())),{"author","revise:1"})
            self.assertEqual(set(loop._authoring_menu(row,method,{"old"})),{"author"})
            with patch.object(agent_authoring,"find_spec",return_value=None):
                self.assertEqual(loop._authoring_menu(row,method,set()),{})
        typed=self.row(self.a.goal("Read my input",args="build"))
        self.assertEqual(set(loop._authoring_menu(typed,method,set())),{"author","revise:1"})
        ordinary=self.row(self.a.goal("Read privately",text=raw))
        self.assertFalse(loop._authoring_menu(ordinary,{},set()))
        with self.a.store(write=True) as db:
            generation,config=agent_reminders.approval(db,self.a.actor)
            notification=loop.create_local_goal(db,self.a,dict(config,standing=generation,local_attention=True),
                                                "Consider mail","attention:one",brief=raw)
        self.assertFalse(loop._authoring_menu(self.row(notification),{},set()))
        self.runner.assert_not_called()

    def test_revision_help_matches_the_offered_operations(self):
        def check(revisions):
            tool=next(f for f in self.model.call_args.kwargs["functions"] if f["name"]=="work_tool")
            choices=tool["parameters"]["properties"]["choice"]["enum"]
            self.assertIn("author",choices)
            self.assertIn("use:1",choices)
            self.assertEqual("revise:1" in choices,revisions)
            self.assertEqual("revise" in tool["description"],revisions)

        self.approve(7)
        self.model.side_effect=self.choose
        goal=self.reminder("Build 735")
        self.assertEqual(self.a.run(goal=goal,steps=3)["state"],"ready")
        check(True)
        self.assertEqual(self.a.run(goal=goal,steps=2)["state"],"completed")
        check(False)
        self.model.side_effect=None
        self.model.return_value=agent_models.NativeTurn("Private answer."),(20,4)
        self.assertEqual(self.a.run(goal=self.a.goal("Read build",args="Build 271"))["state"],"completed")
        check(True)

    def test_assignment_and_reminder_revise_the_selected_private_version(self):
        first=self.a.author(dict(name="extract",purpose="Read a build number.",source="inert fixture",
            contract=dict(input="string",output="integer"),
            tests=[dict(input="Build 7",output=7),dict(input="Build 8",output=8)]),objective="Build")
        self.assertTrue(first["ok"])
        def revise(route,prompt,**kw):
            turn,usage=self.choose(route,prompt,**kw)
            packet=json.loads(prompt)
            if not packet["observations"]:
                key,=[k for k,v in packet["methods"].items() if v["name"]=="extract"]
                action=key.replace("use:","revise:")
                tool=next(f for f in kw["functions"] if f["name"]=="work_tool")
                self.assertIn(action,tool["parameters"]["properties"]["choice"]["enum"])
                turn.call["arguments"]["choice"]=action
            return turn,usage
        self.model.side_effect=revise
        self.assign()
        for _ in range(4):
            self.assertEqual(self.advance()["state"],"ready")
            self.worker.assert_not_called()
        self.assertEqual(self.advance()["decision"],"posted")
        goal=self.reminder("Build 735")
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"The build number is 735.")
        self.worker.return_value.task.assert_called_once()
        with self.a.store() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT id,personal,shared FROM agent_tools")],
                             [(first["id"],3,0)])
            self.assertEqual([tuple(r) for r in db.execute("SELECT version,parent FROM agent_tool_versions ORDER BY version")],
                             [(1,0),(2,1),(3,2)])
            history=[json.loads(r[0]) for r in db.execute(
                "SELECT result FROM agent_tool_runs WHERE phase='regression' ORDER BY version")]
            self.assertEqual([(r["version"],r["passed"],r["total"]) for r in history],[(2,2,2),(3,4,4)])

    def test_input_limit_uses_actual_utf8_bytes(self):
        row=self.row(self.assign())
        for n,allowed in ((16384,True),(16385,False)):
            self.assertEqual(bool(loop._authoring_menu(dict(row,brief="é"*n),{},set())),allowed)

    def test_short_allowance_never_offers_creation(self):
        self.approve(2)
        self.assign()
        self.model.return_value=agent_models.NativeTurn("No work needed."),(20,4)
        self.assertEqual(self.advance()["decision"],"work-retained")
        methods=next(f for f in self.model.call_args.kwargs["functions"] if f["name"]=="work_tool")
        self.assertNotIn("author",methods["parameters"]["properties"]["choice"]["enum"])
        self.runner.assert_not_called()
        self.worker.assert_not_called()

    def test_withdrawal_between_decision_and_authoring_stops_use(self):
        self.assign()
        self.model.side_effect=self.choose
        self.assertEqual(self.advance()["state"],"ready")
        self.assertEqual(self.advance("gone")["decision"],"stale")
        self.runner.assert_not_called()
        self.worker.assert_not_called()
        self.assertEqual(self.model.call_count,1)

    def test_revoked_standing_permission_blocks_pending_reminder_method(self):
        goal=self.reminder("Build 735")
        self.model.side_effect=self.choose
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        self.assertFalse(self.a.continuation(False)["enabled"])
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"held")
        self.runner.assert_not_called()
        self.assertEqual(self.model.call_count,1)

    def test_oversized_task_still_allows_an_answer_without_authoring(self):
        goal=self.assign("é"*17000)
        self.assertGreater(len(self.row(goal)["brief"].encode()),32768)
        self.model.return_value=agent_models.NativeTurn("No work needed."),(20,4)
        self.assertEqual(self.advance()["decision"],"work-retained")
        methods=next(f for f in self.model.call_args.kwargs["functions"] if f["name"]=="work_tool")
        self.assertNotIn("author",methods["parameters"]["properties"]["choice"]["enum"])
        self.runner.assert_not_called()
        self.worker.assert_not_called()

    def test_unavailable_runner_retries_the_same_choice_once_restored(self):
        goal=self.reminder("Build 735")
        self.model.side_effect=self.choose
        self.runner.side_effect=agent_wasm.RunnerUnavailable("No runner")
        self.assertEqual(self.a.run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.row(goal)["step"],1)
        self.runner.side_effect=self.measure
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"The build number is 735.")
        self.assertEqual(self.runner.call_args_list[0],self.runner.call_args_list[1])
        self.assertEqual(self.model.call_count,3)
        self.worker.assert_not_called()
