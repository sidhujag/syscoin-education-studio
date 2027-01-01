"""Bounded result-driven decisions, real isolated tools, offline receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_inference as ai, agent_iterative, agent_models
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.test_agent_tools import module
from tests.test_agent_authoring import DOUBLE, CASES

A, B = "llama:iterate-a", "llama:iterate-b"


def native_reply(action, body="Ready.", next="keep"):
    """Synthetic native provider output for explicit mechanical test actions."""
    if action=="answer":
        return agent_models.NativeTurn(body),(30,8)
    if action in ("clarify","decline"):
        name,key=("request_input","question") if action=="clarify" else ("stop_goal","reason")
        args={key:body}
    else:
        name,args="work_tool",dict(choice=action,text=body,next=next)
    return agent_models.NativeTurn("",dict(id="fixture-call",name=name,arguments=args)),(30,8)


def tool_options(kw, field):
    menu=next((t["parameters"]["properties"] for t in kw["functions"] if t["name"]=="work_tool"),{})
    return menu.get(field,{}).get("enum",[])



def method_inputs(body,name):
    methods=body["methods"]
    return {v["source"]:k for k,v in methods.items() if methods[v.get("same_method_as",k)]["name"]==name}


class Loops(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(name, side_effect=AssertionError("Offline only.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.a = Agent.create(self.path, "Worker")
        self.provider = self.enterContext(patch.object(agent_models, "complete"))
        self.grant(A)
        self.grant(B)

    def grant(self, route, **kw):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, **dict(dict(route=route, payer="own", calls=12, private=True), **kw))

    def goal(self, *, steps=5, budget=0, **kw):
        return self.a.goal("Compute the length and then double it.", text="Measure the provided value.",
            loop=dict(route=A, effort="low", steps=steps, budget_micros=budget), **kw)

    def response(self, action, text="Ready.", next="keep"):
        return native_reply(action,text,next)

    def tools(self):
        count = self.a.author(dict(name="count", purpose="Count a short ASCII value.",
                contract=dict(input="string", output="integer"),
                source=module("(i32.store8 (i32.const 32768) (i32.add (local.get 0) (i32.const 48))) (i32.const 1)"),
                tests=[dict(input="a", output=1), dict(input="xx", output=2)]), objective="Length")
        double = self.a.author(dict(name="double", purpose="Double one digit.", contract=dict(input="integer", output="integer"),
                source=DOUBLE, tests=CASES), objective="Double")
        self.assertTrue(count["ok"], count)
        self.assertTrue(double["ok"], double)
        return count, double

    def test_result_changes_tool_and_model_on_restart(self):
        self.tools()
        self.a.remember("Unrelated private notebook entry.")
        self.grant("llama:other-payer", payer="elsewhere")
        self.grant("llama:higher-ceiling", calls=20)
        goal = self.goal(args="abcd")
        seen = []
        def model(route,prompt,**kw):
            body = json.loads(prompt)
            options = tool_options(kw,"next")
            self.assertNotIn("llama:other-payer/low", options)
            self.assertNotIn("llama:higher-ceiling/low", options)
            self.assertNotIn("Unrelated private notebook entry.", prompt)
            self.assertNotIn("abcd", prompt)
            seen.append((route, body["observations"]))
            if len(seen)==1:
                self.assertEqual(route,A)
                choice = next(k for k,v in body["methods"].items() if v["name"]=="count" and v["source"]=="input")
                return self.response(choice, next=B+"/low")
            if len(seen)==2:
                self.assertEqual(route,B)
                self.assertEqual(body["observations"][0]["value"],4)
                choice = next(k for k,v in body["methods"].items() if v["name"]=="double"
                              and v["source"]==body["observations"][0]["source"])
                return self.response(choice)
            self.assertEqual(route,B)
            self.assertEqual([v["value"] for v in body["observations"]],[4,8])
            return self.response("answer", "8")
        self.provider.side_effect = model
        self.assertEqual(self.a.run(goal=goal, decide=True)["state"],"ready")
        self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        result = Agent(self.path).run(goal=goal,steps=8)
        self.assertEqual((result["state"],result.get("text")),("completed","8"),result)
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual(self.provider.call_count,3)
        with self.a.store() as db:
            runs = list(db.execute("SELECT route,payer,scope FROM agent_model_runs"))
            self.assertEqual([tuple(r) for r in runs],[(A,"own","private"),(B,"own","private"),(B,"own","private")])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(DISTINCT root) FROM agent_model_steps WHERE goal=?", (goal,)).fetchone()[0],1)
            self.assertEqual({r[0] for r in db.execute("SELECT task FROM agent_model_steps WHERE goal=?", (goal,))},
                             {"iteration", "tool"})
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_preferences WHERE objective!=''").fetchone()[0],0)
            from studio import agent_outcomes, client_expenses
            objective = client_expenses.objective_id("Compute the length and then double it.")
            (_, attempt), = agent_outcomes.attempts(db, self.a.actor, objective)
            self.assertTrue(attempt.delivered)
            self.assertFalse(attempt.eligible)
            self.assertEqual(len(attempt.costs),5)

    def test_recent_input_survives_large_results_without_history(self):
        tool=self.a.author(dict(name="shorten",purpose="Drop the final ASCII character.",
            contract=dict(input="string",output="string"),
            source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (i32.sub (local.get 0) (i32.const 1))"),
            tests=[dict(input="red",output="re"),dict(input="blue",output="blu")]),objective="Shorten")
        self.assertTrue(tool["ok"],tool)
        raw="Survey station. "*250
        goal=self.goal(args=raw,steps=9)
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            n=self.provider.call_count
            sources=method_inputs(body,"shorten")
            if n==4:
                self.assertNotIn("local_recall",[f["name"] for f in kw["functions"]])
                self.assertNotIn("result:1",[v["source"] for v in body["observations"]])
            if n<=4:
                return self.response(sources[("input","result:1","result:3","result:1")[n-1]])
            self.assertEqual(body["observations"][-1]["value"],raw[:-2])
            return self.response("answer","Verified.")
        self.provider.side_effect=choose
        self.assertEqual(self.a.run(goal=goal,steps=9)["state"],"completed")
        self.assertEqual(self.provider.call_count,5)

    def test_many_inputs_share_tool_descriptions_and_keep_exact_choices(self):
        self.a.memory(enabled=True)
        self.grant(A,calls=20)
        raw='"'*4096
        names=[str(i)+'"'*71 for i in range(6)]
        for name in names:
            tool=self.a.author(dict(name=name,purpose='"'*240,contract=dict(input="string",output="string"),
                source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (i32.sub (local.get 0) (i32.const 1))"),
                tests=[dict(input="ab",output="a"),dict(input="xyz",output="xy")]),objective="Shorten")
            self.assertTrue(tool["ok"],tool)
        goal=self.a.goal('"'*4000,text='"'*59000,args=raw,
                         loop=dict(route=A,effort="low",steps=32,budget_micros=0))
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertLessEqual(len(prompt.encode()),ai.PROMPT_BYTES)
            n=self.provider.call_count-1
            uses={k:v for k,v in body["methods"].items() if k.startswith("use:")}
            self.assertCountEqual(uses,[k for k in tool_options(kw,"choice") if k.startswith("use:")])
            originals={k:v for k,v in uses.items() if v["source"]=="input"}
            self.assertCountEqual([v["name"] for v in originals.values()],names)
            for v in uses.values():
                if v["source"]=="input":
                    self.assertEqual((v["purpose"],v["contract"]),('"'*240,dict(input="string",output="string")))
                else:
                    self.assertEqual(set(v),{"source","same_method_as"})
                    self.assertIn(v["same_method_as"],originals)
            menu=method_inputs(body,names[n%len(names)])
            if n==13:
                self.assertNotIn("result:1",menu)
                return agent_models.NativeTurn("",dict(id="read",name="local_recall",
                    arguments=dict(query="",cursor="",open=[f"work:{goal}:1"]))),(30,8)
            if n==14:
                return self.response(menu["result:1"])
            if n==15:
                self.assertEqual(body["observations"][-1]["value"],raw[:-2])
                return self.response("answer","Verified.")
            return self.response(menu[f"result:{2*n-1}" if n else "input"])
        self.provider.side_effect=choose
        self.assertEqual(self.a.run(goal=goal,steps=26)["state"],"ready")
        self.assertEqual(Agent(self.path).run(goal=goal,steps=6)["state"],"completed")

    def test_private_authoring_is_a_separate_resumable_choice(self):
        from studio import agent_wasm
        from tests.test_agent_authoring import program
        goal = self.goal(args=4,steps=5)
        seen=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            actions=tool_options(kw,"choice")
            seen.append(actions)
            if len(seen)==1:
                self.assertIn("author",actions)
                self.assertFalse(body["methods"])
                return self.response("author",program())
            if len(seen)==2:
                self.assertEqual(body["observations"],[dict(source="result:1",tool="seats",authored=True,
                    name="seats",version=1,ok=True,passed=2,total=2)])
                self.assertNotIn(DOUBLE,prompt)
                use,=[k for k,v in body["methods"].items() if v["name"]=="seats"]
                return self.response(use)
            self.assertEqual(body["observations"][-1]["value"],8)
            return self.response("answer","8")
        self.provider.side_effect=model
        start=self.a.run(goal=goal,steps=1)
        self.assertIn("author",seen[0])
        self.assertEqual(start["state"],"ready")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0],0)
            self.assertNotIn(DOUBLE,db.execute("SELECT value FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0])
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
            with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
                with self.assertRaises(RuntimeError):
                    Agent(self.path).run(goal=goal,steps=1)
            self.assertEqual(sandbox.call_count,1)
            self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(sandbox.call_count,1)
            self.assertEqual(Agent(self.path).run(goal=goal,steps=4)["text"],"8")
            self.assertEqual(sandbox.call_count,2)
        self.assertEqual(self.provider.call_count,3)
        with self.a.store() as db:
            self.assertEqual(list(db.execute("SELECT phase FROM agent_tool_runs ORDER BY rowid"))[0][0],"author")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_steps WHERE goal=? AND task='tool'",(goal,)).fetchone()[0],2)

    def _incumbent_tally_methods(self):
        for i in range(6):
            tool=self.a.author(dict(name=f"add{i}",purpose="Compute a tally increment.",
                contract=dict(input="integer",output="integer"),
                source=module(f"(i32.store8 (i32.const 32768) (i32.add (i32.load8_u (i32.const 0)) (i32.const {i}))) (i32.const 1)"),
                tests=[dict(input=1,output=1+i),dict(input=2,output=2+i)]),objective="Tally")
            self.assertTrue(tool["ok"])

    def test_goal_authored_version_stays_in_bounded_menu_across_reconsideration(self):
        from tests.test_agent_authoring import program
        self._incumbent_tally_methods()
        goal=self.a.goal("Compute twice the tally.",text="Measure the provided value.",args=4,
                         loop=dict(route=A,effort="low",steps=7,budget_micros=0))
        offered=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            if not body["observations"]:
                return self.response("author",program(name="multiply",purpose="Double one digit."))
            if "value" in body["observations"][-1]:
                return self.response("answer",str(body["observations"][-1]["value"]))
            offered.append([v["name"] for v in body["methods"].values()])
            if len(offered)==1:
                return self.response("reconsider")
            action=next((k for k,v in body["methods"].items() if v["name"]=="multiply"),None)
            return self.response(action) if action else self.response("clarify","Cannot find the method.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=2)["state"],"ready")
        self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        result=Agent(self.path).run(goal=goal,steps=4)
        self.assertEqual(len(offered),2)
        self.assertTrue(all(len(menu)==6 and "multiply" in menu for menu in offered),offered)
        self.assertEqual(result["text"],"8")
        self.assertEqual(self.provider.call_count,4)
        with self.a.store() as db:
            rows=[tuple(r) for r in db.execute("SELECT phase,name FROM agent_tool_runs r JOIN agent_tools t ON t.id=r.tool ORDER BY r.rowid")]
            self.assertEqual(rows.count(("author","multiply")),1)
            self.assertEqual([r for r in rows if r[0]=="run"],[("run","multiply")])

    def test_goal_authorship_does_not_elevate_a_replaced_version(self):
        from tests.test_agent_authoring import program
        self._incumbent_tally_methods()
        goal=self.a.goal("Compute twice the tally.",args=4,
                         loop=dict(route=A,effort="low",steps=5,budget_micros=0))
        self.provider.return_value=self.response("author",program(name="multiply",purpose="Double one digit."))
        self.assertEqual(self.a.run(goal=goal,steps=2)["state"],"ready")
        replacement=self.a.author(dict(name="multiply",purpose="Double one digit.",
            contract=dict(input="integer",output="integer"),source=DOUBLE+" ",
            tests=[dict(input=2,output=4),dict(input=4,output=8)]),objective="Other work")
        self.assertTrue(replacement["ok"])
        self.assertEqual(replacement["version"],2)
        offered=[]
        def finish(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertEqual(body["observations"][0]["version"],1)
            offered.extend(v["name"] for v in body["methods"].values())
            return self.response("answer","Keep the result private.")
        self.provider.side_effect=finish
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"Keep the result private.")
        self.assertEqual(set(offered),{f"add{i}" for i in range(6)})
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)

    def test_private_revision_does_not_run_or_replace_an_observed_tool(self):
        from tests.test_agent_authoring import program
        _,double=self.tools()
        goal=self.goal(args=4,steps=3)
        revised=program(name="double",purpose="Double one digit.",tests=[dict(input=2,output=4),dict(input=4,output=8)])
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            actions=tool_options(kw,"choice")
            if not body["observations"]:
                use,=[k for k,v in body["methods"].items() if v["name"]=="double"]
                self.assertIn(use.replace("use:","revise:"),actions)
                return self.response(use.replace("use:","revise:"),revised)
            self.assertTrue(body["observations"][0]["ok"])
            self.assertEqual(body["observations"][0]["version"],2)
            self.assertNotIn("author",actions)
            return self.response("answer","Revision tested.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=4)["text"],"Revision tested.")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT personal FROM agent_tools WHERE id=?",(double["id"],)).fetchone()[0],2)

        goal=self.goal(args=4,steps=5)
        def observe(route,prompt,**kw):
            body=json.loads(prompt)
            use,=[k for k,v in body["methods"].items() if v["source"]=="input" and v["name"]=="double"]
            actions=tool_options(kw,"choice")
            if not body["observations"]:
                return self.response(use)
            self.assertIn("author",actions)
            self.assertNotIn(use.replace("use:","revise:"),actions)
            self.assertEqual(body["observations"][0]["value"],8)
            return self.response("answer","8")
        self.provider.side_effect=observe
        self.assertEqual(self.a.run(goal=goal,steps=5)["text"],"8")

    def test_authoring_obeys_loop_grant_and_remaining_steps(self):
        from tests.test_agent_authoring import program
        from studio import agent_wasm
        goal=self.goal(args=4,steps=2)
        def short(route,prompt,**kw):
            self.assertNotIn("author",tool_options(kw,"choice"))
            return self.response("answer","Proceed without authoring.")
        self.provider.side_effect=short
        self.assertEqual(self.a.run(goal=goal)["text"],"Proceed without authoring.")
        self.provider.side_effect=None
        self.provider.return_value=self.response("author",program())
        goal=self.goal(args=4,steps=3)
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        with self.a.store(write=True) as db:
            ai.revoke(db,self.a.actor,A)
            ai.grant(db,self.a.actor,route=A,payer="own",calls=12,private=True)
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No stale authorization.")) as sandbox:
            self.assertEqual(Agent(self.path).run(goal=goal)["state"],"held")
        sandbox.assert_not_called()
        self.assertEqual(self.provider.call_count,2)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0],0)

    def test_failed_authoring_reports_tests_without_a_callable_method(self):
        from tests.test_agent_authoring import program
        goal=self.goal(args=4,steps=3)
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            if not body["observations"]:
                return self.response("author",program(tests=[dict(input=1,output=3),dict(input=2,output=4)]))
            self.assertFalse(body["observations"][0]["ok"])
            self.assertEqual(body["observations"][0]["passed"],1)
            self.assertFalse(body["methods"])
            return self.response("answer","No tested tool.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=3)["text"],"No tested tool.")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT state FROM agent_tool_versions").fetchone()[0],"failed")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_steps WHERE goal=? AND task='tool'",(goal,)).fetchone()[0],1)

    def test_budget_and_terminal_step(self):
        route = "openai:local-stub"
        self.enterContext(patch.dict(os.environ, {"ITERATE_TEST_MODEL":"synthetic-private-key-12345"}))
        self.grant(route, key_env="ITERATE_TEST_MODEL", input_rate=1000, output_rate=1000,
                   budget_micros=100000, efforts=["low"])
        goal = self.a.goal("Bounded test.", loop=dict(route=route, effort="low", steps=2, budget_micros=0))
        result = self.a.run(goal=goal)
        self.assertEqual(result["state"],"held",result)
        self.provider.assert_not_called()

    def test_route_guidance_fits_with_a_full_input_page(self):
        route="openai:local-stub"
        self.enterContext(patch.dict(os.environ, {"ITERATE_TEST_MODEL":"synthetic-private-key-12345"}))
        self.grant(route,key_env="ITERATE_TEST_MODEL",input_rate=4,output_rate=5,
                   budget_micros=100000,calls=2,efforts=["low"])
        goal=self.a.goal("Check counts.",loop=dict(route=route,effort="low",steps=4,budget_micros=100000))
        self.provider.return_value=native_reply("clarify","Send the rows.")
        question=self.a.run(goal=goal,steps=1)
        self.a.provide(goal,'"x"'*19000,question_id=question["question_id"])
        self.provider.return_value=native_reply("answer","Checked the visible rows.")
        result=Agent(self.path).run(goal=goal)
        self.assertEqual(result["state"],"completed",result)
        packet=self.provider.call_args.args[1]
        self.assertLessEqual(len(packet.encode()),64000)
        self.assertTrue(json.loads(packet)["observations"][-1]["excerpt"])
        guide=self.provider.call_args.kwargs["instructions"]
        hints=json.loads(next(line for line in guide.splitlines() if line.startswith('{"affordable_now"')))
        self.assertEqual(hints["last_call_now"],[route])
        self.assertEqual(hints["affordable_now"][route],1)
        self.assertIn(route,hints["goal_affordable_next"])
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual(self.provider.call_count,2)

    def test_aggregate_spend_reservation_holds_followup(self):
        route = "openai:local-stub"
        self.enterContext(patch.dict(os.environ, {"ITERATE_TEST_MODEL":"synthetic-private-key-12345"}))
        self.grant(route,key_env="ITERATE_TEST_MODEL",input_rate=1000,output_rate=1000,
                   budget_micros=100000,efforts=["low"])
        # This synthetic allowance admits one actual native packet, not two.
        goal = self.a.goal("Bounded aggregate test.", loop=dict(route=route,effort="low",steps=2,budget_micros=6000))
        def choose(route_,prompt,**kw):
            flags = json.loads(prompt)["goal_affordable_next"]
            self.assertEqual(flags[route], 0)
            self.assertEqual(flags[A], 1)
            # Even ignoring the hint cannot overspend the goal.
            return self.response("reconsider")
        self.provider.side_effect = choose
        self.assertEqual(self.a.run(goal=goal)["state"], "ready")
        held = Agent(self.path).run(goal=goal)
        self.assertEqual(held["state"],"held",held)
        self.assertIn("spend allowance",held["reason"])
        self.provider.assert_called_once()
        with self.a.store() as db:
            reserve, = db.execute("SELECT reserve FROM agent_model_runs").fetchone()
            self.assertGreater(reserve,3000)
            self.assertLessEqual(reserve,6000)
            print("AGGREGATE_RESERVATION",reserve,flush=True)

    def test_aggregate_5000_cap_holds_before_provider(self):
        route = "openai:local-stub"
        self.enterContext(patch.dict(os.environ, {"ITERATE_TEST_MODEL":"synthetic-private-key-12345"}))
        self.grant(route,key_env="ITERATE_TEST_MODEL",input_rate=1000,output_rate=1000,
                   budget_micros=100000,efforts=["low"])
        goal = self.a.goal("Bounded aggregate test.", loop=dict(route=route,effort="low",steps=2,budget_micros=5000))
        held = Agent(self.path).run(goal=goal)
        self.assertEqual(held["state"],"held",held)
        self.assertIn("spend allowance",held["reason"])
        self.provider.assert_not_called()
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)

    def test_lost_model_checkpoint_uses_exact_receipt(self):
        goal = self.goal(steps=2)
        self.provider.return_value = self.response("reconsider",next=B+"/low")
        with patch.object(agent_iterative.Iterative, "_commit", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                self.a.run(goal=goal)
        self.assertEqual(self.provider.call_count,1)
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"ready")
        self.assertEqual(self.provider.call_count,1)
        self.provider.return_value = self.response("answer","Done.")
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"Done.")
        self.assertEqual(self.provider.call_count,2)

    def test_lost_tool_checkpoint_reuses_pure_receipt(self):
        self.tools()
        goal = self.goal(args="abc")
        def choice(route,prompt,**kw):
            selected = next(k for k,v in json.loads(prompt)["methods"].items() if v["name"]=="count")
            return self.response(selected)
        self.provider.side_effect = choice
        self.assertEqual(self.a.run(goal=goal)["state"],"ready")
        with patch.object(agent_iterative.Iterative, "_commit", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                self.a.run(goal=goal)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"ready")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
        self.provider.assert_called_once()

    def test_competing_worker_and_pause_recover_same_decision(self):
        goal = self.goal(steps=2)
        def interrupted(route,prompt,**kw):
            self.assertEqual(Agent(self.path).run(goal=goal)["state"],"busy")
            self.a.pause()
            return self.response("reconsider",next=B+"/low")
        self.provider.side_effect = interrupted
        result = self.a.run(goal=goal)
        self.assertEqual(result["state"],"interrupted",result)
        self.a.resume()
        self.assertEqual(self.a.run(goal=goal)["state"],"ready")
        self.provider.assert_called_once()
        self.provider.side_effect = None
        self.provider.return_value = self.response("answer","Recovered.")
        self.assertEqual(self.a.run(goal=goal)["text"],"Recovered.")
        self.assertEqual(self.provider.call_count,2)

    def test_unoffered_action_never_runs_a_tool(self):
        self.tools()
        goal = self.goal(args="abc")
        self.provider.return_value = self.response("publish")
        result = self.a.run(goal=goal)
        self.assertEqual(result["state"],"failed",result)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)
        self.provider.assert_called_once()

    def test_changed_tool_never_executes_saved_plan(self):
        from studio import agent_tools
        count, _ = self.tools()
        goal = self.goal(args="abc")
        def choice(route,prompt,**kw):
            selected = next(k for k,v in json.loads(prompt)["methods"].items() if v["name"]=="count")
            return self.response(selected)
        self.provider.side_effect = choice
        self.assertEqual(self.a.run(goal=goal)["state"],"ready")
        with self.a.store(write=True) as db:
            agent_tools.withdraw(db,self.a.actor,count["id"],count["version"],now=1,reason="Withdraw review.")
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"held")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)
        self.provider.assert_called_once()

    def test_total_steps_bound_and_no_repeated_answer(self):
        goal = self.goal(steps=2)
        def model(route,prompt,**kw):
            options = tool_options(kw,"choice")
            if self.provider.call_count==1:
                self.assertIn("reconsider",options)
                return self.response("reconsider",next=B+"/low")
            self.assertEqual(route,B)
            self.assertNotIn("reconsider",options)
            self.assertFalse(any(k.startswith("use:") for k in options))
            return self.response("answer","Finished")
        self.provider.side_effect = model
        self.assertEqual(self.a.run(decide=True,steps=10)["text"],"Finished")
        self.assertEqual(self.a.run(goal=goal,steps=10)["text"],"Finished")
        self.assertEqual(self.provider.call_count,2)

    def test_unknown_receipt_never_reissued(self):
        goal = self.goal()
        self.provider.side_effect = TimeoutError("offline")
        first = self.a.run(goal=goal)
        self.assertEqual(first["state"],"unknown",first)
        self.assertEqual(Agent(self.path).run()["state"],"idle")
        retry = Agent(self.path).run(goal=goal,decide=True)
        self.assertEqual((retry["state"],retry["request_id"]),("unknown",first["request_id"]))
        self.provider.assert_called_once()

    def test_revoked_route_never_reselects_and_restore_drops_permission(self):
        goal = self.goal()
        self.provider.return_value = self.response("reconsider",next=B+"/low")
        self.assertEqual(self.a.run(goal=goal)["state"],"ready")
        self.grant(B)  # Replacement grant has a fresh generation.
        self.assertEqual(Agent(self.path).run(goal=goal)["state"],"held")
        self.provider.assert_called_once()
        archive = self.path.parent / "archive.json"
        self.a.export(archive)
        restored = Agent.restore(self.path.parent / "restored", archive)
        self.assertEqual(restored.run(goal=goal)["state"],"held")
        self.provider.assert_called_once()

    def test_independent_grading_is_not_available_for_composite_goals(self):
        goal = self.goal(steps=1)
        for worker in (self.a, Agent(self.path)):
            with self.assertRaisesRegex(ValueError,"composite iterative goal"):
                worker.evaluate(goal, reviewer="independent", check_id="check", expected="Done.")
        self.provider.assert_not_called()
        self.provider.return_value = self.response("answer","Done.")
        self.assertEqual(self.a.run(goal=goal)["state"],"completed")
        archive = self.path.parent / "completed-loop.json"
        self.a.export(archive)
        restored = Agent.restore(self.path.parent / "completed-restore",archive)
        with self.assertRaisesRegex(ValueError,"composite iterative goal"):
            restored.evaluate(goal,reviewer="independent",check_id="check",expected="Done.")
        with restored.store() as db:
            from studio import agent_outcomes, client_expenses
            objective = client_expenses.objective_id("Compute the length and then double it.")
            (_, attempt), = agent_outcomes.attempts(db, restored.actor, objective)
            self.assertTrue(attempt.delivered)
            self.assertFalse(attempt.eligible)

    def test_mode_cannot_widen_context(self):
        for options in (dict(context="minimal"), dict(memories=[self.a.remember("Only selected")]),
                        dict(exact=True),dict(contacts={"coordinator":"Can you help?"}),dict(local_only=True),dict(tool="auto")):
            with self.assertRaises(ValueError):
                self.goal(**options)
        self.provider.assert_not_called()

    def test_unarmed_lease_cannot_run_loop_or_block_ordinary_goals(self):
        goal = self.goal(steps=2)
        ordinary = self.a.goal("Which package?", text="stdio")
        # Previous workers poll the old ready states. A named invocation
        # tries to acquire the old generic lease before reserving inference.
        with self.a.store(write=True) as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?", (goal,)).fetchone()[0],
                             agent_iterative.READY)
            self.assertEqual(db.execute("""SELECT id FROM goals WHERE state IN ('ready','routing')
                ORDER BY rowid LIMIT 1""").fetchone()[0], ordinary)
            with self.assertRaisesRegex(sqlite3.IntegrityError,"compatible worker"):
                db.execute("UPDATE goals SET lease='old-worker',deadline=123 WHERE id=?", (goal,))
            db.execute("UPDATE goals SET lease='old-worker',deadline=123 WHERE id=?", (ordinary,))
            db.execute("UPDATE goals SET lease='',deadline=0 WHERE id=?", (ordinary,))
        self.assertEqual(self.a.inspect()["goals"][0]["state"], "ready")
        self.provider.return_value = self.response("reconsider")
        self.assertEqual(self.a.run(decide=True)["state"],"ready")
        with self.a.store(write=True) as db:
            self.assertEqual(db.execute("SELECT claim FROM agent_goal_loops WHERE goal=?", (goal,)).fetchone()[0], "")
            with self.assertRaisesRegex(sqlite3.IntegrityError,"compatible worker"):
                db.execute("UPDATE goals SET lease='another-old-worker',deadline=123 WHERE id=?", (goal,))
        self.a.pause()
        self.a.resume(recover=True)
        self.provider.return_value = self.response("answer","Done.")
        self.assertEqual(Agent(self.path).run(goal=goal)["text"],"Done.")
        self.provider.return_value = ("stdio",(1,1))
        self.assertEqual(self.a.run(goal=ordinary)["text"],"stdio")
        self.assertEqual(self.provider.call_count,3)
        self.assertEqual(self.provider.call_args.args[0],"local:extractive")

    def test_ordinary_and_iterative_archives_share_one_format_without_loop_authority(self):
        ordinary = self.a.goal("Regular task",text="stdio")
        normal_archive = self.path.parent / "normal.json"
        self.a.export(normal_archive)
        self.assertEqual(json.loads(normal_archive.read_text())["data"]["format"],"studio.agent/2")
        copy = Agent.restore(self.path.parent / "ordinary-device", normal_archive)
        self.assertEqual(copy.inspect()["goals"][0]["id"], ordinary)
        goal = self.goal(steps=2)
        archive = self.path.parent / "loop.json"
        self.a.export(archive)
        self.assertEqual(json.loads(archive.read_text())["data"]["format"],"studio.agent/2")
        restored = Agent.restore(self.path.parent / "new-device", archive)
        with restored.store(write=True) as db:
            self.assertIsNone(agent_iterative.policy(db, goal))
            with self.assertRaisesRegex(sqlite3.IntegrityError,"compatible worker"):
                db.execute("UPDATE goals SET lease='old-worker',deadline=123 WHERE id=?", (goal,))
        self.assertEqual(restored.run(goal=goal)["state"],"held")
        self.provider.return_value = ("stdio",(1,1))
        self.assertEqual(restored.run(goal=ordinary)["state"],"completed")
        self.provider.assert_called_once()
        self.assertEqual(self.provider.call_args.args[0],"local:extractive")

    def test_transfer_keeps_terminal_loop_status_and_reason_without_authority(self):
        terminal = {}
        for action, detail, state in (("clarify", "Which report should I read?", "help"),
                ("decline", "The original evidence is missing.", "help"),
                ("unoffered", "Invalid response.", "failed")):
            goal = self.goal(steps=2)
            self.provider.return_value = self.response(action, detail)
            result = self.a.run(goal=goal)
            self.assertEqual(result["state"], state)
            terminal[goal] = (state, result["reason"])
        done = self.goal(steps=1)
        self.provider.return_value = self.response("answer", "Completed work.")
        completed = self.a.run(goal=done)
        pending = self.goal(steps=2)
        uncertain = self.goal(steps=2)
        self.provider.side_effect = TimeoutError("Offline synthetic uncertainty.")
        unknown = self.a.run(goal=uncertain)
        self.assertEqual(unknown["state"], "unknown")
        self.provider.reset_mock(side_effect=True)
        self.provider.side_effect = AssertionError("No inference authority on this device.")
        archive = self.path.parent / "terminal-loops.json"
        self.a.export(archive)
        restored = Agent.restore(self.path.parent / "terminal-device", archive)
        self.assertEqual(restored.continuation(), {"enabled": False})
        snapshot = {goal["id"]: goal for goal in restored.inspect()["goals"]}
        for goal, expected in terminal.items():
            with self.subTest(expected=expected):
                result = restored.run(goal=goal)
                self.assertEqual((result["state"], result["reason"]), expected)
                actual = snapshot[goal]
                self.assertEqual((actual["state"], actual["reason"]), expected)
        self.assertEqual(snapshot[done]["state"], "completed")
        self.assertEqual(restored.run(goal=done), completed)
        self.assertEqual(snapshot[pending]["state"], "held")
        self.assertEqual(restored.run(goal=pending)["state"], "held")
        self.assertEqual(snapshot[uncertain]["state"], "unknown")
        self.assertEqual(restored.run(goal=uncertain)["request_id"], unknown["request_id"])
        with restored.store() as db:
            for goal in snapshot:
                self.assertIsNone(agent_iterative.policy(db, goal))
        self.assertEqual(restored.run()["state"], "idle")
        self.provider.assert_not_called()

    def test_menu_limits_valid_methods_not_invalid_ranked_readers(self):
        from tests.test_agent_tools import copy_tool
        echo = self.a.author(dict(copy_tool(),tests=[dict(input="one",output="one"),
            dict(input="two",output="two")]),objective="Return value")
        self.assertTrue(echo["ok"],echo)
        for i in range(6):
            label = f"field{i}"
            examples = [dict(input=f"a {label}[north]!",output="north"),
                        dict(input=f"b:{label}[west]?",output="west")]
            reader = self.a.synthesize(f"Reader {i}",examples,purpose="Read field direction.",objective=f"Reader {i}")
            self.assertTrue(reader["ok"],reader)
        row = dict(objective="Read field direction.",brief="",tool="",phase="iterate")
        value = "Plain text without any qualified field."
        with self.a.store() as db:
            cards = agent_iterative._current_tools(db,self.a.actor)
            offered = agent_iterative._menu(row,cards,{"input":value})
            self.assertEqual([item["tool"]["name"] for item in offered.values()],["echo"])


class IterativeHandoffs(TestCase):
    hosted=False
    grant=Loops.grant
    goal=Loops.goal
    response=Loops.response

    def setUp(self):
        if self.hosted:
            from studio.agent_store import Slot
            directory=operator_directory(self)
            key=os.urandom(32)
            path=Slot(directory,"loop-handoff",key)
            def cold():
                return Agent(Slot(directory,"loop-handoff",key))
            self.cold=cold
        else:
            for name in ("socket.socket.connect","socket.getaddrinfo"):
                self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
            path=Path(self.enterContext(TemporaryDirectory()))/"worker"
            self.cold=lambda:Agent(path)
        self.a=Agent.create(path,"Worker")
        self.provider=self.enterContext(patch.object(agent_models,"complete"))
        self.grant(A); self.grant(B)
        self.provider.return_value=self.response("answer","Ready.")

    def row(self,goal):
        with self.a.store() as db:
            # Both selecting the unclaimed marker and adopting it consume
            # the same existing one-use loop trigger's claim immediately.
            self.assertEqual(db.execute("SELECT claim FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0],"")
            return tuple(db.execute("SELECT state,phase,step,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone())

    def _interrupted(self,*,named,pause):
        goal=self.goal(steps=2)
        ordinary=agent_decisions.agent_local.run
        entered,release=Event(),Event()
        def delay(*args,**kwargs):
            self.assertTrue(kwargs["preclaim"])
            self.assertEqual(kwargs["selection"] is None,named)
            self.assertEqual(self.row(goal)[3:],(kwargs["preclaim"],0))
            entered.set(); self.assertTrue(release.wait(15))
            return ordinary(*args,**kwargs)
        with patch.object(agent_decisions.agent_local,"run",side_effect=delay),ThreadPoolExecutor(1) as pool:
            stale=pool.submit(self.cold().run,decide=True,**({"goal":goal} if named else {}))
            try:
                self.assertTrue(entered.wait(15))
                if pause:
                    self.cold().pause()
                self.cold().resume(recover=True)
            finally:
                release.set()
            self.assertEqual(stale.result(15)["state"],"interrupted")
        self.provider.assert_not_called()
        self.assertEqual(self.row(goal),(agent_iterative.READY,"iterate",0,"",0))
        self.assertEqual(self.cold().run(goal=goal)["text"],"Ready.")
        self.provider.assert_called_once()
        self.assertEqual(self.row(goal)[3:],("",0))

    def test_automatic_pause_fences_selected_loop(self):
        self._interrupted(named=False,pause=True)

    def test_named_pause_fences_selected_loop(self):
        self._interrupted(named=True,pause=True)

    def test_automatic_recover_fences_selected_loop(self):
        self._interrupted(named=False,pause=False)

    def test_named_recover_fences_selected_loop(self):
        self._interrupted(named=True,pause=False)

    def test_newer_named_loop_selection_supersedes_same_unclaimed_step(self):
        goal=self.goal(steps=2)
        old=agent_decisions._decide(self.a,"","","",None,True,scheduled=True)
        before=self.row(goal)
        newer=agent_decisions._decide(self.cold(),goal,"","",None,True,scheduled=True)
        live=self.row(goal)
        self.assertEqual(before[:3],live[:3])
        self.assertNotEqual(old.preclaim,newer.preclaim)
        self.assertEqual(live[3:],(newer.preclaim,0))
        with patch.object(agent_decisions,"_decide",return_value=old):
            self.assertEqual(self.cold().run(decide=True)["state"],"interrupted")
        self.assertEqual(self.row(goal),live)
        self.provider.assert_not_called()
        with patch.object(agent_decisions,"_decide",return_value=newer):
            self.assertEqual(self.cold().run(goal=goal,decide=True)["text"],"Ready.")
        self.provider.assert_called_once()

    def test_abandoned_loop_marker_does_not_block_named_recovery(self):
        goal=self.goal(steps=2)
        old=agent_decisions._decide(self.a,"","","",None,True,scheduled=True)
        self.assertEqual(self.row(goal)[3:],(old.preclaim,0))
        done=self.cold().run(goal=goal)
        self.assertEqual(done["text"],"Ready.")
        with patch.object(agent_decisions,"_decide",return_value=old):
            self.assertEqual(self.cold().run(decide=True),done)
        self.provider.assert_called_once()
        self.assertEqual(self.row(goal)[3:],("",0))

    def test_duplicate_loop_driver_cannot_release_live_adopted_token(self):
        goal=self.goal(steps=2)
        handoff=agent_decisions._decide(self.a,"","","",None,True,scheduled=True)
        entered,release=Event(),Event()
        def answer(*args,**kwargs):
            row=self.row(goal)
            self.assertEqual(row[3],handoff.preclaim)
            self.assertGreater(row[4],agent_decisions.agent_local.now())
            entered.set(); self.assertTrue(release.wait(15))
            return self.response("answer","Ready.")
        self.provider.side_effect=answer
        with patch.object(agent_decisions,"_decide",return_value=handoff),ThreadPoolExecutor(1) as pool:
            running=pool.submit(self.cold().run,decide=True)
            try:
                self.assertTrue(entered.wait(15))
                active=self.row(goal)
                self.assertEqual(self.cold().run(decide=True)["state"],"busy")
                self.assertEqual(self.row(goal),active)
            finally:
                release.set()
            self.assertEqual(running.result(15)["text"],"Ready.")
        self.provider.assert_called_once()
        self.assertEqual(self.row(goal)[3:],("",0))

    def test_disallowed_named_route_cannot_replace_unclaimed_loop(self):
        goal=self.goal(steps=2)
        handoff=agent_decisions._decide(self.a,"","","",None,True,scheduled=True)
        original=self.row(goal)
        self.assertEqual(self.cold().run(goal=goal,decide=True,route=B)["state"],"held")
        self.assertEqual(self.row(goal),original)
        self.provider.assert_not_called()
        with patch.object(agent_decisions,"_decide",return_value=handoff):
            self.assertEqual(self.cold().run(decide=True)["text"],"Ready.")
        self.provider.assert_called_once()
        self.assertEqual(self.provider.call_args.args[0],A)


    def selected_pure_goal(self):
        tool,_=Loops.tools(self)
        goal=self.goal(steps=3,args="abc")
        def choose(route,prompt,**kw):
            action=next(k for k,v in json.loads(prompt)["methods"].items() if v["name"]=="count")
            return self.response(action)
        self.provider.side_effect=choose
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(self.row(goal),(agent_iterative.READY,"iterate_tool",1,"",0))
        return goal,tool

    def pure_evidence(self,goal):
        with self.a.store() as db:
            return (
                list(map(tuple,db.execute("SELECT * FROM checkpoints WHERE goal=? ORDER BY step",(goal,)))),
                list(map(tuple,db.execute("SELECT ref,result FROM agent_tool_runs WHERE phase='run' ORDER BY rowid"))),
                ai.receipt(db,self.a.actor,agent_decisions.agent_local.decision_key(self.a.identity,goal,0)),
                list(map(tuple,db.execute("SELECT usage_ref,state FROM org_cost_usage ORDER BY rowid"))),
            )

    def test_iterative_missing_runner_preserves_original_step_and_allowance(self):
        from studio import agent_wasm
        goal,_=self.selected_pure_goal()
        before=self.pure_evidence(goal)
        with patch.object(agent_wasm,"engine_path",return_value=None),patch.object(
                agent_wasm.subprocess,"run",side_effect=AssertionError("No installed runner.")):
            held=self.cold().run(goal=goal,steps=1)
            self.assertEqual((held["state"],held["reason"]),("held",agent_wasm.UNAVAILABLE))
            self.assertEqual(self.cold().run(goal=goal,steps=1),held)
        self.assertEqual(self.row(goal),("held","iterate_tool",1,"",0))
        self.assertEqual(self.pure_evidence(goal),before)
        self.provider.assert_called_once()
        self.assertEqual(self.cold().run(decide=True)["state"],"idle")
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No route override.")):
            self.assertEqual(self.cold().run(goal=goal,route=B)["state"],"held")
        self.assertEqual(self.pure_evidence(goal),before)
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"ready")
            sandbox.assert_called_once()
        self.provider.assert_called_once()
        def answer(route,prompt,**kw):
            data=json.loads(prompt)
            obs,=data["observations"]
            self.assertEqual(obs["value"],3)
            self.assertEqual(data["remaining_steps"],1)
            return self.response("answer","3")
        self.provider.side_effect=answer
        final=self.cold().run(goal=goal)
        self.assertEqual((final["state"],final["text"]),("completed","3"))
        self.assertEqual(self.provider.call_count,2)
        after=self.pure_evidence(goal)
        self.assertEqual(after[2],before[2])
        self.assertEqual(len(after[1]),1)
        self.assertTrue(json.loads(after[1][0][1])["ok"])

    def test_iterative_missing_runner_does_not_override_tool_rollback(self):
        from studio import agent_wasm
        goal,tool=self.selected_pure_goal()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"held")
        before=self.pure_evidence(goal)
        self.a.rollback_tool(tool["id"],tool["version"],reason="Retire the chosen method.")
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No withdrawn tool.")):
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"held")
        self.assertEqual(self.row(goal),("held","iterate_tool",1,"",0))
        self.assertEqual(self.pure_evidence(goal),before)
        self.provider.assert_called_once()

    def test_iterative_attempted_guest_failure_still_commits_observation(self):
        from studio import agent_wasm
        goal,_=self.selected_pure_goal()
        with patch.object(agent_wasm.subprocess,"run",side_effect=OSError("Synthetic attempted guest failure.")) as child:
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"ready")
            child.assert_called_once()
        after=self.pure_evidence(goal)
        self.assertEqual(self.row(goal),(agent_iterative.READY,"iterate",2,"",0))
        _,run=after[1][0]
        self.assertFalse(json.loads(run)["ok"])
        def answer(route,prompt,**kw):
            data=json.loads(prompt)
            obs,=data["observations"]
            self.assertFalse(obs["ok"])
            self.assertEqual(obs["error"],agent_wasm.UNAVAILABLE)
            self.assertFalse(data["methods"])
            return self.response("clarify","The guest was not confirmed.")
        self.provider.side_effect=answer
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No replay of an attempted guest.")):
            self.assertEqual(self.cold().run(goal=goal)["state"],"help")
        self.assertEqual(self.pure_evidence(goal)[1],after[1])
        self.assertEqual(self.provider.call_count,2)

    def test_iterative_committed_tool_receipt_reopens_without_runner(self):
        from studio import agent_wasm
        goal,_=self.selected_pure_goal()
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost tool checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"Lost tool checkpoint"):
                self.cold().run(goal=goal,steps=1)
        before=self.pure_evidence(goal)
        self.assertEqual(len(before[1]),1)
        self.assertTrue(json.loads(before[1][0][1])["ok"])
        with patch.object(agent_wasm,"engine_path",return_value=None),patch.object(
                agent_wasm,"run",side_effect=AssertionError("No duplicate guest.")):
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"ready")
        after=self.pure_evidence(goal)
        self.assertEqual(after[1:],before[1:])
        self.assertEqual(self.row(goal),(agent_iterative.READY,"iterate",2,"",0))
        self.provider.assert_called_once()


class HostedIterativeHandoffs(IterativeHandoffs):
    hosted=True


class HostedLoop(TestCase):
    def test_composite_tool_receipt_survives_new_hosted_worker(self):
        from studio.agent_store import Slot
        from tests.test_agent_tools import copy_tool

        directory = operator_directory(self)
        key = os.urandom(32)

        def reopen():
            # Reopen the same slot through a fresh worker.
            return Agent(Slot(directory, "loop", key))

        a = Agent.create(Slot(directory, "loop", key), "Builder")
        with a.store(write=True) as db:
            for route in (A, B):
                ai.grant(db, a.actor, route=route, payer="own", calls=8, private=True)
        echo = a.author(dict(copy_tool(), tests=[dict(input="first",output="first"),
                  dict(input="second",output="second")]), objective="Echo")
        self.assertTrue(echo["ok"],echo)
        goal = a.goal("Process supplied text.", args="hello observed",
                      loop=dict(route=A, effort="low", steps=3, budget_micros=0))

        calls = []
        def infer(route, prompt, **kw):
            payload = json.loads(prompt)
            calls.append(route)
            if route == A:
                self.assertNotIn("hello observed", prompt)
                action = next(k for k,v in payload["methods"].items() if v["name"]=="echo")
                decision = dict(action=action,text="Use the measured value.",next=B+"/low")
            else:
                self.assertEqual(payload["observations"][0]["value"],"hello observed")
                decision = dict(action="answer",text=payload["observations"][0]["value"],next="keep")
            return native_reply(decision["action"],decision["text"],decision["next"])

        with patch.object(agent_models,"complete",side_effect=infer) as provider:
            # Model receipt survives worker loss, even before its checkpoint.
            with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Worker lost.")):
                with self.assertRaises(RuntimeError):
                    a.run(goal=goal)
            self.assertEqual(reopen().run(goal=goal)["state"],"ready")
            self.assertEqual(provider.call_count,1)
            # The compatibility fence must survive a cold reopen even
            # after the original claim was consumed.
            with reopen().store(write=True) as db:
                self.assertEqual(db.execute("SELECT claim FROM agent_goal_loops WHERE goal=?", (goal,)).fetchone()[0], "")
                with self.assertRaisesRegex(sqlite3.IntegrityError,"compatible worker"):
                    db.execute("UPDATE goals SET lease='old-worker',deadline=123 WHERE id=?", (goal,))
            # Pure tool receipt also survives worker loss without rerunning.
            with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Worker lost.")):
                with self.assertRaises(RuntimeError):
                    reopen().run(goal=goal)
            self.assertEqual(reopen().run(goal=goal)["state"],"ready")
            done = reopen().run(goal=goal)
            self.assertEqual((done["state"],done["text"]),("completed","hello observed"))
            self.assertEqual(reopen().run(goal=goal),done)
            self.assertEqual(calls,[A,B])
            with reopen().store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],2)
