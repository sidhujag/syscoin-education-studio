"""Real worker decisions and signed posts with synthetic provider receipts."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent
from tests import test_agent_channel_media as channel, test_agent_decisions as decisions
from tests import test_agent_initiative as board, provider_fixtures as http
from tests.native_work_fixture import openai_reply


NOTE = "Your recorded model usage by request start."
HOUR = "1h 1 request, 93 in/17 out tokens, $0.000742"


def billed(connection,value):
    def respond():
        doc=openai_reply(connection,value)
        doc["usage"]=dict(input_tokens=93, output_tokens=17, cost_micros=742)
        return http.reply(doc)
    return respond


class Feedback(TestCase):
    def fixture(self, cls):
        f = cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_new_model_sees_prior_usage_after_restart(self):
        f = self.fixture(decisions.Decisions)
        self.enterContext(patch.dict(os.environ, DECISION_MODEL="synthetic-decision-credential"))
        f.grant(route=decisions.OPENAI, key_env="DECISION_MODEL", payer="private-builder",
                budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"])
        f.remote.getresponse.side_effect = billed(f.remote,dict(action="answer", text="stdio", next="keep"))
        goal = f.a.goal(decisions.OBJECTIVE, text=decisions.LOG)
        self.assertEqual(f.a.run(goal=goal, route=decisions.OPENAI, decide=True)["state"], "completed")
        cold = Agent(f.a.path)
        f.reply("answer", "Linking.")
        goal = cold.goal("Which step failed?", text="Compile passed. Linking failed.")
        self.assertEqual(cold.run(goal=goal, route=decisions.LLAMA, decide=True)["state"], "completed")
        system, user = json.loads(f.llama.request.call_args.kwargs["body"])["messages"]
        self.assertEqual(system["role"], "system")
        self.assertIn(HOUR, system["content"])
        self.assertNotIn("private-builder", str([system, user]))
        self.assertNotIn(HOUR, str(user))
        f.remote.request.assert_called_once()
        f.llama.request.assert_called_once()

    def test_addressed_channel_excludes_private_feedback(self):
        room = self.fixture(channel.Worker)
        worker = room.w
        dm = worker.incoming()
        self.assertEqual(worker.wake(), "completed")
        post = room.share()
        self.assertEqual(worker.wake(), "completed")
        owner, shared = worker.payloads()
        self.assertIn(NOTE, owner["instructions"])
        self.assertIn("Everyone in this channel", shared["instructions"])
        self.assertNotIn(NOTE, str(shared))
        self.assertNotIn(NOTE, str(room.f.p.sent))
        self.assertEqual([r["event"] for r in worker.requests("deliver")], [dm, post])

    def proposal(self, text, *, posted):
        f = self.fixture(board.Initiative)
        f.grant(paid=True)
        f.approve(allow_paid=True, calls=3)  # A third call is available if the worker retries.
        f.remote.getresponse.side_effect = billed(f.remote,board.NEED)
        self.assertEqual(f.wake(), "ready")
        need, = f.b.sync()["records"]
        f.grant(1)
        f.approve(1)
        f.answer(dict(board.IDEA, action="contribute_" + str(need["id"])))
        self.assertEqual(f.wake(1), "ready")
        before = f.b.sync()["records"]
        f.remote.getresponse.side_effect = billed(f.remote,dict(board.IDEA, text=text))
        self.assertEqual(f.wake(), "ready")
        self.assertIn(HOUR, json.loads(f.remote.request.call_args.kwargs["body"])["instructions"])
        self.assertEqual([f.wake(), f.wake()], ["waiting", "waiting"])
        self.assertEqual(f.remote.request.call_count, 2)
        after = f.b.sync()["records"]
        if posted:
            self.assertEqual(after[0]["body"], text)
        else:
            self.assertEqual(after, before)
        with f.w.reopen(0).store() as db:
            receipts = db.execute("SELECT state,cost,inputs,outputs FROM agent_model_runs ORDER BY rowid")
            second = "completed" if posted else "failed"
            self.assertEqual(list(map(tuple, receipts)), [("completed", 742, 93, 17), (second, 742, 93, 17)])

    def test_echoed_window_is_withheld_but_still_metered(self):
        self.proposal("Progress update. " + HOUR + ".", posted=False)

    def test_unrelated_numbers_are_publishable(self):
        self.proposal("Compile 93 targets and inspect 17 outputs.", posted=True)
