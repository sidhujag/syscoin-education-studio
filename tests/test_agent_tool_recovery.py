"""Local tools stay bound from the planning call through the committed answer."""
from tests.provide_fixture import current_question
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio.agent import Agent, main
from studio import agent_inference, agent_local, agent_models, agent_synthesis, agent_wasm, source_ref
from studio.model import StepError
from tests.agent_fixture import operator_directory
from tests.test_agent_runtime import QUESTION, EXAMPLES
from tests.test_agent_tools import copy_tool, module

LOG = "Build start\nBuild failed on source[helper] crate[stdio]\nDone"
# This reader passes all prior demonstrations, but a row with two
# matching fields needs a choice before the rollback can interrupt it.
BROADER = [dict(input="a field[zip] @first", output="zip"),
           dict(input="b source[second]!next", output="second")]


class UnavailablePracticeCases:
    def setUp(self):
        from tests.test_agent_runtime import LOG as practice_log
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.log=practice_log
        if self.hosted:
            from secrets import token_bytes
            from studio.agent_store import Slot
            directory=operator_directory(self)
            key=token_bytes(32)
            path=Slot(directory,"practice",key)
            self.restore_path=Slot(directory,"restored-practice",key)
        else:
            for target in ("socket.socket.connect","socket.getaddrinfo"):
                self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))
            path=self.home/"practice"
            self.restore_path=self.home/"restored"
        self.a=Agent.create(path,"Builder")

    def goal(self):
        return self.a.goal(QUESTION,text=self.log,selection=source_ref.records(self.log,by_format=True),
                           examples=EXAMPLES,exact=True)

    def authored(self,agent=None):
        with (agent or self.a).store() as db:
            return [(ref,json.loads(result)) for ref,result in db.execute(
                "SELECT ref,result FROM agent_tool_runs WHERE phase='author' ORDER BY rowid")]

    def unavailable(self):
        goal=self.goal()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            first=self.a.run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["reason"]),("help",agent_wasm.UNAVAILABLE))
            with patch.object(agent_wasm,"run",side_effect=AssertionError("No installed runner.")):
                self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1),first)
        original,=self.authored()
        return goal,original

    def complete_recovered(self,agent,goal,original):
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
            self.assertEqual(agent.run()["state"],"idle")
            learned=agent.run(goal=goal,steps=1)
            self.assertEqual((learned["state"],learned["method"]["version"]),("ready",2))
            self.assertTrue(learned["method"]["ok"])
            self.assertEqual(sandbox.call_count,1)
        before,after=self.authored(agent)
        self.assertEqual(before,original)
        self.assertEqual(after[0],learned["method"]["usage_ref"])
        self.assertNotEqual(before[0],after[0])
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            final=agent.run(goal=goal,steps=3)
            self.assertEqual((final["state"],final["text"]),("completed","stdio"))
            self.assertEqual(agent.run(goal=goal),final)
            self.assertTrue(all(call.args[0] in agent_models.LOCAL for call in model.call_args_list))
        self.assertEqual(len(self.authored(agent)),2)

    def test_named_practice_retries_only_known_unavailable_runner(self):
        goal,original=self.unavailable()
        self.complete_recovered(Agent(self.a.path),goal,original)

    def test_portable_practice_retry_keeps_original_receipt_and_remains_local(self):
        goal,original=self.unavailable()
        archive=self.home/"archive"
        self.a.export(archive)
        restored=Agent.restore(self.restore_path,archive)
        self.complete_recovered(restored,goal,original)

    def existing_practice(self):
        goal=self.goal()
        initial=self.a.run(goal=goal,steps=1)
        self.assertEqual((initial["state"],initial["method"]["decision"],initial["method"]["version"]),
                         ("ready","author",1))
        self.assertEqual(self.a.run(goal=goal,steps=3)["text"],"stdio")
        return initial["method"]

    def test_unavailable_candidate_recovers_existing_method_and_prior_result(self):
        from studio import agent_tools
        method=self.existing_practice()
        authored=self.authored()
        original_runs=self.tool_runs()
        (original_ref,_),=original_runs
        goal=self.goal()
        # The engine can return between two checks. Don't start a different
        # artifact because the selected candidate never got a guest.
        path=agent_wasm.engine_path()
        with patch.object(agent_wasm,"engine_path",side_effect=[None,path]) as engine,patch.object(
                agent_wasm.subprocess,"run",side_effect=AssertionError("No guest for an unavailable candidate.")):
            first=Agent(self.a.path).run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["reason"]),("help",agent_wasm.UNAVAILABLE))
            engine.assert_called_once()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1),first)
        held=self.authored()
        self.assertEqual(held[0],authored[0])
        self.assertEqual([(r["version"],r["ok"]) for _,r in held],[(1,True),(2,False)])
        self.assertEqual(self.tool_runs(),original_runs)
        self.assertEqual(Agent(self.a.path).run()["state"],"idle")
        archive=self.home/"existing-practice"
        self.a.export(archive)
        for a in (Agent(self.a.path),Agent.restore(self.restore_path,archive)):
            with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
                learned=a.run(goal=goal,steps=1)
                self.assertEqual((learned["state"],learned["method"]["decision"],learned["method"]["id"],
                                  learned["method"]["version"]),("ready","reuse",method["id"],1))
                self.assertEqual(sandbox.call_count,len(EXAMPLES))
            self.assertEqual(self.authored(a),held)
            with a.store() as db:
                self.assertTrue(agent_tools.result(db,a.actor,original_ref)["ok"])
            self.assertEqual(a.run(goal=goal,steps=3)["text"],"stdio")

    def test_unavailable_candidate_does_not_reactivate_rolled_back_method(self):
        method=self.existing_practice()
        goal=self.goal()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"help")
        self.a.rollback_tool(method["id"],method["version"],reason="Retire the original method.")
        before=self.authored()
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Do not reauthor a rolled-back method.")):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"help")
        self.assertEqual(self.authored(),before)
        self.assertFalse(any(t["personal"] for t in self.a.inspect()["tools"]))

    def test_attempted_candidate_failure_remains_a_recorded_guest_attempt(self):
        self.existing_practice()
        goal=self.goal()
        prior=self.tool_runs()
        with patch.object(agent_wasm.subprocess,"run",side_effect=OSError("Synthetic ambiguous child failure.")) as child:
            first=Agent(self.a.path).run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["reason"]),("help",agent_wasm.UNAVAILABLE))
            self.assertEqual(child.call_count,2)  # Existing candidate and failed author validation.
        attempts=self.tool_runs()
        self.assertEqual(attempts[:len(prior)],prior)
        self.assertEqual(len(attempts),len(prior)+1)
        self.assertFalse(json.loads(attempts[-1][1])["ok"])
        self.assertEqual(Agent(self.a.path).run()["state"],"idle")
        learned=Agent(self.a.path).run(goal=goal,steps=1)
        self.assertEqual((learned["state"],learned["method"]["decision"]),("ready","author"))
        self.assertEqual(self.tool_runs(),attempts)  # Never redispatch the ambiguous candidate request.

    def test_real_failed_practice_validation_is_not_retested(self):
        goal=self.goal()
        def wrong_method(name,examples,*,purpose=None):
            return dict(copy_tool(),name=name,purpose=purpose,tests=examples)
        with patch.object(agent_synthesis,"proposal",side_effect=wrong_method):
            first=self.a.run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["reason"]),("help","Unexpected result."))
            original=self.authored()
            with patch.object(agent_wasm,"run",side_effect=AssertionError("No revalidation of a real failure.")):
                self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1),first)
        self.assertEqual(self.authored(),original)

    def planned_reader(self):
        tool=self.a.synthesize("reader",EXAMPLES,objective=QUESTION)
        self.assertTrue(tool["ok"])
        goal=self.a.goal(QUESTION,text=LOG,tool="reader",selection=source_ref.locate(LOG,"crate[stdio]"))
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        with self.a.store() as db:
            self.assertEqual(tuple(db.execute("SELECT phase,state FROM goals WHERE id=?",(goal,)).fetchone()),("tool","ready"))
        return tool,goal

    def tool_runs(self):
        with self.a.store() as db:
            return [tuple(r) for r in db.execute("SELECT ref,result FROM agent_tool_runs WHERE phase='run' ORDER BY rowid")]

    def test_named_private_tool_waits_for_known_missing_runner(self):
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            _,goal=self.planned_reader()
            before=model.call_count
            self.assertGreater(before,0)
            with self.a.store() as db:
                original_plan=[tuple(r) for r in db.execute(
                    "SELECT request_id,usage_ref,state,dispatches FROM agent_model_runs ORDER BY rowid")]
            self.assertTrue(original_plan)
            # The optional package is not present before any new child
            # process. This is not an ambiguous failed execution receipt.
            with patch.object(agent_wasm,"engine_path",return_value=None):
                with patch("subprocess.run",side_effect=AssertionError("No engine dispatch.")):
                    first=Agent(self.a.path).run(goal=goal,steps=1)
                    self.assertEqual((first["state"],first["reason"]),("held",agent_wasm.UNAVAILABLE))
                    self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1),first)
            self.assertEqual(self.tool_runs(),[])
            self.assertEqual(Agent(self.a.path).run()["state"],"idle")
            with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
                self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"ready")
                self.assertEqual(sandbox.call_count,1)
            self.assertEqual(model.call_count,before)
            with self.a.store() as db:
                self.assertEqual([tuple(r) for r in db.execute(
                    "SELECT request_id,usage_ref,state,dispatches FROM agent_model_runs ORDER BY rowid")],original_plan)
            original,=self.tool_runs()
            self.assertTrue(json.loads(original[1])["ok"])
            with patch.object(agent_wasm,"run",side_effect=AssertionError("No duplicate tool.")):
                result=Agent(self.a.path).run(goal=goal)
                self.assertEqual((result["state"],result["text"]),("completed","stdio"))
                self.assertEqual(Agent(self.a.path).run(goal=goal),result)
            self.assertEqual(model.call_count,before+1)
            self.assertEqual(self.tool_runs(),[original])

    def test_committed_private_tool_receipt_recovers_without_runner(self):
        _,goal=self.planned_reader()
        with patch.object(agent_local.Personal,"_save",side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                Agent(self.a.path).run(goal=goal,steps=1)
        original,=self.tool_runs()
        self.assertTrue(json.loads(original[1])["ok"])
        with patch.object(agent_wasm,"engine_path",return_value=None),patch.object(agent_wasm,"run",side_effect=AssertionError("No duplicate execution.")):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(self.a.path).run(goal=goal)["text"],"stdio")
        self.assertEqual(self.tool_runs(),[original])

    def test_private_tool_uses_one_runner_lookup_at_launch(self):
        _,goal=self.planned_reader()
        engine=agent_wasm.engine_path()
        self.assertTrue(engine)
        # A stale separate preflight followed by a second lookup could
        # falsely record an unstarted run as a failed child. The actual
        # launch uses only its own lookup and either starts or holds.
        with patch.object(agent_wasm,"engine_path",side_effect=[engine,None]) as lookup, \
                patch.object(agent_wasm.subprocess,"run",wraps=agent_wasm.subprocess.run) as child, \
                patch.object(agent_models,"complete",side_effect=AssertionError("No model replay")):
            result=Agent(self.a.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"ready")
        lookup.assert_called_once_with()
        child.assert_called_once()
        original,=self.tool_runs()
        self.assertTrue(json.loads(original[1])["ok"])
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No duplicate child")):
            final=Agent(self.a.path).run(goal=goal)
            self.assertEqual((final["state"],final["text"]),("completed","stdio"))
        self.assertEqual(self.tool_runs(),[original])

    def test_attempted_private_tool_failure_is_not_retried(self):
        _,goal=self.planned_reader()
        with patch.object(agent_wasm.subprocess,"run",side_effect=OSError("Synthetic child response unavailable.")) as child:
            first=Agent(self.a.path).run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["reason"]),("failed",agent_wasm.UNAVAILABLE))
            child.assert_called_once()
        original,=self.tool_runs()
        self.assertFalse(json.loads(original[1])["ok"])
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No retry of a recorded execution.")):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1),first)
        self.assertEqual(self.tool_runs(),[original])

    def test_missing_runner_hold_cannot_override_tool_rollback(self):
        tool,goal=self.planned_reader()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"held")
        self.assertEqual(self.tool_runs(),[])
        self.a.rollback_tool(tool["id"],tool["version"],reason="Withdraw before execution.")
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No withdrawn tool.")):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"help")
        self.assertEqual(self.tool_runs(),[])

    def test_cold_unavailable_practice_does_not_reactivate_reverted_version(self):
        goal,original=self.unavailable()
        name=original[1]["name"]
        newer=self.a.synthesize(name,EXAMPLES,purpose=QUESTION,objective=QUESTION,request_id="newer-method")
        self.assertTrue(newer["ok"])
        self.assertEqual(newer["version"],2)
        self.a.rollback_tool(newer["id"],2,reason="Disable the revision.")
        before=self.authored()
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Do not undo rollback.")):
            self.assertEqual(Agent(self.a.path).run(goal=goal,steps=1)["state"],"help")
        self.assertEqual(self.authored(),before)
        self.assertFalse(any(t["personal"] for t in self.a.inspect()["tools"]))


@skipUnless(find_spec("wasmtime"),"Install the tools extra")
class LocalUnavailablePractice(UnavailablePracticeCases,TestCase):
    hosted=False


@skipUnless(find_spec("wasmtime"),"Requires Wasmtime")
class HostedUnavailablePractice(UnavailablePracticeCases,TestCase):
    hosted=True


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class Recovery(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.home / "state", "Builder")
        self.tool = self.a.synthesize("reader", EXAMPLES, objective=QUESTION)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("no network")))

    def revised(self):
        new = self.a.synthesize("reader", BROADER, objective=QUESTION)
        self.assertTrue(new["ok"], new)
        self.assertEqual(new["version"], 2)
        return self.a.goal(QUESTION, text=LOG, selection=source_ref.locate(LOG, "source[helper]"), tool="reader")

    def revert(self):
        self.a.rollback_tool(self.tool["id"], 2, reason="Uses a different field.")

    def replan(self, goal):
        self.a.replan(goal, tool="reader", selection=source_ref.records(LOG, by_format=True))
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "stdio")

    def command(self, *args, code=0):
        with redirect_stdout(StringIO()) as output:
            status = main(["--db", str(self.a.path), *args, "--objective", QUESTION])
        self.assertEqual(status, code, output.getvalue())
        return json.loads(output.getvalue())

    def synthesize(self, *args, code=0):
        path = self.home / "examples.json"
        path.write_text(json.dumps(EXAMPLES))
        return self.command("synthesize", "crate", "--examples", str(path), *args, code=code)

    def echo(self):
        return dict(copy_tool(), tests=[dict(input=s, output=s) for s in ("blue", "red")])

    def author(self, proposal, *args, code=0):
        path = self.home / "proposal.json"
        path.write_text(json.dumps(proposal))
        return self.command("author", "--proposal", str(path), *args, code=code)

    def test_unrelated_tool_search_does_not_open_arguments_or_receipts(self):
        import sqlite3
        from studio import agent_recall
        self.a.memory(enabled=True,profile="Fictional local tool history.")
        purpose="Check a fictional sample."
        spec=dict(copy_tool(),name="swatch",purpose=purpose,
            tests=[dict(input=value,output=value) for value in ("red","green")],
            source=module("(if (i32.eq (i32.load8_u (i32.const 0)) (i32.const 88)) (then unreachable)) "
                          "(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)"))
        self.assertTrue(self.a.author(spec,objective=purpose)["ok"])
        self.a.remember("Larch is the sample name.")
        keys=[]
        for title,value,phase in (("Check ivory","X-local","failed"),("Check violet","cerulean","completed")):
            goal=self.a.goal(title,text=value,tool="swatch",selection=source_ref.locate(value,value),exact=True)
            self.assertEqual(self.a.run(goal=goal,steps=3)["state"],phase)
            with Agent(self.a.path).store() as db:
                step,=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase IN ('tool','failed')",
                                 (goal,)).fetchone()
                keys.append(agent_recall.work_observation_id(goal,step))
                reads=set()
                def observe(action,table,column,*_):
                    if action==sqlite3.SQLITE_READ:
                        reads.add((table,column))
                    return sqlite3.SQLITE_OK
                db.set_authorizer(observe)
                try:
                    self.assertEqual(agent_recall.page(db,"unrelated")["items"],[])
                    self.assertEqual([r["source"] for r in agent_recall.page(db,"larch")["items"]],["note"])
                    self.assertNotIn(("checkpoints","receipt"),reads)
                    self.assertNotIn(("goals","arguments"),reads)
                    def hits(query):
                        return {r["id"] for r in agent_recall.page(db,query)["items"] if r["source"]=="work"}
                    self.assertTrue(set(keys)<=hits("swatch"))
                    self.assertIn(keys[0],hits("Ivory"))
                    self.assertIn(keys[0],hits("trapped"))
                    if len(keys)==2:
                        self.assertIn(keys[1],hits("cerulean"))
                    self.assertNotIn(("goals","arguments"),reads)
                finally:
                    db.set_authorizer(None)

    def test_ordinary_tool_failure_is_private_history_before_and_after_replan(self):
        from studio import agent_context, agent_recall, agent_tools
        from types import SimpleNamespace
        self.a.memory(enabled=True,profile="Fictional local tool working memory.")
        purpose="Inspect a fictional dependency input."
        proposal=dict(copy_tool(),name="trap-fixture",purpose=purpose,
            tests=[dict(input=value, output=value) for value in ("blue","red")],
            source=module("(if (i32.eq (i32.load8_u (i32.const 0)) (i32.const 88)) (then unreachable)) "
                          "(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)"))
        tool=self.a.author(proposal,objective=purpose)
        self.assertTrue(tool["ok"],tool)
        safe=self.a.author(dict(copy_tool(),name="safe-fixture",purpose=purpose,
            tests=[dict(input=value,output=value) for value in ("blue","red")]),objective=purpose)
        self.assertTrue(safe["ok"],safe)
        def goal_for(title,body):
            return self.a.goal(title,text=body,tool="trap-fixture",selection=source_ref.locate(body,body),exact=True)
        failed=goal_for("Zircon failing dependency inspection","X-fictitious")
        self.assertEqual(self.a.run(goal=failed,steps=1)["state"],"ready")
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as execution:
            outcome=self.a.run(goal=failed,steps=1)
            self.assertEqual(outcome["state"],"failed",outcome)
            self.assertIn("trapped",outcome["reason"])
            execution.assert_called_once()
        with self.a.store() as db:
            record=agent_tools.result(db,self.a.actor,outcome["tool_receipt"]["usage_ref"])
            self.assertFalse(record["ok"])
            self.assertEqual(record["error"],outcome["reason"])
            failed_step=db.execute("SELECT step FROM goals WHERE id=?",(failed,)).fetchone()[0]
            failure_checkpoint=db.execute("SELECT phase,value,receipt FROM checkpoints WHERE goal=? AND step=?",
                                          (failed,failed_step)).fetchone()
            if failure_checkpoint:
                self.assertEqual((failure_checkpoint["phase"],json.loads(failure_checkpoint["value"]),
                                  json.loads(failure_checkpoint["receipt"])),
                                 ("failed",outcome["reason"],{"tool_receipt":outcome["tool_receipt"]}))
            linked=db.execute("SELECT goal,task FROM agent_model_steps WHERE actor=? AND usage_ref=?",
                              (self.a.actor,outcome["tool_receipt"]["usage_ref"])).fetchone()
            self.assertEqual(tuple(linked),(failed,"tool"))
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Do not replay a real failed tool.")):
            self.assertEqual(Agent(self.a.path).run(goal=failed,steps=1),outcome)
        original=next(g for g in self.a.inspect()["goals"] if g["id"]==failed)
        self.assertEqual((original["state"],original["request_id"],original["step"]),
                         ("failed",outcome["request_id"],failed_step))
        with self.assertRaises(ValueError):
            self.a.retry(failed)
        good=goal_for("Amber successful dependency inspection","blue")
        self.assertEqual(self.a.run(goal=good,steps=3)["state"],"completed")
        cold=Agent(self.a.path)
        with cold.store() as db:
            failure_key=agent_recall.work_observation_id(failed,failed_step)
            failed_exact=agent_recall.exact_record(db,failure_key,cold,current_work=True)
            selector=dict(query="",cursor="",open=[failure_key])
            page=agent_recall.model_page(db,cold,selector)
            pin=agent_context.recall_pin(db,cold,{"work"},failed_exact) if failed_exact else None
            opened=agent_context.open_ids(db,cold,{"work"},[failure_key])
            self.assertEqual(bool(pin),bool(opened))
            foreign=SimpleNamespace(identity=cold.identity,actor="different-actor")
            self.assertEqual(agent_recall.context_evidence(db,failure_key,foreign),(None,()))
            self.assertEqual(agent_recall.recent_work(db,foreign),[])
            good_tool,=db.execute("SELECT step,value,receipt FROM checkpoints WHERE goal=? AND phase='tool'",(good,)).fetchall()
            self.assertEqual((good_tool["step"],json.loads(good_tool["value"])),(2,"blue"))
            good_key=agent_recall.work_observation_id(good,good_tool["step"])
            good_run=agent_tools.result(db,cold.actor,json.loads(good_tool["receipt"])["usage_ref"])
            self.assertTrue(good_run["ok"])
            self.assertEqual(good_run["value"],"blue")
            good_exact=agent_recall.exact_record(db,good_key,cold,current_work=True)
        self.assertTrue(good_exact and good_exact["source_kind"]=="tool_result" and good_exact["ok"],good_exact)
        self.assertIn("blue",good_exact["text"])
        history=cold.history("Zircon failed dependency inspection")["personal"]["items"]
        route="llama:local-test"
        with cold.store(write=True) as db:
            agent_inference.grant(db,cold.actor,route=route,private=True)
        later=cold.goal("Review prior private dependency inspections.")
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("The review is done."),(10,4))) as provider:
            result=cold.run(goal=later,route=route,decide=True)
        self.assertEqual(result["state"],"completed",result)
        body=str(provider.call_args)
        found=any(item.get("source_kind")=="tool_result" and outcome["reason"] in json.dumps(item) for item in history)
        print("ORDINARY_TOOL_FAILURE_WITNESS",dict(exact=bool(failed_exact),history=found,next_input=outcome["reason"] in body,
            success_in_history=bool(good_exact),receipt=outcome["tool_receipt"]["usage_ref"]))
        if failed_exact:
            self.assertEqual((failed_exact["source_kind"],failed_exact["ok"],failed_exact["audience"]),
                             ("tool_result",False,"agent_private"))
            self.assertIn(outcome["reason"],failed_exact["text"])
            self.assertEqual([i["id"] for i in page["items"]],[failure_key])
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Replan is not an execution.")):
            cold.replan(failed,tool="safe-fixture")
        with cold.store() as db:
            row=db.execute("SELECT phase,state,step FROM goals WHERE id=?",(failed,)).fetchone()
            self.assertEqual((row["phase"],row["state"]),("plan","ready"))
            self.assertEqual(row["step"],failed_step+(2 if failure_checkpoint else 1))
            self.assertEqual(db.execute("SELECT phase FROM checkpoints WHERE goal=? AND step=?",
                                       (failed,row["step"]-1)).fetchone()[0],"replan")
            after=agent_recall.exact_record(db,failure_key,cold,current_work=True)
            self.assertEqual(after,failed_exact)
            renewed=agent_context.open_ids(db,cold,{"work"},[failure_key])
            self.assertEqual(renewed,opened)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as execution:
            repaired=cold.run(goal=failed,steps=3)
            self.assertEqual((repaired["state"],repaired["text"]),("completed","X-fictitious"))
            execution.assert_called_once()
        with cold.store(write=True) as db:
            self.assertEqual(agent_recall.exact_record(db,failure_key,cold,current_work=True),failed_exact)
            self.assertEqual(agent_context.open_ids(db,cold,{"work"},[failure_key]),opened)
            agent_tools.withdraw(db,cold.actor,tool["id"],tool["version"],now=agent_local.now(),reason="Retire failed method.")
            self.assertEqual(agent_recall.exact_record(db,failure_key,cold,current_work=True),failed_exact)
        archive=self.home/"failed-tool-archive.json"
        cold.export(archive)
        restored=Agent.restore(self.home/"failed-tool-restored",archive)
        with restored.store() as db:
            archived=db.execute("SELECT phase,value,receipt FROM checkpoints WHERE goal=? AND step=?",
                                (failed,failed_step)).fetchone()
            if failure_checkpoint:
                self.assertEqual(tuple(archived),tuple(failure_checkpoint))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],3)
        with cold.store(write=True) as db:
            # Existing goal withdrawal boundary; do not turn an actual private
            # failed result into independent public or unscoped memory.
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)",
                       ("synthetic-withdrawal","result",failed,"digest","workspace",1,"withdrawn","",1))
            self.assertIsNone(agent_recall.exact_record(db,failure_key,cold,current_work=True))
            self.assertEqual(agent_context.open_ids(db,cold,{"work"},[failure_key]),[])
        self.assertEqual((bool(failed_exact),found,outcome["reason"] in body,bool(pin),bool(after),bool(failure_checkpoint)),
                         (True,True,True,True,True,True))

    def test_author_replay_tracks_the_active_version_after_rollback(self):
        echo = self.echo()
        initial = dict(echo, source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) "
                                           "(select (i32.const 4) (local.get 0) "
                                           "(i32.gt_u (local.get 0) (i32.const 4)))"),
                       tests=[dict(input=s, output=s[:4]) for s in ("green", "yellow")])
        first = self.author(echo)
        second = self.author(initial)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected revalidation")):
            self.assertTrue(self.author(echo, code=1)["historical"])
            self.assertEqual(self.a.rollback_tool(second["id"], 2, reason="Restore full text."), 1)
            old = self.author(initial, code=1)
            self.assertEqual((old["ok"], old["historical"], old["usage_ref"]), (False, True, second["usage_ref"]))
            self.assertEqual(self.author(echo), first)
        goal = self.a.goal(QUESTION, tool="echo", args="green")
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "green")
        self.assertEqual(self.a.rollback_tool(first["id"], 1, reason="Disable."), 0)
        self.assertFalse(self.author(echo, code=1)["ok"])

    def test_author_retry_after_restore_runs_only_once(self):
        proposal = self.echo()
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.author(proposal, code=1)
            self.assertEqual(self.author(proposal, code=1), failed)
        self.a.export(self.home / "archive")
        self.a = Agent.restore(self.home / "restored", self.home / "archive")

        def retry(_):
            return Agent(self.a.path).author(proposal, objective=QUESTION)

        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as run, ThreadPoolExecutor(2) as pool:
            first, second = pool.map(retry, range(2))
            self.assertEqual(first, second)
            self.assertEqual(first["version"], 2)
            self.assertNotEqual(first["usage_ref"], failed["usage_ref"])
            self.assertEqual(self.author(proposal), first)
            self.assertEqual(run.call_count, 1)

    def test_author_explicit_id_keeps_failure_and_requires_a_new_id_after_rollback(self):
        proposal = self.echo()
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.author(proposal, "--request-id", "missing", code=1)
        self.assertEqual(self.author(proposal, "--request-id", "missing", code=1), failed)
        success = self.author(proposal, "--request-id", "available")
        self.assertEqual(self.a.rollback_tool(success["id"], 2, reason="Hold for review."), 0)
        self.assertTrue(self.author(proposal, "--request-id", "available", code=1)["historical"])
        self.assertEqual(self.author(proposal, "--request-id", "retest")["version"], 3)

    def test_author_recovery_cannot_override_rollback_or_retry_bad_output(self):
        proposal = self.echo()
        first = self.author(proposal, "--request-id", "active")
        with patch.object(agent_wasm, "engine_path", return_value=None):
            self.author(proposal, code=1)
        self.a.rollback_tool(first["id"], 1, reason="Disable while offline.")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected reactivation")):
            self.assertTrue(self.author(proposal, code=1)["historical"])
        invalid = dict(proposal, tests=[dict(input="red", output="blue")])
        failed = self.author(invalid, code=1)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Retry of a real failure")):
            self.assertEqual(self.author(invalid, code=1), failed)

    def test_command_retries_unavailable_engine_once_and_respects_rollback(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.synthesize(code=1)
            self.assertEqual(failed, self.synthesize(code=1))
        current = self.synthesize()
        self.assertEqual(current["version"], 2)
        self.assertNotEqual(current["usage_ref"], failed["usage_ref"])
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Duplicate validation")):
            self.assertEqual(self.synthesize(), current)
            self.assertEqual(self.a.rollback_tool(current["id"], 2, reason="Retire this tool."), 0)
            retired = self.synthesize(code=1)
            self.assertTrue(retired["historical"])
            self.assertFalse(retired["ok"])
            self.assertEqual(retired["usage_ref"], current["usage_ref"])
        self.assertFalse(any(r["personal"] for r in self.a.inspect()["tools"] if r["name"] == "crate"))
        replacement = self.synthesize("--request-id", "retest-1")
        self.assertEqual(replacement["version"], 3)
        self.assertEqual(self.synthesize("--request-id", "retest-1"), replacement)

    def test_explicit_command_id_replays_its_failed_receipt_after_recovery(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            first = self.synthesize("--request-id", "first", code=1)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Changed attempt")):
            self.assertEqual(self.synthesize("--request-id", "first", code=1), first)
        self.assertTrue(self.synthesize("--request-id", "second")["ok"])

    def test_replaying_an_older_command_cannot_replace_a_newer_method(self):
        prior = self.synthesize()
        newer = self.synthesize("--request-id", "new")
        self.assertEqual(self.synthesize(code=1)["usage_ref"], prior["usage_ref"])
        self.assertEqual(self.a.rollback_tool(newer["id"], 2, reason="Prefer v1."), 1)
        self.assertEqual(self.synthesize(), prior)
        self.assertFalse(self.synthesize("--request-id", "new", code=1)["ok"])

    def test_recovery_after_missing_engine_cannot_override_a_later_revision(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            self.synthesize(code=1)
        current = self.synthesize("--request-id", "new")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unwanted retest")):
            self.assertTrue(self.synthesize(code=1)["historical"])
            self.assertEqual(self.synthesize("--request-id", "new"), current)

    def test_variable_field_label_requires_one_candidate_or_a_selection(self):
        self.assertTrue(self.a.synthesize("reader", BROADER, objective=QUESTION)["ok"])
        for line in (LOG, LOG.replace("source[helper] crate[stdio]", "crate[stdio] source[helper]")):
            goal = self.a.goal(QUESTION, text=line, tool="reader", exact=True,
                               selection=source_ref.records(line, by_format=True))
            with self.subTest(line=line), patch.object(agent_wasm, "run", side_effect=AssertionError):
                self.assertEqual(self.a.run(goal=goal, steps=3)["state"], "help")
                self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["state"], "help")
            self.a.replan(goal, tool="reader", selection=source_ref.locate(line, "source[helper]"))
            self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "helper")

    def test_reversed_before_send_summary_after_restore(self):
        goal = self.revised()
        self.a.run(goal=goal, steps=2)
        self.revert()
        self.a.export(self.home / "saved")
        self.a = Agent.restore(self.home / "other", self.home / "saved")
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(self.a.run(goal=goal)["state"], "help")
            sent.assert_not_called()
        self.replan(goal)

    def test_reversed_before_summary_commit(self):
        goal = self.revised()
        self.a.run(goal=goal, steps=2)
        initial = agent_models.complete

        def during(*args, **kw):
            self.revert()
            return initial(*args, **kw)

        with patch.object(agent_models, "complete", side_effect=during):
            self.assertEqual(self.a.run(goal=goal)["state"], "help")
        self.assertFalse(self.a.inspect()["goals"][0]["result"])
        self.replan(goal)

    def interrupted(self, steps):
        goal = self.revised()
        if steps:
            self.a.run(goal=goal, steps=steps)
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("exit")):
            with self.assertRaises(OSError):
                self.a.run(goal=goal)
        self.revert()
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "help")
            sent.assert_not_called()
        self.replan(goal)

    def test_interrupted_plan(self):
        self.interrupted(0)

    def test_interrupted_summary(self):
        self.interrupted(2)

    def test_failed_plans_cannot_silently_replace_a_learned_version(self):
        p = Agent.create(self.home / "fresh", "Coder")
        key = p.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=EXAMPLES)
        tool = p.run(goal=key)["method"]
        for _ in range(2):
            with patch.object(agent_models, "complete", side_effect=StepError("declined", usage=(1, 1))):
                self.assertEqual(p.run(goal=key)["state"], "failed")
            p.retry(key)
        second = p.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=BROADER)
        self.assertEqual(p.run(goal=second)["method"]["version"], 2)
        p = Agent(p.path)
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(p.run(goal=key, steps=3)["state"], "help")
            sent.assert_not_called()
        p.replan(key, tool=tool["name"], selection=source_ref.locate(LOG, "source[helper]"))
        self.assertEqual(p.run(goal=key, steps=3)["text"], "helper")

    def test_no_evidence_or_empty_result_waits_for_real_input(self):
        key = self.a.goal(QUESTION, tool="reader")
        self.assertEqual(self.a.run(goal=key, steps=3)["state"], "help")
        self.a.provide(key, LOG, selection=source_ref.records(LOG, by_format=True), question_id=current_question(self.a, key))
        self.assertEqual(self.a.run(goal=key, steps=3)["text"], "stdio")
        key = self.a.goal(QUESTION, tool="reader", text=LOG, **source_ref.record("Build failed on crate[]"))
        self.assertEqual(self.a.run(goal=key, steps=3)["state"], "help")
        self.a.replan(key, tool="reader", **source_ref.record("Build failed on crate[fixed]"))
        self.assertEqual(self.a.run(goal=key, steps=3)["text"], "fixed")

    def test_planner_selects_verbatim_input_once_then_returns_to_saved_model(self):
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route="llama:worker", private=True)
        self.a.prefer("bm25:passages", objective=QUESTION)
        goal = self.a.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="reader")
        initial = agent_models.complete

        def complete(route, prompt, **kw):
            if route == "llama:worker":
                self.assertIn("verbatim", kw["instructions"])
                return "stdio", (18, 3)
            return initial(route, prompt, **kw)

        with patch.object(agent_models, "complete", side_effect=complete) as calls:
            result = self.a.run(goal=goal, steps=3, route="llama:worker")
        self.assertEqual([call.args[0] for call in calls.call_args_list], ["llama:worker", "bm25:passages"])
        self.assertEqual(result["text"], "stdio")
        self.assertEqual(self.a.inspect()["checkpoints"][1]["value"]["plan"], LOG.splitlines()[1])
