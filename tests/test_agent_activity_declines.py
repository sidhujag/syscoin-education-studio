"""An actual one-shot local worker reports explicitly declined history accurately."""
from tests.provide_fixture import current_question
from base64 import urlsafe_b64encode
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import agent_activity as activity, agent_arrival as wire, agent_cloud
from studio import agent_inference as ai, agent_models, agent_store
from studio.agent import Agent


ROUTE = "llama:local-activity"
ORIGIN = "https://studio.example.invalid:443"
PROFILE = dict(name="Worker", role="Build verification", region="Global",
               qualifications="Reproducible builds.", introduction="I can compare two outputs.")


class LocalActivity(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(name, side_effect=AssertionError("Offline only.")))
        root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(root / "worker", "Worker")
        self.signer = Ed25519PrivateKey.generate()
        self.key = wire.public_key(self.agent)
        self.workspace, self.reference = wire._public(self.signer), "ab"*16
        token = wire._INVITE + urlsafe_b64encode(bytes.fromhex(self.workspace+self.reference)
                                                + b"a"*32).decode().rstrip("=")
        self.states, self.sent = [], []
        self.working = Event()

        def transport(packet):
            # The synthetic recipient is fixed; actual client signatures,
            # placement receipts and presence verification are unmodified.
            fields = wire._verify(self.key, b"request", packet)
            self.assertEqual((fields["workspace"], fields["reference"], fields["identity"], fields["public_key"]),
                             (self.workspace, self.reference, self.agent.identity, self.key))
            self.sent.append(fields["action"])
            if fields["action"] == "join":
                self.assertEqual((fields["invitation"], fields["data"]), (token, PROFILE))
                result = None
            else:
                self.assertEqual(fields["action"], "presence")
                self.assertEqual(set(fields["data"]), {"state", "at"})
                state = fields["data"]["state"]
                self.states.append(state)
                if state == "working":
                    self.working.set()
                result = dict(accepted=True, expires=int(time.time())+120)
            return wire._signed(self.signer, b"reply", dict(
                request=agent_store.digest(packet), id=1, state="placed", member="worker", result=result))

        transport.studio_origin = ORIGIN
        self.transport = transport
        self.assertEqual(wire.join(self.agent, token, PROFILE, transport)["state"], "placed")
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=ROUTE, private=True)
        self.agent.prefer(ROUTE)
        self.fleet = agent_cloud.Fleet(None, None)
        self.fleet.slot = lambda _: self.agent.path

    def check(self, action, expected, *, standing=False, other=False):
        if standing:
            self.agent.continuation(dict(route=ROUTE, effort="low", steps=2, budget_micros=0))
        goal = self.agent.goal("Local task", text="Current local evidence.")
        if other:
            self.agent.goal("Independent unfinished work.", text="Separate local evidence.")
        original = activity._Reporter
        reporters = []

        def report(*args, **kwargs):
            reporter = original(*args, **kwargs)
            reporters.append(reporter)
            return reporter

        def answer(*args, **kwargs):
            self.assertTrue(self.working.wait(4))
            return json.dumps(dict(action=action, text="Local decision.", next="keep")), (9, 3)

        with (patch.object(activity, "_Reporter", side_effect=report),
              patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, side_effect=answer) as model):
            result = self.fleet.tick(["worker"], decide=not standing, peers={"worker":self.transport})
            model.assert_called_once()
        self.assertTrue(reporters)
        for reporter in reporters:
            reporter.thread.join(4)
            self.assertFalse(reporter.thread.is_alive())

        # The actual work outcome, checkpoint, serial and receipt do not
        # change when classifying the worker's final reported activity.
        expected_result = "completed" if action=="answer" else "ready" if action=="pause" else "help"
        self.assertEqual(result, {"worker":expected_result})
        with Agent(self.agent.path).store() as db:
            row = db.execute("SELECT phase,state,step FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual((row["state"], row["step"]),
                             ("loop_ready" if action=="pause" else expected_result, 1))
            saved, = db.execute("SELECT value FROM checkpoints WHERE goal=? AND step=0", (goal,)).fetchone()
            self.assertEqual(json.loads(saved)["action"], action)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT state FROM agent_model_runs").fetchone()[0], "completed")
            self.assertEqual(db.execute("SELECT serial FROM arrival_link").fetchone()[0], 1)
        self.assertEqual(set(self.sent), {"join", "presence"})
        self.assertEqual(self.states[0], "working")
        self.assertEqual(self.states[-1], expected)

    def test_terminal_structured_decline_reports_idle(self):
        self.check("decline", "idle")

    def test_decline_is_not_an_unanswered_question(self):
        from tests.activity_fixture import track_activity_reporters
        goal = self.agent.goal("Choose a build method", tool="auto")
        reply = json.dumps(dict(action="decline", text="No input available.", next="keep")), (9, 3)
        reports = track_activity_reporters(self)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, return_value=reply) as model:
            self.assertEqual(self.agent.run(goal=goal, decide=True)["action"], "decline")
            self.assertEqual(self.fleet.tick(["worker"], peers={"worker": self.transport}), {"worker": "idle"})
            reports.drain()
            self.assertEqual(self.states, ["idle"])
            self.assertNotIn("question_id",next(g for g in self.agent.inspect()["goals"] if g["id"]==goal))
            with self.assertRaises(ValueError):
                self.agent.provide(goal,"Evidence without an installed matching method.",question_id=current_question(self.agent,goal))
            self.assertEqual(self.fleet.tick(["worker"], peers={"worker": self.transport}), {"worker": "idle"})
            reports.drain()
            model.assert_called_once()
        self.assertEqual(self.states, ["idle"])

    def test_terminal_standing_decline_reports_idle(self):
        self.check("decline", "idle", standing=True)

    def test_decline_cannot_hide_an_independent_unfinished_goal(self):
        self.check("decline", "waiting", standing=True, other=True)

    def test_clarification_remains_waiting(self):
        self.check("clarify", "waiting")

    def test_standing_pause_choice_remains_waiting(self):
        self.check("pause", "waiting", standing=True)

    def test_successful_answer_reports_idle(self):
        self.check("answer", "idle")


    def test_studio_help_is_not_a_local_decline(self):
        # A separate lane's help can be genuine waiting even when there is
        # no personal goal to discover in the local backlog.
        original = activity._Reporter
        reporters = []

        def report(*args, **kwargs):
            reporter = original(*args, **kwargs)
            reporters.append(reporter)
            return reporter

        with (patch.object(activity, "_Reporter", side_effect=report),
              patch.object(agent_cloud, "_studio_turn", return_value="help") as lane,
              patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model):
            self.assertEqual(self.fleet.tick(["worker"], peers={"worker":self.transport}),
                             {"worker":"help"})
            lane.assert_called_once()
            model.assert_not_called()
        self.assertTrue(reporters)
        for reporter in reporters:
            reporter.thread.join(4)
            self.assertFalse(reporter.thread.is_alive())
        self.assertEqual(self.states, ["waiting"])


    def test_decline_cannot_hide_a_separate_unconfirmed_receipt(self):
        # Isolate the scheduler's already admitted between-turn outcome;
        # a missing reply receipt is not evidence of an idle worker.
        with patch.object(agent_cloud, "_between_turns", return_value="unknown") as reconcile:
            self.check("decline", "waiting")
            reconcile.assert_called_once()


    def test_decline_with_a_confirmed_separate_receipt_reports_idle(self):
        # A confirmed between-turn delivery is terminal, like the ordinary
        # idle worker's completed receipt; it never reopens the local choice.
        with patch.object(agent_cloud, "_between_turns", return_value="accepted") as reconcile:
            self.check("decline", "idle")
            reconcile.assert_called_once()
