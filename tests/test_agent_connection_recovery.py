"""Personal model transport recovery uses the connection/write boundary, not a guessed bill."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference as ai, agent_models, client_provider
from studio.agent import Agent
from tests import provider_fixtures as http


SECRET = "synthetic-connected-provider-key"
BODY = "Compile passed. Linking failed."
QUESTION = "Which step failed?"
ROUTES = ("openai:test-chat", "anthropic:claude-sonnet-5-5", "llama:cpu")


class Wire:
    """Model http.client's implicit connect, with independent connection and POST evidence."""
    def __init__(self, route):
        self.route = route
        self.connected = False
        self.connection_error = ConnectionRefusedError("Unavailable fixture.")
        self.post_error = self.reply_error = None
        self.connections = 0
        self.requests = self.posts = 0
        self.answer = "Linking failed."

    def __call__(self, host, *args, **options):
        return self

    def set_debuglevel(self, value):
        assert value == 0

    def connect(self):
        self.connections += 1
        if self.connection_error:
            raise self.connection_error
        self.connected = True

    def request(self, method, path, *, body, headers):
        self.requests += 1
        if not self.connected:
            self.connect()
        assert method == "POST"
        self.posts += 1
        if self.post_error:
            raise self.post_error

    def getresponse(self):
        if self.reply_error:
            raise self.reply_error
        if self.route.startswith("openai:"):
            raw = http.response()
            raw["output"][-1]["content"][0]["text"] = self.answer
        elif self.route.startswith("anthropic:"):
            raw = dict(type="message", role="assistant", model=self.route.partition(":")[2],
                       stop_reason="end_turn", content=[dict(type="text",text=self.answer)],
                       usage=dict(input_tokens=12, output_tokens=4))
        else:
            raw = dict(model="cpu", choices=[dict(finish_reason="stop",
                message=dict(role="assistant", content=self.answer))],
                usage=dict(prompt_tokens=12,completion_tokens=4))
        return http.reply(raw)

    def close(self):
        self.connected = False


class RecoveryChecks:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, PERSONAL_TEST_KEY=SECRET))
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("No network.")))

    def location(self, slot):
        return self.root / slot

    def worker(self, route):
        worker = Agent.create(self.location(route.partition(":")[0]), "Builder")
        options = (dict(key_env="PERSONAL_TEST_KEY", input_rate=1, output_rate=1,
                        budget_micros=100000) if not route.startswith("llama:") else {})
        with worker.store(write=True) as db:
            ai.grant(db, worker.actor, route=route, payer="private-build", calls=8, private=True, **options)
        worker.prefer(route)
        factory, attr = ((client_provider,"HTTPSConnection") if route.startswith("openai:") else
                         (agent_models,"HTTPSConnection" if route.startswith("anthropic:") else "HTTPConnection"))
        wire = Wire(route)
        self.enterContext(patch.object(factory,attr,wire))
        return worker, wire

    def test_refused_connect_is_unspent_and_cold_worker_can_retry(self):
        for route in ROUTES:
            with self.subTest(route=route):
                worker, wire = self.worker(route)
                goal = worker.goal(QUESTION, text=BODY)
                failed = worker.run(goal=goal)
                self.assertEqual(failed["state"],"failed",failed)
                self.assertEqual((wire.connections,wire.requests,wire.posts),(1,0,0))
                cold = Agent(worker.path)
                with cold.store() as db:
                    receipt=ai.receipt(db,cold.actor,failed["request_id"])
                    self.assertEqual((receipt["state"],receipt["cost_micros"],receipt["dispatches"]),
                                     ("failed",0,1))
                    self.assertEqual(tuple(ai._window(db,"private-build",receipt_start(db,cold,failed))), (1,0,0))
                # A named retry is a new attempt, never implicit transport replay.
                wire.connection_error=None
                self.assertEqual(cold.run(goal=goal)["state"],"failed")
                self.assertEqual(wire.connections,1)
                cold.retry(goal)
                result=cold.run(goal=goal)
                self.assertEqual((result["state"],result["text"],result["receipt"]["route"]),
                                 ("completed","Linking failed.",route))
                self.assertEqual(cold.run(goal=goal),result)
                self.assertEqual((wire.connections,wire.requests,wire.posts),(2,1,1))

    def test_refused_decision_keeps_its_chosen_route_and_receipt(self):
        worker, wire = self.worker("llama:cpu")
        goal = worker.goal(QUESTION, text=BODY)
        failed = worker.run(goal=goal, decide=True)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual((wire.connections, wire.posts), (1, 0))
        cold = Agent(worker.path)
        cold.retry(goal)
        wire.connection_error = None
        wire.answer = json.dumps(dict(action="answer", text="Linking failed.", next="keep"))
        result = cold.run(goal=goal, decide=True)
        self.assertEqual((result["state"], result["text"], result["receipt"]["route"]),
                         ("completed", "Linking failed.", "llama:cpu"))
        self.assertEqual(cold.run(goal=goal, decide=True), result)
        self.assertEqual((wire.connections, wire.posts), (2, 1))

    def test_connection_succeeded_but_request_or_reply_failure_stays_unknown(self):
        for route in ROUTES:
            with self.subTest(route=route):
                worker, wire = self.worker(route)
                wire.connection_error=None
                for failure in ("post_error","reply_error"):
                    with self.subTest(failure=failure):
                        setattr(wire,failure,TimeoutError("Receipt unavailable."))
                        goal=worker.goal(QUESTION+" "+failure,text=BODY)
                        previous=wire.posts
                        result=worker.run(goal=goal)
                        self.assertEqual(result["state"],"unknown")
                        self.assertEqual(wire.posts,previous+1)
                        cold=Agent(worker.path)
                        self.assertEqual(cold.run(goal=goal)["state"],"unknown")
                        self.assertEqual(wire.posts,previous+1)
                        with self.assertRaises(ValueError):
                            cold.retry(goal)
                        with cold.store(write=True) as db:
                            receipt=ai.receipt(db,cold.actor,result["request_id"])
                            self.assertEqual(receipt["state"],"unknown")
                            if not route.startswith("llama:"):
                                self.assertIsNone(receipt["cost_micros"])
                            # Only the trusted importer can clear a possibly spent request.
                            ai.reconcile(db,cold.actor,result["request_id"],now=receipt_start(db,cold,result)+1,
                                         evidence="fixture-"+failure,spent_micros=0)
                        setattr(wire,failure,None)


class SQLiteRecovery(RecoveryChecks, TestCase):
    pass


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Use an isolated loopback PostgreSQL server")
class PostgresRecovery(RecoveryChecks, TestCase):
    def setUp(self):
        super().setUp()
        from tests.pg_fixture import pg_pool
        from studio.agent_cloud import Fleet
        self.fleet = Fleet(self.enterContext(pg_pool()), os.urandom(32))

    def location(self, slot):
        return self.fleet.slot(slot)


def receipt_start(db, agent, outcome):
    return db.execute("SELECT started FROM agent_model_runs WHERE actor=? AND request_id=?",
                      (agent.actor,outcome["request_id"])).fetchone()[0]
