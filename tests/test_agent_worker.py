"""One-shot personal worker. Offline by default, disposable PostgreSQL by explicit opt-in."""
import base64
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_worker
from studio.agent import Agent


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "Private compile log for the release"


# Substitute the slot location only. Exercise the real module, argument parser,
# Fleet, Agent, checkpoint driver and persisted SQLite stores in a clean process.
_OFFLINE = """
from contextlib import nullcontext
from pathlib import Path
import runpy, socket, sys
from studio import agent_cloud

def offline(*args, **kwargs):
    raise AssertionError("Offline only")
socket.socket.connect = socket.getaddrinfo = offline
root = Path(sys.argv.pop(1))
fleet = agent_cloud.Fleet(None, None)
fleet.slot = lambda name: root / name
agent_cloud.deployment = lambda: nullcontext(fleet)
runpy.run_module("studio.agent_worker", run_name="__main__")
"""


class _Commands(TestCase):
    def invoke(self, *args, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = agent_worker.main(args)
        self.assertEqual(actual, code)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(PRIVATE, out.getvalue())
        return json.loads(out.getvalue())

    def process(self, *args, code=0, env=None, stores=None):
        cwd = Path(self.enterContext(TemporaryDirectory()))
        path = os.pathsep.join([str(ROOT)] + [str(Path(p).resolve()) for p in sys.path if p])
        cmd = ["-c", _OFFLINE, str(stores)] if stores else ["-m", "studio.agent_worker"]
        child = subprocess.run([sys.executable, "-B", "-s", *cmd, *args], cwd=cwd,
                               env=dict(PYTHONPATH=path, **(env or {})), text=True,
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        self.assertEqual(child.returncode, code)
        self.assertEqual(child.stderr, "")
        self.assertNotIn(PRIVATE, child.stdout)
        self.assertFalse(list(cwd.iterdir()))
        return json.loads(child.stdout)

    def batch(self, fleet, **host):
        names = ["agent-%02d" % i for i in range(42)]
        for name in names:
            person = Agent.create(fleet.slot(name), name)
            person.goal("Which check failed?", text=PRIVATE + ". Packaging failed.")
        one = Agent(fleet.slot(names[0]))
        one.goal("What passed?", text="The install passed.")
        last = Agent(fleet.slot(names[-1]))
        last.pause()
        order = [names[0], "missing", *names[1:], names[0]]
        first = self.process("--decide", *order, code=1, **host)
        self.assertEqual(first, {"states": ["completed", "check slot"] + ["completed"] * 40 + ["paused"]})
        self.assertEqual([g["state"] for g in one.inspect()["goals"]], ["completed", "ready"])
        self.assertEqual(last.inspect()["goals"][0]["state"], "ready")
        last.resume()
        again = self.process(*names, **host)
        self.assertEqual(again, {"states": ["completed"] + ["idle"] * 40 + ["completed"]})
        self.assertEqual(len(one.inspect()["checkpoints"]), 2)
        self.assertEqual(len(last.inspect()["checkpoints"]), 1)


class OfflineWorker(_Commands):
    def test_entrypoint_and_missing_host_from_empty_directory(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["scripts"]["studio-agent-worker"], "studio.agent_worker:main")
        for env in ({"DATABASE_URL": PRIVATE}, {"AGENT_DATABASE_URL": PRIVATE, "AGENT_KEY": "invalid"}):
            self.assertEqual(self.process("builder", env=env, code=2),
                             {"error": "deployment unavailable", "states": []})

    def test_invalid_batch_never_opens_a_deployment_or_echoes_input(self):
        with patch.object(agent_cloud, "deployment") as deploy:
            for args in ((), ("--steps", "0", "a"), ("a", "--steps", "17"),
                         ("a", "--steps", PRIVATE), ("a", "--decid"), ("a", "--decide-now"),
                         ("a", "invalid/path"), ("a", PRIVATE), ("x" * 101,),
                         tuple("slot-%d" % i for i in range(101))):
                with self.subTest(args=args):
                    self.assertEqual(self.invoke(*args, code=2), {"error": "invalid arguments"})
            deploy.assert_not_called()

    def test_forty_two_existing_agents_restart_and_duplicate(self):
        with TemporaryDirectory() as root:
            fleet = agent_cloud.Fleet(None, None)
            fleet.slot = lambda name: Path(root) / name
            self.batch(fleet, stores=root)
            self.assertFalse(fleet.slot("missing").exists())

    def test_unreadable_slot_does_not_stop_a_sibling(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            (path / "broken").write_text("No SQLite here")
            person = Agent.create(path / "good", "Builder")
            person.goal("Which step?", text=PRIVATE)
            outcome = self.process("broken", "typo", "good", stores=root, code=1)
            self.assertEqual(outcome, {"states": ["check slot", "check slot", "completed"]})
            self.assertFalse((path / "typo").exists())

    def test_only_bounded_status_values_reach_output(self):
        calls = []
        def advance(slots, **options):
            calls.append((slots, options))
            print(PRIVATE)
            print(PRIVATE, file=sys.stderr)
            name, = slots
            if name == "gone":
                raise RuntimeError(PRIVATE)
            return {name: PRIVATE if name == "bad" else "ready"}
        fleet = agent_cloud.Fleet(None, None)
        fleet.tick = advance
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(fleet)) as deploy:
            result = self.invoke("bad", "gone", "bad", "--steps", "16", "--decide", "good", code=1)
            deploy.assert_called_once_with()
        self.assertEqual(result, {"states": ["check slot", "check slot", "ready"]})
        self.assertEqual(calls, [([slot], dict(steps=16, decide=True)) for slot in ("bad", "gone", "good")])

    def test_defaults_and_maximum_batch(self):
        names = ["worker-%d" % i for i in range(100)]
        fleet = agent_cloud.Fleet(None, None)
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(fleet)), \
             patch.object(fleet, "tick", side_effect=lambda slots, **kw: {slots[0]: "idle"}) as tick:
            self.assertEqual(self.invoke(*names, *names), {"states": ["idle"] * 100})
            self.assertEqual(tick.call_count, 100)
            tick.assert_called_with([names[-1]], steps=None, decide=False)

    def test_deployment_close_failure_keeps_prior_status_without_diagnostics(self):
        @contextmanager
        def fail_close():
            fleet = agent_cloud.Fleet(None, None)
            fleet.tick = lambda slots, **kwargs: {slots[0]: "completed"}
            yield fleet
            raise RuntimeError(PRIVATE)

        with patch.object(agent_cloud, "deployment", fail_close):
            self.assertEqual(self.invoke("member", code=2),
                             {"error": "deployment unavailable", "states": ["completed"]})

    def builder(self):
        from tests import test_agent_decisions as fixture
        helper = fixture.Decisions()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        helper.a.prefer(fixture.LLAMA)
        return helper, fixture

    def test_timed_out_decision_never_retries_or_blocks_a_sibling(self):
        helper, _ = self.builder()
        helper.a.goal("What failed?", text=PRIVATE)
        helper.llama.getresponse.side_effect = TimeoutError(PRIVATE)
        sibling = Agent.create(helper.root / "other", "Other")
        sibling.goal("What passed?", text=PRIVATE)
        fleet = agent_cloud.Fleet(None, None)
        fleet.slot = lambda name: helper.root / name
        with patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(fleet)):
            first = self.invoke("builder", "other", "builder", "--decide", code=1)
            self.assertEqual(first, {"states": ["unknown", "completed"]})
            self.assertEqual(self.invoke("--decide", "builder", "other"), {"states": ["idle", "idle"]})
        self.assertEqual(helper.a.inspect()["goals"][0]["state"], "unknown")
        helper.llama.request.assert_called_once()

    @skipUnless(find_spec("wasmtime"), "Install the optional local tools engine")
    def test_decide_respects_model_preference_and_step_budget(self):
        helper, fixture = self.builder()
        helper.a.goal(fixture.OBJECTIVE, text=fixture.LOG, examples=fixture.CASES)
        helper.reply("practice", line=2, next="bm25:passages/low")
        fleet = agent_cloud.Fleet(None, None)
        fleet.slot = lambda name: helper.a.path
        with patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(fleet)):
            self.assertEqual(self.invoke("one", "--decide", "--steps", "2"), {"states": ["ready"]})
            self.assertEqual(helper.a.inspect()["goals"][0]["phase"], "summarize")
            self.assertEqual(self.invoke("one"), {"states": ["completed"]})
        helper.llama.request.assert_called_once()
        self.assertEqual(helper.a.inspect()["goals"][0]["result"], "stdio")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use a disposable loopback PostgreSQL schema")
class EncryptedWorker(_Commands):
    def test_fresh_processes_share_only_the_operator_store(self):
        from tests.pg_fixture import pg_pool
        import psycopg
        pool = self.enterContext(pg_pool())
        with pool.connection() as db:
            schema = db.execute("SELECT current_schema()").fetchone()[0]
        root = os.urandom(32)
        env = dict(AGENT_DATABASE_URL=psycopg.conninfo.make_conninfo(
            os.environ["STUDIO_TEST_PG_URL"], options="-csearch_path=" + schema),
            AGENT_KEY=base64.b64encode(root).decode())
        fleet = agent_cloud.Fleet(pool, root)
        self.assertEqual(self.process("absent", env=env, code=1), {"states": ["check slot"]})
        self.batch(fleet, env=env)
        wrong = dict(env, AGENT_KEY=base64.b64encode(os.urandom(32)).decode())
        self.assertEqual(self.process("agent-00", env=wrong, code=1), {"states": ["check slot"]})
        with pool.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0], 42)
        self.assertEqual(self.process("agent-00", env=env), {"states": ["idle"]})
