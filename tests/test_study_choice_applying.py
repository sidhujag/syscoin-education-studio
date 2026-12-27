"""A settled local choice is not a failed study attempt before its checkpoint."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference, agent_models, agent_peer_work as work
from studio.cloud_usage import Usage
from tests.test_agent_peer_work import Interrupted, Workers


class ApplyingChoice:
    def test_exact_choice_receipt_pending_after_interrupted_checkpoint(self):
        f=Workers()
        self.addCleanup(f.doCleanups)
        f.start(deny_network=self.deny_network)
        def prepare(operation):
            agent=f.team.reopen(0)
            with agent.store(write=True) as db:
                agent_inference.grant(db,agent.actor,route="llama:offline",private=True,calls=8)
            agent.prefer("llama:offline")
            f.approve(0,operation,[dict(input="Build checked.",output="ready")],
                      choose=True,share=False,batches=0)
            return agent

        def advance(operation):
            return work.advance(f.team.reopen(0),operation=operation,transport=f.transport)

        def report(operation):
            return work.report(f.team.reopen(0),operation)

        choice=json.dumps(dict(action="answer",answer="ready")),Usage((8,3),{},cost_micros=0)
        prepare("recover")
        with patch.object(agent_models,"complete",return_value=choice) as model:
            with patch.object(work.Study,"finish",side_effect=Interrupted),self.assertRaises(Interrupted):
                advance("recover")
            # A cold read counts the settled receipt, not an evaluated failure.
            pending=report("recover")
            self.assertEqual((pending["state"],pending["model_calls"],pending["passed"],pending["attempts"]),
                             ("ready",1,0,[]))
            applying,=pending["applying"]
            self.assertEqual((applying["state"],applying["choice"],applying["cost_micros"]),("completed","answer",0))
            self.assertEqual(report("recover"),pending)
            self.assertEqual(advance("recover"),"ready")
            self.assertEqual(advance("recover"),"completed")
            final=report("recover")
            self.assertEqual((final["model_calls"],final["passed"],final["answers"]),(1,1,{"0":"ready"}))
            self.assertNotIn("applying",final)
            attempt,=final["attempts"]
            self.assertTrue(attempt["ok"])
            self.assertEqual(attempt["receipt"],applying["receipt"])
            self.assertEqual(model.call_count,1)

        agent=prepare("stopped")
        with patch.object(agent_models,"complete",return_value=choice) as model:
            with patch.object(work.Study,"finish",side_effect=Interrupted),self.assertRaises(Interrupted):
                advance("stopped")
            applying,=report("stopped")["applying"]
            work.stop(agent,"stopped")
            stopped=report("stopped")
            self.assertNotIn("applying",stopped)
            attempt,=stopped["attempts"]
            self.assertEqual((stopped["state"],stopped["model_calls"],stopped["passed"],attempt["receipt"],attempt["ok"]),
                             ("stopped",1,0,applying["receipt"],False))
            self.assertEqual(advance("stopped"),"stopped")
            self.assertEqual(model.call_count,1)

        prepare("unknown")
        with patch.object(agent_models,"complete",side_effect=TimeoutError) as model:
            self.assertEqual(advance("unknown"),"unknown")
            unknown=report("unknown")
            self.assertNotIn("applying",unknown)
            attempt,=unknown["attempts"]
            self.assertEqual((unknown["model_calls"],unknown["passed"],attempt["state"],attempt["ok"]),(1,0,"unknown",False))
            self.assertEqual(advance("unknown"),"unknown")
            self.assertEqual(model.call_count,1)
        prepare("failed")
        with patch.object(agent_models,"complete",return_value=("invalid choice",Usage((8,3),{},cost_micros=0))) as model:
            self.assertEqual(advance("failed"),"held")
            failed=report("failed")
            self.assertNotIn("applying",failed)
            attempt,=failed["attempts"]
            self.assertEqual((failed["model_calls"],failed["passed"],attempt["ok"]),(1,0,False))
            self.assertEqual(advance("failed"),"held")
            self.assertEqual(model.call_count,1)
        self.assertFalse(f.packets)
        f.team.service.swarm.org_api_request.assert_not_called()


class GuardedChoice(ApplyingChoice,TestCase):
    deny_network=True


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
class UnguardedChoice(ApplyingChoice,TestCase):
    deny_network=False
