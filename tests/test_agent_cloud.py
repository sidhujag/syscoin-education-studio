"""A personal deployment starts with a database URL and key, even on a different worker."""
import base64
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.pg_fixture import pg_pool

import psycopg

from studio.agent import Agent
from studio import agent_cloud as cloud, agent_models, source_ref

ROOT = Path(__file__).resolve().parents[1]
ROUTE = "openai:gpt-6.3-astra"
OTHER = "anthropic:claude-sonnet-5-5"
LIMITS = dict(private=True, calls=4, budget_micros=50000, input_rate=1, output_rate=4)
VALUE = "synthetic-slot-credential-one"


class Worker(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        with self.pool.connection() as pg:
            schema = pg.execute("SELECT current_schema()").fetchone()[0]
        self.key = os.urandom(32)
        self.fleet = cloud.Fleet(self.pool, self.key)
        self.env = dict(AGENT_DATABASE_URL=psycopg.conninfo.make_conninfo(
            os.environ["STUDIO_TEST_PG_URL"], options="-csearch_path=" + schema),
            AGENT_KEY=base64.b64encode(self.key).decode(),
            PYTHONPATH=os.pathsep.join([str(ROOT)] + [str(Path(p).resolve()) for p in sys.path if p]))

    def cli(self, *args, stdin="", code=0, script=None, env=None, slot="one"):
        with TemporaryDirectory() as root:
            result = subprocess.run([sys.executable, "-B", "-s"] + (
                ["-c", script] if script else ["-m", "studio.agent", "--cloud", slot, *args]),
                input=stdin, env=dict(self.env, **(env or {})), cwd=root,
                capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(VALUE, result.stdout + result.stderr)
            self.assertEqual(list(Path(root).iterdir()), [])
            return json.loads(result.stdout or result.stderr) if code in (0, 1, 2) else None

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_process_death_after_tool_creation_and_next_worker_from_empty_directory(self):
        identity = self.cli("init", "Builder")["identity"]
        self.cli("remember", "Build tests first.")
        self.cli("prefer", "bm25:passages")
        # Exit without a graceful shutdown immediately after learning a parser.
        self.cli(code=76, script="""
import os
from studio.agent import Agent
from studio.agent_cloud import deployment
from studio import source_ref
with deployment() as f:
    a = Agent(f.slot("one"))
    record = "Failed package crate[stdio]."
    goal = a.goal("Which package failed?", text=record, selection=source_ref.records(record, by_format=True), examples=[
        dict(input="a crate[zip] @1", output="zip"), dict(input="b crate[second]!2", output="second")])
    assert a.run(goal=goal)["method"]["decision"] == "author"
    os._exit(76)
""")
        result = self.cli("run", "--steps", "3")
        self.assertEqual((result["text"], result["receipt"]["route"]), ("stdio", "bm25:passages"))
        state = self.cli("inspect")
        self.assertEqual(state["person"]["identity"], identity)
        self.assertEqual(state["memories"][0]["text"], "Build tests first.")
        self.assertEqual([c["phase"] for c in state["checkpoints"]], ["input", "learn", "plan", "tool", "summarize"])
        self.assertEqual(self.cli("run")["state"], "idle")
        self.assertFalse(state["connected"])
        self.assertIn("verified", self.cli("inspect", env={"AGENT_KEY": base64.b64encode(os.urandom(32)).decode()},
                                             code=2)["reason"])

    def test_per_agent_connections_and_per_provider_binding(self):
        a = Agent.create(self.fleet.slot("one"), "One")
        b = Agent.create(self.fleet.slot("two"), "Two")
        self.cli("grant-model", ROUTE, "--label", "paid", "--private", "--stdin", "--calls", "4",
                 "--budget-micros", "50000", "--input-rate", "1", "--output-rate", "4", stdin=VALUE + "\n")
        with self.assertRaises(ValueError):
            cloud.grant_model(b, "paid", ROUTE, **LIMITS)
        with self.assertRaises(ValueError):
            cloud.grant_model(a, "paid", OTHER, **LIMITS)
        cloud.grant_model(b, "paid", ROUTE, value=VALUE + "-second", **LIMITS)
        cloud.grant_model(a, "personal", OTHER, value=VALUE + "-alternate", **LIMITS)
        def check(route, prompt, **options):
            self.assertNotIn(VALUE, prompt + options["instructions"])
            self.assertEqual(options["key"], expected)
            return "Use the second build.", (3, 4)
        with patch.object(agent_models, "complete", side_effect=check) as sent:
            for agent, route, expected in ((a, ROUTE, VALUE), (a, OTHER, VALUE + "-alternate"),
                                           (b, ROUTE, VALUE + "-second")):
                goal = agent.goal("Which build?")
                result = Agent(agent.path).run(goal=goal, route=route)
                self.assertEqual(result.get("text"), "Use the second build.", result)
            self.assertEqual(sent.call_count, 3)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "copy"
            a.export(path)
            self.assertNotIn(VALUE.encode(), path.read_bytes())
            self.assertNotIn(b"@paid", path.read_bytes())
            c = Agent.restore(self.fleet.slot("new"), path)
            self.assertEqual(len(c.inspect()["models"]), 2)
            with self.assertRaises(ValueError):
                cloud.use_secret(c, "paid", "openai", lambda _: True)
            with self.assertRaises(ValueError):
                cloud.put_secret(Agent.create(path.with_name("offline"), "Local"), "paid", "openai", VALUE)
        self.assertNotIn(VALUE, json.dumps(a.inspect()))
        self.assertTrue(self.cli("forget-connection", "openai", "paid")["removed"])
        self.assertEqual(len(a.inspect()["models"]), 3)
        self.assertFalse(cloud.forget_secret(a, "paid", "openai"))

    def test_one_deployment_forty_two_agents_recreated_without_worker_state(self):
        names = ["member-%02d" % i for i in range(42)]
        for n, name in enumerate(names):
            a = Agent.create(self.fleet.slot(name), name, actor=name)
            a.prefer(agent_models.LOCAL[n%2])
            cloud.put_secret(a, "personal", "mail", VALUE + name)
            a.goal("What is my name?", text=f"My name is {name}.")
        a.pause()
        result = self.cli(script="""
import json
from studio.agent_cloud import deployment
with deployment() as fleet:
    print(json.dumps(fleet.tick(["absent"] + ["member-%02d" % i for i in range(42)])))
""")
        self.assertEqual(result.pop("absent"), "check slot")
        self.assertEqual(result.pop(names[-1]), "paused")
        self.assertEqual(list(result.values()), ["completed"] * 41)
        for n, name in enumerate(names):
            a = Agent(self.fleet.slot(name))
            self.assertTrue(cloud.use_secret(a, "personal", "mail", lambda v: v == VALUE + name))
            if n == 41:
                self.assertTrue(a.inspect()["person"]["paused"])
                a.resume()
                self.assertEqual(self.fleet.tick([name]), {name: "completed"})
            state = a.inspect()
            self.assertEqual(state["goals"][0]["result"], f"My name is {name}.")
            self.assertEqual(state["checkpoints"][0]["receipt"]["route"], agent_models.LOCAL[n%2])
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0], 42)
            self.assertFalse(any(VALUE.encode() in row[0] for row in pg.execute(
                "SELECT payload FROM agent_snapshot_blocks")))

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    @patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo")
    def test_cooperation_reopens_encrypted_slots_with_a_separate_studio(self):
        from studio.pg_workspace import Workspace
        from tests.test_agent_cooperation import charter, advance

        with pg_pool() as team:
            app = Workspace(team, ROOT / "sources")
            charter(None, workspace=app, slots=self.fleet, create=True)
            def reopen():
                return charter(None, workspace=app, slots=cloud.Fleet(self.pool, self.key))
            result = advance(reopen)
            self.assertEqual(len([j for j in result["jobs"] if j["state"] == "verified"]), 4)
            self.assertEqual([r["trace"]["review"]["passed"] for r in result["jobs"]
                              if "review" in r["trace"]], [True, False])
            self.assertEqual(reopen().tick()["state"], "completed")

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    @patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo")
    def test_slot_adapter_discovers_shared_tools_without_draining_the_outbox(self):
        from studio.agent_connector import Studio
        from studio.pg_workspace import Workspace
        from tests.test_agent_cooperation import charter, advance, OBJECTIVE, example

        with pg_pool() as team:
            app = Workspace(team, ROOT / "sources")
            terms = dict(workspace=app, slots=self.fleet, include_update=False)
            charter(None, create=True, **terms)
            advance(lambda: charter(None, **terms))
            person = Agent(self.fleet.slot("protocol"))
            adapter = Studio(app, "protocol")
            person.connect(adapter, reconcile=False)
            op = person.message("auxpow", "Independent pending question.")
            record = example("proof", "z")["input"]
            task = person.goal(OBJECTIVE, text=record, selection=source_ref.records(record, by_format=True),
                               tool="auto", shared=True, exact=True)
            def wake():
                return cloud.Fleet(self.pool, self.key).tick(
                    ["protocol"], studios={"protocol": adapter}, steps=3)
            self.assertEqual(wake(), {"protocol": "completed"})
            with person.store() as db:
                self.assertEqual(db.execute("SELECT result FROM goals WHERE id=?", (task,)).fetchone()[0], "proof")
            self.assertEqual(next(r["state"] for r in person.outbox() if r["operation"] == op), "queued")
            team.close()
            task = person.goal("What succeeded?", text="The local build succeeded.")
            self.assertEqual(wake(), {"protocol": "completed"})
            with person.store() as db:
                self.assertEqual(db.execute("SELECT result FROM goals WHERE id=?", (task,)).fetchone()[0],
                                 "The local build succeeded.")

    @patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo")
    def test_personal_agent_runs_while_studio_pool_is_closed_then_delivers_once(self):
        from studio.agent_connector import Studio, WorkspaceOffline
        from studio.pg_store import Pool
        from studio.pg_workspace import Workspace

        with pg_pool() as team:
            with team.connection() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
            app = Workspace(team, ROOT / "sources")
            a = Agent.migrate(self.fleet.slot("one"), app, "engineering")
            b = Agent.migrate(self.fleet.slot("two"), app, "auxpow")
            clock = lambda: 1_800_000_000
            for person, peer in ((a, b), (b, a)):
                link = Studio(app, person.actor, clock=clock)
                link.authorize(person, kinds=["relay"], peers=[peer.actor], expires=clock() + 900)
            for person in (a, b):
                person.connect(Studio(app, person.actor, clock=clock))
            key = a.message(b.actor, "Which module failed?", kind="task", operation="request-24")
            a.sync()
            b.sync()
            self.assertEqual(b.inbox()[0]["operation"], key)
            team.close()
            # A polling worker may notice the outage at sync or at startup.
            self.assertFalse(b.sync())
            b = Agent(self.fleet.slot("two"))
            with self.assertRaises(WorkspaceOffline):
                b.connect(Studio(app, b.actor, clock=clock))
            b.accept(key)
            secret = b.remember("Personal notebook. Do not publish this.")
            goal = b.goal(b.inbox()[0]["text"], text="The log module passed. The codec module failed.")
            result = self.cli("run", "--goal", goal, slot="two")
            self.assertEqual(result["text"], "The codec module failed.")
            b.reply(key, goal=goal)
            self.assertEqual([r["state"] for r in b.sync()], ["queued", "queued"])
            fresh = Pool(os.environ["STUDIO_TEST_PG_URL"], schema=schema)
            self.addCleanup(fresh.close)
            current = Workspace(fresh, ROOT / "sources")
            for person in (b, a):
                person.connect(Studio(current, person.actor, clock=clock))
                self.assertFalse(person.sync())
            self.assertEqual(a.outbox()[0]["state"], "answered")
            self.assertEqual(a.inbox()[-1]["text"], result["text"])
            with current.org_database() as db:
                events = list(db.execute("SELECT body FROM org_events"))
                self.assertEqual(sum(row[0] == result["text"] for row in events), 1)
                self.assertNotIn(secret.encode(), db.serialize())
                self.assertNotIn(b"Personal notebook", db.serialize())
            self.assertFalse(a.recall("notebook"))

    @patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo")
    def test_owner_aster_personal_worker_aster_owner(self):
        from studio.agent_connector import Studio
        from studio.pg_workspace import Workspace
        from tests import test_org_runtime as hosted
        from tests.hosted_fixture import authorize, hosted as runtime

        pool = self.enterContext(pg_pool())
        state = Workspace(pool, ROOT / "sources")
        team = hosted.OrganizationRuntime()
        team.path, team.now, team.sent = state, hosted.NOW, []
        team.swarm = runtime(state, ROOT / "sources")
        team.update("UPDATE org_control SET enabled=1, budget=96")
        team.update("UPDATE org_minds SET next_at=?,review_at=0", team.now + 600)
        authorize(team.swarm, team.now, team.provider)
        mika = Agent.migrate(self.fleet.slot("one"), state, "engineering")
        link = Studio(state, "engineering", clock=lambda: team.now)
        link.authorize(mika, kinds=["relay"], hosted_peers=["coordinator"], expires=team.now + 900)
        mika.connect(link)
        owner = team.ask("coordinator", "Ask Mika which test failed. Private note for Aster.")
        self.assertTrue(team.tick(messages=[hosted.mail("engineering", "Which test failed?")]))
        mika.sync()
        task, = mika.inbox()
        self.assertNotIn("Private note", str(task))
        mika.disconnect()
        mika.remember("Personal private build diary")
        mika.accept(task["operation"])
        goal = mika.goal(task["text"], text="UI passed. The parser test failed.")
        with patch.object(state, "org_database", side_effect=AssertionError("offline")):
            self.assertEqual(self.cli("run", "--goal", goal)["text"], "The parser test failed.")
            mika = Agent(mika.path)
            mika.reply(task["operation"], goal=goal)
        mika.connect(link)
        self.assertTrue(team.tick(after=10, report="The parser test failed."))
        self.assertEqual(team.sent[-1]["owner_followups"][0]["result"], "The parser test failed.")
        self.assertEqual([c["you"]["id"] for c in team.sent], ["coordinator", "coordinator"])
        self.assertFalse(team.tick(after=10))
        with state.org_database() as db:
            self.assertNotIn(b"Personal private build diary", db.serialize())
        self.assertEqual(team.one("SELECT count(report) FROM org_chat_routes WHERE question=?", owner)[0], 1)
