"""Cold personal worker recovery with signed local board exchanges."""
import json
from unittest import skipUnless
from unittest.mock import patch

from studio import agent_inference, agent_models, agent_peer_work as work, agent_peers, agent_wasm
from studio.cloud_usage import Usage
from tests.test_agent_peer_work import BLIND, TRAIN, Interrupted, Workers, diagnostic, kinds, pilot


def structured(agent):
    with agent.store(write=True) as db:
        agent_inference.grant(db,agent.actor,route="llama:offline",private=True,calls=5)
    agent.prefer("llama:offline")


class Attempts(Workers):
    def setUp(self):
        self.start()

    def test_unsettled_choice_yields_to_independent_private_work(self):
        reader = self.team.reopen(1)
        structured(reader)
        self.approve(1,"choice",[diagnostic("pending")],choose=True)
        with patch.object(agent_models,"complete",side_effect=TimeoutError) as model:
            self.assertEqual(self.tick(1),"unknown")
            self.assertEqual(model.call_count,1)
        reader.prefer("local:extractive")
        self.approve(1,"private",[dict(input="ready",output="ready")],share=False,batches=0)
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            for _ in range(6):
                self.tick(1)
            self.assertEqual(model.call_count,1)
        self.assertEqual(self.report(1,"private")["answers"],{"0":"ready"})
        pending = self.report(1,"choice")
        self.assertEqual((pending["model_calls"],pending["passed"],pending["cost_micros"]),(1,0,0))
        self.assertFalse(self.published())

    def test_new_wait_decision_consumes_one_poll_only(self):
        structured(self.team.reopen(0))
        work.approve(self.team.reopen(0),operation="monitor",objective=self.team.goal,
                     topic=pilot.TOPIC,cases=BLIND[:1],calls=2,batches=0,choose=True,
                     share=True,transport=self.transport)
        reply = json.dumps(dict(action="wait",answer="")),Usage((11,7),{},cost_micros=0)
        with patch.object(agent_models,"complete",return_value=reply) as model:
            states = [work.advance(self.team.reopen(0),transport=self.transport,distinguish_wait=True)
                      for _ in range(3)]
        self.assertEqual(states,["waited","waiting","waiting"])
        self.assertEqual((model.call_count,self.report(0,"monitor")["state"]),(1,"waiting"))

    def test_unknown_ordinary_call_survives_stop(self):
        # Two workers can observe equal or backwards clocks on consecutive polls.
        self.enterContext(patch.object(work.time,"time_ns",return_value=100))
        self.approve(0,"first",BLIND[:1],share=False)
        with patch.object(agent_models,"complete",side_effect=Interrupted),self.assertRaises(Interrupted):
            self.tick(0)
        self.approve(0,"second",[dict(input="ready",output="ready")],share=False)
        for _ in range(5):
            self.tick(0)
        self.assertEqual(self.report(0,"second")["passed"],1)
        work.stop(self.team.reopen(0),"first")
        first = self.report(0,"first")
        self.assertEqual((first["state"],first["model_calls"],first["passed"],first["cost_micros"]),
                         ("stopped",1,0,None))

    def test_completed_receipt_before_checkpoint_is_counted_once(self):
        self.approve(0,"recover",[dict(input="ready",output="ready")],share=False)
        with patch.object(work.Study,"finish",side_effect=Interrupted),self.assertRaises(Interrupted):
            self.tick(0)
        pending = self.report(0,"recover")
        self.assertEqual((pending["model_calls"],pending["passed"],pending["attempts"]),(1,0,[]))
        self.assertEqual(pending["applying"][0]["state"],"completed")
        with patch.object(agent_models,"complete",side_effect=AssertionError("Already settled.")):
            final = self.finish(0,"recover")
        self.assertEqual((final["model_calls"],final["passed"]),(1,1))
        self.assertEqual(final["attempts"][0]["receipt"],pending["applying"][0]["receipt"])

    def test_stop_after_dispatch_counts_call_without_accepting_answer(self):
        self.approve(0,"stop",[dict(input="ready",output="ready")],share=False)
        original = agent_models.complete
        def stop(*args,**kwargs):
            reply = original(*args,**kwargs)
            work.stop(self.team.reopen(0),"stop")
            return reply
        with patch.object(agent_models,"complete",side_effect=stop):
            self.assertEqual(self.tick(0),"busy")
        result = self.report(0,"stop")
        self.assertEqual((result["model_calls"],result["passed"],result["state"]),(1,0,"stopped"))
        pilot._reconcile(self.team,0,result["attempts"])

    def test_failed_call_and_preflight_hold_cost_different_allowances(self):
        self.approve(0,"issued",[dict(input=" ".join(f"object_{i}.o" for i in range(1060)),
                                      output="unknown")],share=False)
        self.assertEqual(self.tick(0),"held")
        self.assertEqual(self.report(0,"issued")["model_calls"],1)
        self.approve(0,"blocked",BLIND[:1],share=False)
        agent = self.team.reopen(0)
        with agent.store(write=True) as db:
            agent_inference.revoke(db,agent.actor,"local:extractive")
        self.assertEqual(self.tick(0),"held")
        self.assertEqual(self.report(0,"blocked")["model_calls"],0)


@skipUnless(agent_wasm.engine_path(),"Requires the tools extra.")
class Evidence(Workers):
    def setUp(self):
        self.start()
        self.target = self.make()["posted"]

    def stage(self):
        self.approve(1,"first",[diagnostic("amber")],checks=BLIND)
        self.assertEqual([self.tick(1),self.tick(1)],["ready","ready"])
        self.assertEqual(kinds(self.report(1,"first")),["model","check"])

    def withdraw(self, index, target):
        client = agent_peers.Client(self.team.reopen(index),self.transport)
        client.withdraw(target,grant=client.sync()["grant"],operation="retire")

    def fresh_checks(self):
        work.stop(self.team.reopen(1),"first")
        self.approve(1,"next",[diagnostic("orchid")],checks=[diagnostic("copper"),diagnostic("bronze")])
        result = self.finish(1,"next")
        self.assertEqual(kinds(result),["model","check","reuse"])
        self.assertEqual(result["answers"],{"0":"orchid"})
        self.assertEqual((self.method()["checks"],self.method()["uses"]),(1,1))

    def test_unpublished_pass_needs_new_checks(self):
        self.stage()
        self.fresh_checks()

    def test_withdrawn_pass_needs_new_checks(self):
        self.stage()
        self.assertEqual(self.tick(1),"ready")
        self.withdraw(1,next(r["id"] for r in self.page()["records"] if r["result"]=="pass"))
        self.fresh_checks()

    def test_withdrawal_while_pass_in_flight_stops_retries(self):
        self.stage()
        def retire(packet):
            if packet["data"]["action"]=="publish":
                self.withdraw(0,self.target)
            return self.transport(packet)
        self.assertEqual(self.tick(1,retire),"check slot")
        self.assertEqual([self.tick(1),self.tick(1)],["held","idle"])
        self.assertEqual([r["result"] for r in self.published() if r["kind"]=="evidence"],["pass"])
        self.assertEqual(self.method()["checks"],0)

    def test_lost_committed_pass_settles_after_withdrawal(self):
        self.stage()
        def lose(packet):
            reply = self.transport(packet)
            if packet["data"]["action"]=="publish":
                self.withdraw(0,self.target)
                raise TimeoutError
            return reply
        self.assertEqual(self.tick(1,lose),"check slot")
        self.assertEqual(self.tick(1),"ready")
        self.assertEqual(self.packets[-1]["data"]["action"],"receipt")
        self.assertEqual(self.tick(1),"waiting")
        self.assertEqual(kinds(self.report(1,"first")),["model","check"])

    def test_unavailable_receipt_keeps_exact_intent_until_signed_noncommit(self):
        self.stage()
        missed = []
        def offline(packet):
            missed.append(packet["data"])
            raise TimeoutError
        self.assertEqual([self.tick(1,offline),self.tick(1,offline)],["check slot"]*2)
        self.assertEqual([r["action"] for r in missed],["publish","receipt"])
        self.assertEqual(self.tick(1),"ready")
        sent, = [p["data"] for p in self.packets if p["data"]["action"]=="publish"
                 and p["data"]["item"]["kind"]=="evidence"]
        self.assertEqual(sent,missed[0])
        self.assertEqual(sum(p["data"]["action"]=="receipt" for p in self.packets),1)
        self.assertEqual(kinds(self.finish(1,"first")),["model","check","reuse"])

    def test_withdrawn_pass_before_use_report_keeps_private_answer(self):
        self.stage()
        self.assertEqual([self.tick(1),self.tick(1)],["ready","ready"])
        self.withdraw(1,next(r["id"] for r in self.page()["records"] if r["result"]=="pass"))
        self.assertEqual([self.tick(1),self.tick(1),self.tick(1)],["check slot","held","idle"])
        self.assertEqual(self.report(1,"first")["answers"],{"0":"amber"})
        self.assertEqual((self.method()["checks"],self.method()["uses"]),(0,0))
        self.assertEqual(sum(r.get("result")=="used" for r in self.published()),1)

    def test_two_assignments_publish_one_implementation(self):
        self.approve(0,"second",[diagnostic("separate")],examples=TRAIN,batches=4)
        result = self.finish(0,"second")
        self.assertEqual((result["answers"],result["posted"]),({"0":"separate"},0))
        self.assertEqual(sum(r["kind"]=="contribution" for r in self.published()),1)

    def test_unavailable_check_is_private_and_later_validation_can_run(self):
        self.approve(1,"unavailable",[diagnostic("first")],checks=BLIND)
        with patch.object(agent_wasm,"engine_path",return_value=None):
            result = self.finish(1,"unavailable",state="waiting")
        self.assertEqual((result["tool_calls"],result["executions"]),(1,0))
        self.assertFalse(self.method()["contested"])
        work.stop(self.team.reopen(1),"unavailable")
        self.approve(1,"restored",[diagnostic("second")],checks=BLIND)
        self.assertEqual(self.finish(1,"restored")["passed"],1)
        self.assertTrue(self.method()["recommended"])

    def test_unavailable_reuse_preserves_prior_evidence(self):
        self.stage()
        self.finish(1,"first")
        self.approve(1,"offline",[diagnostic("new")],batches=1)
        with patch.object(agent_wasm,"engine_path",return_value=None):
            failed = self.finish(1,"offline")
        self.assertEqual((failed["tool_calls"],failed["executions"],failed["passed"]),(1,0,0))
        self.assertTrue(self.method()["recommended"])
        self.approve(1,"restored",[diagnostic("later")],batches=1)
        self.assertEqual(kinds(self.finish(1,"restored")),["model","reuse"])

    def test_next_decision_sees_current_check_even_without_new_examples(self):
        self.stage()
        self.finish(1,"first")
        structured(self.team.reopen(1))
        def choose(route,prompt,**kwargs):
            action = "try_"+str(self.target)
            self.assertTrue(json.loads(prompt)["candidates"][action]["checked_here"])
            return json.dumps(dict(action=action,answer="")),Usage((15,8),{},cost_micros=0)
        with patch.object(agent_models,"complete",side_effect=choose):
            for key,checks in (("fresh",None),("extra",[diagnostic("copper"),diagnostic("steel")])):
                self.approve(1,key,[diagnostic(key)],choose=True,checks=checks,batches=1)
                self.assertEqual(kinds(self.finish(1,key)),["model","reuse"])

    def test_old_board_response_does_not_authorize_use(self):
        self.stage()
        self.finish(1,"first")
        self.approve(1,"old",[diagnostic("extra")])
        original = agent_peers.Client.fetch
        def previous(*args,**kwargs):
            data = original(*args,**kwargs)
            data.pop("validation")
            return data
        with patch.object(agent_peers.Client,"fetch",previous):
            blocked = self.finish(1,"old",state="waiting")
        self.assertEqual(kinds(blocked),["model"])
