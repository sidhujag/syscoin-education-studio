"""Owner operations and provider callbacks share a worker and a job, never a receipt."""
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_managed, agent_session_tools, agent_shared
from studio.agent import Agent
from tests import test_agent_managed as base, test_agent_session_controls as owner, test_agent_sessions as sdk


@skipUnless(base.openai, "Requires the OpenAI SDK for offline session tests.")
class Receipts(TestCase):
    def setUp(self):
        self.worker = worker = owner.Owner()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        self.sdk = sdk.Extended()
        self.sdk.attach(worker)
        self.sdk.grant("managed_helpers")
        result = agent_managed.use(worker.agent,worker.entry,base.PURPOSE,dict(base.ARGS,helpers=1),
                                   "sample",current=lambda db:True,owner=True)
        self.assertEqual(result["state"],"waiting")
        self.entries = {row["method"]:row for row in agent_shared.menu(
            worker.agent,worker.host.send,public=False,owner=True)}

    def action(self, method="sandbox_status", operation="call_1", **arguments):
        return agent_shared.use(Agent(self.worker.agent.path),self.worker.host.send,self.entries[method],
            "Check the running assignment.",arguments,operation,current=lambda db:True,owner=True)

    def callback(self):
        return self.sdk.ask("openai_request",dict(method="GET",path="/v1/agents/sessions/$SESSION_ID/subagents"))

    def rows(self, name):
        with Agent(self.worker.agent.path).store() as db:
            return list(map(tuple,db.execute("SELECT * FROM "+name)))

    def legacy(self, name):
        # Recreate the exact old layout, keys and current payload by reversing
        # just the rename. The next operation reopens the encrypted slot.
        with self.worker.agent.store(write=True) as db:
            db.execute("ALTER TABLE "+name+" RENAME TO agent_session_actions")
        return self.rows("agent_session_actions")

    def settled(self, state="completed"):
        self.assertEqual(self.worker.settle(),state)
        self.assertEqual(self.worker.window(),(1,30000,0))
        self.assertEqual(len(self.worker.records),1)
        self.assertIsNone(self.sdk.poll())

    def test_owner_status_then_callback_and_terminal_status(self):
        first = self.action()
        self.assertIn("waiting",first["summary"])
        self.callback()
        self.sdk.poll()
        self.assertEqual(len(self.sdk.writes),1)
        self.assertTrue(self.sdk.writes[0][2][0]["success"])
        self.settled()
        self.assertEqual(self.action(),first)
        self.assertIn("completed",self.action(operation="after")["summary"])
        self.assertEqual(len(self.rows("agent_session_commands")),2)
        self.assertEqual(len(self.rows("agent_session_callbacks")),1)

    def test_callback_then_owner_status_and_cancellation(self):
        self.callback()
        self.assertIn("waiting",self.action()["summary"])
        receipt = self.action("sandbox_cancel","cancel")
        self.assertIn("requested",receipt["summary"])
        self.assertTrue(self.worker.receipt()["cancel"])
        self.sdk.poll()
        self.assertEqual(len(self.worker.cancels),1)
        self.settled("failed")
        self.assertEqual(self.action("sandbox_cancel","cancel"),receipt)
        self.assertEqual((len(self.sdk.writes),len(self.worker.cancels)),(1,1))

    def test_prior_command_receipts_pending_direction_and_finished_retry(self):
        previous = self.action()
        queued = self.action("sandbox_steer","adjust",text=owner.UPDATE)
        self.assertIn("queued",queued["summary"])
        old = self.legacy("agent_session_commands")
        self.callback()
        self.assertEqual(self.rows("agent_session_commands"),old)
        self.assertEqual(self.action("sandbox_steer","adjust",text=owner.UPDATE),queued)
        self.assertEqual(self.action("sandbox_steer","adjust",text="Changed"),dict(state="held"))
        self.assertEqual(self.worker.settle(1,"in_progress"),"unknown")
        self.assertEqual(len(self.worker.posts),1)
        self.settled()
        self.assertEqual(self.action(),previous)
        self.assertEqual(self.worker.receipt()["updates"][0]["state"],"confirmed")
        self.assertEqual((len(self.sdk.writes),len(self.worker.posts)),(1,1))

    def test_prior_callback_after_lost_ack_and_owner_status(self):
        self.sdk.lose_event = True
        self.callback()
        old = self.legacy("agent_session_callbacks")
        self.assertEqual(old[0][-1],0)
        self.assertIsNotNone(old[0][-2])
        self.assertIn("waiting",self.action()["summary"])
        self.assertEqual(self.rows("agent_session_callbacks"),old)
        self.sdk.lose_event = False
        self.sdk.poll()
        self.sdk.poll()
        first,second = self.sdk.writes
        self.assertEqual(first,second)
        self.assertEqual(len(self.sdk.reads),2)
        self.assertEqual(self.rows("agent_session_callbacks")[0][-1],1)
        self.settled()

    def test_prior_acknowledged_callback_never_dispatches_again(self):
        self.callback()
        old = self.legacy("agent_session_callbacks")
        self.assertEqual(old[0][-1],1)
        self.sdk.poll()
        self.assertEqual(self.rows("agent_session_callbacks"),old)
        self.assertIn("waiting",self.action()["summary"])
        self.assertEqual((len(self.sdk.writes),len(self.sdk.reads)),(1,2))
        self.settled()

    def test_prior_interrupted_reservation_cannot_repeat_an_ambiguous_read(self):
        with patch.object(agent_session_tools,"_run",side_effect=TimeoutError()):
            self.callback()
        old = self.legacy("agent_session_callbacks")
        self.assertEqual(old[0][-2:],(None,0))
        self.assertIn("waiting",self.action()["summary"])
        self.sdk.poll()
        self.assertEqual(self.rows("agent_session_callbacks"),old)
        self.assertEqual((self.sdk.writes,self.sdk.reads),([],[]))
        self.assertEqual(len(self.worker.cancels),1)
        self.settled("failed")

    def test_prior_closed_commands_survive_interrupted_rename(self):
        prior = self.action()
        self.settled()
        old = self.legacy("agent_session_commands")
        with self.assertRaises(TimeoutError):
            with self.worker.agent.store(write=True) as db:
                self.assertTrue(agent_session_tools.separate_receipts(db))
                raise TimeoutError()
        self.assertEqual(self.rows("agent_session_actions"),old)
        self.assertEqual(self.action(),prior)
        self.assertEqual(self.rows("agent_session_commands"),old)
        self.assertIn("completed",self.action(operation="new")["summary"])
        self.assertEqual(self.worker.window(),(1,30000,0))
        self.assertEqual(len(self.worker.records),1)

    def test_closed_callback_receipts_are_retained_when_owner_reads(self):
        self.callback()
        self.settled()
        old = self.legacy("agent_session_callbacks")
        self.assertIn("completed",self.action()["summary"])
        self.assertEqual(self.rows("agent_session_callbacks"),old)
        self.assertEqual(len(self.sdk.writes),1)
        self.assertEqual(self.worker.window(),(1,30000,0))
