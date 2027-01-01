"""Model decisions over normal independent worker wakes, including lost receipts."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio import agent_cloud, agent_inference, agent_models, agent_peer_work as work
from studio.agent import Agent
from studio.cloud_usage import Usage
from tests import test_agent_peer_work as workers


class Decisions(workers.Workers):
    def setUp(self):
        self.start()
        self.models = self.enterContext(patch.object(agent_models, "complete"))
        self.prompts = []

    def study(self, index=0, key="package", *, calls=8, batches=6, name="Package identifier",
              public=True, paid=False, allow_paid=False, cases=None, **options):
        agent = self.team.reopen(index)
        route = "openai:test-chat" if paid else "llama:offline"
        if paid:
            agent_cloud.grant_model(agent, "sample", route, value="test-agent-fake-provider",
                                    private=True, input_rate=10, output_rate=5, calls=16, budget_micros=50000)
        else:
            with agent.store(write=True) as db:
                agent_inference.grant(db, agent.actor, route=route, private=True, calls=16)
        agent.prefer(route)
        work.approve(agent, operation=key, objective=self.team.goal, topic=name,
                     cases=[workers.diagnostic(key)] if cases is None else cases,
                     calls=calls, batches=batches, choose=True,
                     allow_paid=allow_paid, share=public, transport=self.transport, **options)

    def choose(self, *answers, during=None):
        sequence = iter(answers)
        def complete(route, prompt, **kw):
            value = next(sequence)
            action, _, answer = value.partition(":")
            offered={tool["name"]:tool["parameters"] for tool in kw["functions"]}
            packet=json.loads(prompt)
            choices=list(offered["study_operation"]["properties"]["choice"]["enum"])
            self.assertNotIn("answer",choices)  # Ordinary text, not a tool.
            if packet["unresolved"]:
                choices.append("answer")
            self.assertIn(action,choices)
            self.prompts.append((packet,choices))
            if during:
                during()
            turn=(agent_models.NativeTurn(answer) if action=="answer" else
                  agent_models.NativeTurn("",dict(id="study-choice",name="study_operation",arguments=dict(choice=action))))
            return turn,Usage((17,12),{},cost_micros=3)
        self.models.side_effect = complete

    def seed(self):
        self.study(examples=workers.TRAIN)
        self.choose("learn", "try_own", "ask", "share_1")
        self.assertEqual(self.finish(0, "package")["posted"], 2)
        self.review(2)

    def test_natural_answer_is_actual_private_result_not_a_structured_decision(self):
        self.study(public=False,calls=1,batches=0)
        agent=self.team.reopen(0);agent.memory(enabled=True)
        self.choose("answer:package")
        result=self.finish(0,"package")
        self.assertEqual(result["answers"],{"0":"package"})
        self.assertEqual((result["model_calls"],result["tool_calls"]),(1,0))
        self.assertTrue(all(p["action"]=="events" for p in self.packets),self.packets)  # Existing read-only memory catch-up, never a post.
        with agent.store() as db:
            row=db.execute("SELECT request_id,text,proposed FROM agent_model_runs WHERE state='completed'").fetchone()
            self.assertEqual(row["text"],"package")
            self.assertNotIn("answer",json.loads(row["proposed"]))
            self.assertEqual(agent_inference.receipt(db,agent.actor,row["request_id"])["proposal"],{"action":"answer"})
        self.assertIn("package",str(agent.history("package")))

    def test_exact_answers_use_one_receipt_across_restart_and_accept_explicit_empty_strings(self):
        values=[""," result ","\tα β\n","  "]
        self.study(public=False,calls=len(values),batches=0,
                   cases=[dict(input=str(i),output=v) for i,v in enumerate(values)])
        pending=iter(values)
        def answer(route,prompt,**kw):
            value=next(pending)
            self.assertIn("submit_study_answer",{f["name"] for f in kw["functions"]})
            if value.strip():
                return agent_models.NativeTurn(value),(17,12)
            return agent_models.NativeTurn("Here is my submission.",dict(id="answer",name="submit_study_answer",
                                                   arguments=dict(value=value))),(17,12)
        self.models.side_effect=answer
        with patch.object(work.Study,"finish",side_effect=workers.Interrupted),self.assertRaises(workers.Interrupted):
            self.tick(0)
        result=self.finish(0,"package")
        self.assertEqual(result["answers"],{str(i):v for i,v in enumerate(values)})
        self.assertEqual(self.models.call_count,len(values))
        with self.team.reopen(0).store() as db:
            rows=db.execute("SELECT text,proposed FROM agent_model_runs WHERE state='completed' ORDER BY rowid").fetchall()
            self.assertEqual(len(rows),len(values))
            for row,value in zip(rows,values):
                proposal=json.loads(row["proposed"])
                if value.strip():
                    self.assertEqual(row["text"],value)
                    self.assertNotIn("value",proposal)
                else:
                    self.assertEqual(row["text"],"Here is my submission.")
                    self.assertEqual(proposal["value"],value)

    def test_exact_submission_uses_the_case_output_limit_and_text_rules(self):
        from studio.agent_peer_choice import _Options
        offer=_Options({"answer":None},{},{},0,0,"study")
        for value in ("é"*2049,"bad\x00value"):
            turn=agent_models.NativeTurn("",dict(name="submit_study_answer",arguments={"value":value}))
            with self.assertRaises(ValueError):
                offer.native_unpack(turn)

    def test_extra_whitespace_does_not_score_as_an_exact_match(self):
        self.study(public=False,calls=1,batches=0)
        self.choose("answer: package ")
        self.tick(0)
        self.assertEqual(self.report(0,"package")["answers"],{})
        self.assertEqual(self.models.call_count,1)

    def test_reflection_with_incidental_space_cannot_submit_an_answer(self):
        from studio.agent_peer_choice import _Options
        offer=_Options({"answer":None},{},{},0,0,"study")
        turn=agent_models.NativeTurn("  ",dict(name="remember_reflection",arguments={"topic":"approach"}))
        self.assertEqual(offer.native_unpack(turn)[1],{"action":"reconsider"})
        closed=_Options({"finish":None},{},{},0,0,"study")
        self.assertNotIn("submit_study_answer",{f["name"] for f in closed.native_contract()})

    def test_only_explicit_local_reflection_leaves_case_open_without_false_completion(self):
        self.check_private_reflection("")

    def test_reflection_only_turn_does_not_record_incidental_space_as_authored_speech(self):
        self.check_private_reflection("  ")

    def check_private_reflection(self,narration):
        self.study(public=False,calls=3,batches=0)
        agent=self.team.reopen(0);agent.memory(enabled=True)
        def think(route,prompt,**kw):
            tool=next(t for t in kw["functions"] if t["name"]=="remember_reflection")
            values=dict(topic="Study approach",insight="I should compare the next independent example.",
                        summary="",importance="normal",feeling="",performance=None,used=[],replaces=0)
            fields={k:values[k] for k in tool["parameters"]["properties"]}
            return agent_models.NativeTurn(narration,dict(id="private-note",name="remember_reflection",arguments=fields)),(20,8)
        self.models.side_effect=think
        self.assertEqual(self.tick(0),"ready")
        self.assertEqual(self.models.call_count,1)
        result=self.report(0,"package")
        self.assertEqual((result["passed"],result["model_calls"]),(0,1))
        self.assertTrue(agent.reflections("Study approach"))
        with self.team.reopen(0).store() as db:
            self.assertEqual([r["text"] for r in db.execute(
                "SELECT text FROM agent_model_runs WHERE state='completed'")],[""])
        self.choose("answer:package")
        result=self.finish(0,"package")
        self.assertEqual((result["passed"],result["model_calls"]),(1,2))
        self.assertTrue(all(p["action"]=="events" for p in self.packets),self.packets)  # Existing read-only memory catch-up, never a post.

    def test_model_can_choose_new_request_even_with_an_exact_open_topic(self):
        from studio import agent_peers
        maker=agent_peers.Client(self.team.reopen(0),self.transport)
        maker.publish(dict(kind="opportunity",title="Package identifier",
            body="Review the existing public task.",expected="One independent result."),
            grant=maker.sync()["grant"],operation="existing")
        self.study(1,name="Package identifier")
        self.choose("ask","finish")
        self.assertEqual(self.finish(1,"package")["state"],"completed")
        self.assertIn("ask",self.prompts[0][1])
        self.assertEqual(self.prompts[0][0]["open_need"],"Package identifier")
        self.assertEqual(len([r for r in self.page(1)["records"] if r["kind"]=="opportunity"]),2)

    def test_method_published_then_tried_with_unrelated_terms(self):
        self.study(examples=workers.TRAIN)
        self.choose("learn", "try_own", "ask", "share_1")
        result = self.finish(0, "package")
        self.assertEqual((result["model_calls"], result["tool_calls"], result["posted"]), (4, 2, 2))
        self.assertEqual(result["answers"], {"0": "package"})
        self.review(result["posted"])
        self.study(1, "second", name="Retrieve target", checks=workers.BLIND)
        self.choose("try_2", "try_2")
        result = self.finish(1, "second")
        self.assertEqual((result["model_calls"], result["tool_calls"]), (2, 2))
        self.assertEqual(result["answers"], {"0": "second"})
        self.assertFalse(self.prompts[-2][0]["candidates"]["try_2"]["checked_here"])
        self.assertTrue(self.prompts[-1][0]["candidates"]["try_2"]["checked_here"])
        self.assertEqual([a["kind"] for a in result["attempts"]], ["model", "check", "model", "reuse"])
        row = self.method()
        self.assertTrue(row["recommended"])
        self.assertEqual((row["checks"], row["uses"]), (1, 1))
        self.assertNotIn("first{", json.dumps(self.published()))
        for case in workers.TRAIN + workers.BLIND:
            self.assertNotIn(case["input"], str(self.prompts))
        self.assertIsNone(result["cost_micros"])

    def test_choose_direct_answer_after_independent_method_use(self):
        self.seed()
        self.study(1, "second", checks=workers.BLIND,
                   cases=[workers.diagnostic("second"), dict(input="direct",output="direct")])
        self.choose("try_2", "try_2", "answer:direct")
        result = self.finish(1,"second")
        self.assertEqual(result["answers"], {"0":"second","1":"direct"})
        self.assertEqual((result["model_calls"],result["tool_calls"]), (3,2))
        self.assertEqual([a["kind"] for a in result["attempts"]],
                         ["model","check","model","reuse","model"])
        prompt, choices = self.prompts[-1]
        self.assertIn("try_2", choices)
        self.assertTrue(prompt["candidates"]["try_2"]["checked_here"])
        self.assertEqual(prompt["input"], "direct")
        row = self.method()
        self.assertEqual((row["checks"],row["uses"],row["recommended"]), (1,1,True))

    def test_ignore_method_and_answer_locally(self):
        self.seed()
        self.study(1, "direct", checks=workers.BLIND)
        self.choose("answer:direct")
        result = self.finish(1, "direct")
        self.assertIn("try_2", self.prompts[-1][1])
        self.assertEqual((result["passed"], result["tool_calls"]), (1, 0))
        self.assertFalse(self.method()["recommended"])

    def test_wait_is_free_until_a_new_method_arrives(self):
        self.study(1, checks=workers.BLIND)
        self.choose("wait")
        self.assertEqual([self.tick(1) for _ in range(3)], ["waiting"] * 3)
        self.assertEqual(self.models.call_count, 1)
        self.seed()
        self.choose("try_2", "try_2")
        self.assertEqual(self.finish(1, "package")["model_calls"], 3)

    def test_wait_does_not_block_other_work(self):
        self.study()
        self.choose("wait")
        self.assertEqual(self.tick(0), "waiting")
        self.study(key="other", public=False)
        self.choose("answer:other")
        for _ in range(4):
            self.tick(0)
        self.assertEqual(self.report(0, "other")["passed"], 1)
        self.assertEqual(self.models.call_count, 2)

    def test_independent_call_and_sandbox_allowances(self):
        self.study(calls=1, batches=0, examples=workers.TRAIN)
        self.choose("answer:bad")
        result = self.finish(0, "package")
        self.assertNotIn("learn", self.prompts[0][1])
        self.assertEqual((result["model_calls"], result["passed"], result["tool_calls"]), (1, 0, 0))

    def test_rejected_answers_leave_untouched_cases_and_approved_retries_available(self):
        cases=[workers.diagnostic("first"),workers.diagnostic("second")]
        self.study(public=False,calls=6,batches=0,cases=cases)
        self.choose("answer:bad1","answer:second","answer:bad2","answer:first")
        result=self.finish(0,"package")
        self.assertEqual(result["answers"],{"0":"first","1":"second"})
        self.assertEqual((result["model_calls"],result["passed"],result["tool_calls"]),(4,2,0))
        self.assertEqual([p["input"] for p,_ in self.prompts],
                         [cases[0]["input"],cases[1]["input"],cases[0]["input"],cases[0]["input"]])
        self.assertEqual([p["rejected_answers"] for p,_ in self.prompts],
                         [[],[],["bad1"],["bad1","bad2"]])
        self.assertEqual([a["ok"] for a in result["attempts"]],[False,True,False,True])
        self.assertTrue(all(set(actions)=={"answer","finish"} for _,actions in self.prompts))
        self.assertFalse(self.packets)

    def test_unsolved_case_can_use_full_allowance_without_exceeding_it(self):
        self.study(public=False,calls=3,batches=0)
        self.choose("answer:bad1","answer:bad2","answer:bad3")
        result=self.finish(0,"package")
        self.assertEqual((result["model_calls"],result["passed"],result["tool_calls"]),(3,0,0))
        self.assertEqual(self.models.call_count,3)
        self.assertEqual([p["rejected_answers"] for p,_ in self.prompts],[[],["bad1"],["bad1","bad2"]])
        self.assertEqual(self.tick(0),"idle")
        self.assertFalse(self.packets)

    def test_rejected_history_does_not_block_a_later_approved_choice(self):
        raw='"'*31000
        self.study(public=False,calls=10,batches=0,cases=[dict(input=raw,output="yes")])
        misses=[str(i)+"x"*239 for i in range(9)]
        self.choose(*["answer:"+answer for answer in misses],"answer:yes")
        result=self.finish(0,"package")
        self.assertEqual((result["model_calls"],result["passed"],result["tool_calls"]),(10,1,0))
        packet,_=self.prompts[-1]
        self.assertEqual(packet["input"],raw)
        history=packet["rejected_answers"]
        self.assertTrue(0<len(history)<len(misses))
        self.assertEqual(history,misses[-len(history):])
        self.assertFalse(self.packets)

    def test_private_study_keeps_last_decision_after_reopening_full_feedback(self):
        self.enterContext(patch.dict(os.environ, TEST_PEER_ROUTE="synthetic-receipt-only"))
        for wrong in ("wrong","x"*240,"🍎"*240):
            with self.subTest(answer_bytes=len(wrong.encode())), TemporaryDirectory() as root:
                path=Path(root)/"personal"
                agent=Agent.create(path,"Analyst")
                route="openai:test-chat"
                with agent.store(write=True) as db:
                    agent_inference.grant(db,agent.actor,route=route,private=True,calls=64,
                        key_env="TEST_PEER_ROUTE",input_rate=10,output_rate=5,budget_micros=50000)
                agent.prefer(route)
                work.approve(agent,operation="final",objective="G"*3750,topic="Package",
                             cases=[workers.diagnostic("yes")],calls=64,batches=0,choose=True,allow_paid=True)
                self.prompts.clear()
                self.models.reset_mock()
                self.choose(*(["answer:"+wrong]*63+["answer:yes"]))
                def wake():
                    return work.advance(Agent(path))
                for _ in range(63):
                    self.assertEqual(wake(),"ready")
                # An older worker could pin the full decision, then exit
                # before any provider reservation for its oversized prompt.
                with patch.object(agent_inference,"PROMPT_BYTES",128000), \
                     patch.object(agent_inference,"infer",side_effect=workers.Interrupted), \
                     self.assertRaises(workers.Interrupted):
                    wake()
                with patch.object(work.Study,"finish",side_effect=workers.Interrupted), \
                     self.assertRaises(workers.Interrupted):
                    wake()
                pending=work.report(Agent(path),"final")
                self.assertEqual((pending["model_calls"],pending["passed"]),(64,0))
                self.assertEqual([wake(),wake(),wake()],["ready","completed","idle"])
                result=work.report(Agent(path),"final")
                self.assertEqual((result["model_calls"],result["tool_calls"],result["passed"]),(64,0,1))
                self.assertEqual((result["cost_micros"],pending["cost_micros"]),(64*3,64*3))
                self.assertEqual(len({a["receipt"] for a in result["attempts"]}),64)
                self.assertEqual(self.models.call_count,64)
                self.assertEqual([p["decisions_left"] for p,_ in self.prompts],list(range(64,0,-1)))
                sent=self.prompts[-1][0]["rejected_answers"]
                self.assertGreater(len(sent),0)
                self.assertEqual(len(sent)<63,len(wrong.encode())>240)
                with agent.store() as db:
                    progress=json.loads(work._row(db,"final")["progress"])
                self.assertEqual(progress["rejected"]["0"],[wrong]*63)

    def test_case_that_cannot_fit_alone_holds_before_reserving(self):
        self.study(public=False,calls=2,batches=0,cases=[dict(input='"'*32300,output="yes")])
        result=self.finish(0,"package",state="held")
        self.assertEqual(result["model_calls"],0)
        self.assertEqual(self.tick(0),"idle")
        self.models.assert_not_called()
        self.assertFalse(self.packets)

    def test_zero_allowance_and_explicit_finish_do_not_retry(self):
        self.study(public=False,calls=0,batches=0)
        result=self.finish(0,"package")
        self.assertEqual((result["model_calls"],result["passed"],result["tool_calls"]),(0,0,0))
        self.models.assert_not_called()
        self.study(key="stop",public=False,calls=6,batches=0)
        self.choose("answer:bad1","answer:bad2","finish")
        result=self.finish(0,"stop")
        self.assertEqual((result["model_calls"],result["passed"],result["tool_calls"]),(3,0,0))
        self.assertEqual(self.models.call_count,3)
        self.assertIn("answer",self.prompts[-1][1])
        self.assertEqual(self.prompts[-1][0]["rejected_answers"],["bad1","bad2"])
        self.assertFalse(self.packets)

    def test_unaffordable_revision_leaves_choices_for_independent_cases(self):
        self.study(public=False, examples=workers.TRAIN)
        self.choose("learn", "try_own")
        first = self.finish(0, "package")
        cases = [workers.diagnostic("unknown"), workers.diagnostic("second")]
        work.approve(self.team.reopen(0), operation="tiny", objective=self.team.goal,
                     topic="Package identifier", cases=cases, examples=workers.BLIND,
                     calls=2, batches=1, choose=True)
        self.choose("answer:bad", "answer:second")
        with patch.object(workers.agent_wasm, "run", side_effect=AssertionError("Revision cannot fit.")):
            result = self.finish(0, "tiny", state="held")
        for (prompt, actions), case in zip(self.prompts[2:], cases, strict=True):
            self.assertEqual(set(actions), {"answer", "finish"})
            self.assertEqual(prompt["input"], case["input"])
            self.assertEqual(prompt["rejected_answers"], [])
        self.assertEqual(result["answers"], {"1": "second"})
        self.assertIn("batches", result["waiting"])
        self.assertEqual((result["model_calls"], result["tool_calls"], self.models.call_count), (2, 0, 4))
        self.assertFalse(self.packets)
        workers.pilot._reconcile(self.team, 0, first["attempts"] + result["attempts"])

    def test_revision_estimate_rechecked_after_choice_before_sandbox(self):
        self.study(public=False, examples=workers.TRAIN, batches=1, calls=1)

        def create_parent():
            agent = self.team.reopen(0)
            work.approve(agent, operation="other", objective=self.team.goal, topic="Package identifier",
                         cases=[workers.diagnostic("other")], examples=workers.BLIND, calls=0, batches=1)
            self.assertEqual(work.advance(agent, operation="other"), "ready")
            self.assertEqual(work.advance(self.team.reopen(0), operation="other"), "completed")

        self.choose("learn", during=create_parent)
        with patch.object(workers.agent_wasm, "run", wraps=workers.agent_wasm.run) as sandbox:
            result = self.finish(0, "package", state="held")
        self.assertEqual((self.models.call_count, sandbox.call_count), (1, 1))
        self.assertEqual((result["model_calls"], result["tool_calls"]), (1, 0))
        self.assertEqual(result["attempts"][0]["choice"], "learn")
        self.assertIn("batches", result["waiting"])
        self.assertFalse(self.packets)
        workers.pilot._reconcile(self.team, 0, self.report(0, "other")["attempts"] + result["attempts"])

    def test_explicit_paid_permission(self):
        self.study(paid=True)
        self.assertEqual(self.tick(0), "held")
        self.models.assert_not_called()
        self.study(key="second", paid=True, allow_paid=True)
        self.choose("answer:second")
        result = self.finish(0, "second")
        self.assertEqual((result["model_calls"], result["passed"]), (1, 1))
        self.assertGreater(result["cost_micros"], 0)

    def test_private_only_has_no_shared_actions(self):
        self.study(public=False)
        self.choose("answer:package")
        self.assertEqual(self.finish(0, "package")["passed"], 1)
        self.assertEqual(set(self.prompts[0][1]), {"answer", "finish"})
        self.assertFalse(self.packets)

    def test_pause_before_recovery_blocks_the_paid_choice(self):
        self.study(paid=True, allow_paid=True)
        self.choose("ask", during=lambda: self.team.reopen(0).pause())
        self.assertEqual(self.tick(0), "busy")
        self.team.reopen(0).resume()
        self.assertEqual(self.tick(0), "held")
        self.assertEqual(self.report(0, "package")["model_calls"], 1)
        self.assertFalse(self.published())

    def test_stopped_during_response_keeps_the_receipt_only(self):
        self.study(paid=True, allow_paid=True)
        self.choose("ask", during=lambda: work.stop(self.team.reopen(0), "package"))
        self.assertEqual(self.tick(0), "busy")
        self.assertEqual(self.tick(0), "idle")
        result = self.report(0, "package")
        self.assertEqual((result["state"], result["model_calls"]), ("stopped", 1))
        self.assertGreater(result["cost_micros"], 0)
        self.assertFalse(self.published())

    def test_changed_route_after_reservation_never_applies_a_proposal(self):
        self.study()
        def revoke():
            agent = self.team.reopen(0)
            with agent.store(write=True) as db:
                agent_inference.revoke(db, agent.actor, "llama:offline")
        self.choose("ask", during=revoke)
        self.assertEqual(self.tick(0), "held")
        self.assertEqual(self.report(0, "package")["model_calls"], 1)
        self.assertFalse(self.published())

    def test_restart_uses_the_completed_receipt_once(self):
        self.study(examples=workers.TRAIN)
        self.choose("learn")
        with patch.object(work.Study, "create", side_effect=workers.Interrupted):
            with self.assertRaises(workers.Interrupted):
                self.tick(0)
        self.assertEqual(self.report(0, "package")["model_calls"], 1)
        self.assertEqual(self.tick(0), "ready")
        result = self.report(0, "package")
        self.assertEqual(self.models.call_count, 1)
        self.assertEqual((result["model_calls"], result["tool_calls"]), (1, 1))

    def test_uncertain_provider_never_replayed(self):
        self.study(paid=True, allow_paid=True)
        self.models.side_effect = TimeoutError
        self.assertEqual([self.tick(0) for _ in range(3)], ["unknown"] * 3)
        self.assertEqual(self.models.call_count, 1)
        result = self.report(0, "package")
        self.assertEqual(result["model_calls"], 1)
        self.assertIsNone(result["cost_micros"])
        self.assertFalse(self.published())
