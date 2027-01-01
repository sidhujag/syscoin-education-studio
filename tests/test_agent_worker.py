"""One-shot personal worker using only the operator’s persistent local files."""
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

from studio import agent_cloud, agent_store, agent_worker
from studio.agent import Agent
from tests.agent_fixture import operator_directory


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "Private compile log for the release"


# Keep the production deployment, argument parser and worker. Guard only
# the network so even an attempted provider lookup fails the offline check.
_OFFLINE = """
import runpy, socket

def offline(*args, **kwargs):
    raise AssertionError("Offline only")
socket.socket.connect = socket.getaddrinfo = offline
runpy.run_module("studio.agent_worker", run_name="__main__")
"""


class _Commands(TestCase):
    def setUp(self):
        key = os.urandom(32)
        self.fleet = agent_cloud.Fleet(operator_directory(self), key)
        self.env = dict(AGENT_DATA_DIR=str(self.fleet.directory), AGENT_KEY=base64.b64encode(key).decode())

    def invoke(self, *args, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = agent_worker.main(args)
        self.assertEqual(actual, code)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(PRIVATE, out.getvalue())
        return json.loads(out.getvalue())

    def process(self, *args, code=0, env=None, offline=False):
        cwd = Path(self.enterContext(TemporaryDirectory()))
        path = os.pathsep.join([str(ROOT)] + [str(Path(p).resolve()) for p in sys.path if p])
        cmd = ["-c", _OFFLINE] if offline else ["-m", "studio.agent_worker"]
        child = subprocess.run([sys.executable, "-B", "-s", *cmd, *args], cwd=cwd,
                               env=dict(PYTHONPATH=path, **(self.env if env is None else env)), text=True,
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        self.assertEqual(child.returncode, code)
        self.assertEqual(child.stderr, "")
        self.assertNotIn(PRIVATE, child.stdout)
        self.assertFalse(list(cwd.iterdir()))
        return json.loads(child.stdout)

    def batch(self, *, offline=False):
        fleet = self.fleet
        names = ["agent-%02d" % i for i in range(42)]
        for name in names:
            person = Agent.create(fleet.slot(name), name)
            person.goal("Which check failed?", text=PRIVATE + ". Packaging failed.")
        one = Agent(fleet.slot(names[0]))
        one.goal("What passed?", text="The install passed.")
        last = Agent(fleet.slot(names[-1]))
        last.pause()
        order = [names[0], "missing", *names[1:], names[0]]
        first = self.process("--decide", *order, code=1, offline=offline)
        self.assertEqual(first, {"states": ["completed", "check slot"] + ["completed"] * 40 + ["paused"]})
        self.assertEqual([g["state"] for g in one.inspect()["goals"]], ["completed", "ready"])
        self.assertEqual(last.inspect()["goals"][0]["state"], "ready")
        last.resume()
        again = self.process(*names, offline=offline)
        self.assertEqual(again, {"states": ["completed"] + ["idle"] * 40 + ["completed"]})
        self.assertEqual(len(one.inspect()["checkpoints"]), 2)
        self.assertEqual(len(last.inspect()["checkpoints"]), 1)


class OfflineWorker(_Commands):
    def test_entrypoint_and_missing_host_from_empty_directory(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["scripts"]["studio-agent-worker"], "studio.agent_worker:main")
        for env in ({"DATABASE_URL": PRIVATE, "AGENT_KEY": self.env["AGENT_KEY"]},
                    dict(self.env, AGENT_KEY="invalid"), dict(self.env, AGENT_DATA_DIR="relative")):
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
        self.batch(offline=True)
        self.assertFalse(self.fleet.slot("missing").file.exists())

    def test_unreadable_slot_does_not_stop_a_sibling(self):
        broken = self.fleet.slot("broken").file
        broken.write_text("No SQLite here")
        person = Agent.create(self.fleet.slot("good"), "Builder")
        person.goal("Which step?", text=PRIVATE)
        outcome = self.process("broken", "typo", "good", offline=True, code=1)
        self.assertEqual(outcome, {"states": ["check slot", "check slot", "completed"]})
        self.assertFalse(self.fleet.slot("typo").file.exists())
        self.assertEqual(broken.read_text(), "No SQLite here")

    def test_missing_identity_preserves_the_slot_and_allows_siblings_to_work(self):
        slot = self.fleet.slot("middle")
        original = Agent.create(slot, "Builder")
        original.goal("Which step?", text=PRIVATE, local_only=True)
        snapshot = slot.file.read_bytes()
        with original.store(write=True) as db:
            db.execute("DELETE FROM person")
        damaged = slot.file.read_bytes()
        with self.assertRaises(agent_store.StoreError):
            Agent(slot)
        with self.assertRaises(FileExistsError):
            Agent.create(slot, "Replacement")

        names = ["first", "middle", "last"]
        for name in ("first", "last"):
            sibling = Agent.create(self.fleet.slot(name), name)
            for step in ("Build", "Package"):
                sibling.goal("What passed?", text=step + " passed.", local_only=True)
        self.assertEqual(self.fleet.tick(names, steps=1),
                         {"first": "completed", "middle": "check slot", "last": "completed"})
        self.assertEqual(self.process("--steps", "1", *names, offline=True, code=1),
                         {"states": ["completed", "check slot", "completed"]})
        self.assertEqual(slot.file.read_bytes(), damaged)

        slot.file.write_bytes(snapshot)
        self.assertEqual(Agent(slot).identity, original.identity)
        self.assertEqual(self.fleet.tick(names, steps=1),
                         {"first": "idle", "middle": "completed", "last": "idle"})
        self.assertEqual(self.process(*names, offline=True), {"states": ["idle"] * 3})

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
        fleet = self.fleet
        fleet.tick = advance
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(fleet)) as deploy:
            result = self.invoke("bad", "gone", "bad", "--steps", "16", "--decide", "good", code=1)
            deploy.assert_called_once_with()
        self.assertEqual(result, {"states": ["check slot", "check slot", "ready"]})
        self.assertEqual(calls, [([slot], dict(steps=16, decide=True)) for slot in ("bad", "gone", "good")])

    def test_defaults_and_maximum_batch(self):
        names = ["worker-%d" % i for i in range(100)]
        fleet = self.fleet
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(fleet)), \
             patch.object(fleet, "tick", side_effect=lambda slots, **kw: {slots[0]: "idle"}) as tick:
            self.assertEqual(self.invoke(*names, *names), {"states": ["idle"] * 100})
            self.assertEqual(tick.call_count, 100)
            tick.assert_called_with([names[-1]], steps=None, decide=False)

    def test_deployment_close_failure_keeps_prior_status_without_diagnostics(self):
        @contextmanager
        def fail_close():
            fleet = self.fleet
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
        helper.setUp(path=self.fleet.slot("builder"))
        helper.a.prefer(fixture.LLAMA)
        return helper, fixture

    def test_paid_decisions_do_not_offer_or_submit_a_personal_draft(self):
        from tests import provider_fixtures as http

        helper, fixture = self.builder()
        self.enterContext(patch.dict(os.environ, self.env, DECISION_MODEL="synthetic-worker-grant"))

        def turn(tools):
            helper.grant(route=fixture.OPENAI, key_env="DECISION_MODEL", payer="fixture-paid",
                         budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"], tools=tools)
            helper.a.prefer(fixture.OPENAI, effort="low")
            goal = helper.a.goal("Prepare a public release note.", text=fixture.LOG)
            helper.remote.getresponse.return_value = http.reply(http.response("The build failed."))
            self.assertEqual(self.invoke("builder", "--decide"), {"states": ["completed"]})
            self.assertGreater(helper.a.run(goal=goal)["receipt"]["estimate_micros"], 0)
            return json.loads(helper.remote.request.call_args.kwargs["body"])["tools"]

        ordinary = turn([])
        self.assertEqual(turn(["select_action"]), ordinary)
        with helper.a.store() as db:
            self.assertFalse(agent_store.has_table(db, "personal_profile"))

        # Even an authorized file feed and a ready draft are not an offer.
        from studio.agent_social import Personal
        personal = Personal(helper.a)
        personal.create_folder(operator_directory(self), "BuilderNotes", confirmed=True)
        personal.allow(["post"], personal.now()+300, confirmed=True)
        draft = personal.draft("The build failed.")
        self.assertEqual(turn(["select_action"]), ordinary)
        self.assertEqual(helper.remote.request.call_count, 3)
        self.assertEqual(personal.status(draft)["state"], "draft")
        self.assertEqual(personal.submit(draft)["state"], "accepted")

    def test_timed_out_decision_never_retries_or_blocks_a_sibling(self):
        helper, _ = self.builder()
        helper.a.goal("What failed?", text=PRIVATE)
        helper.llama.getresponse.side_effect = TimeoutError(PRIVATE)
        sibling = Agent.create(self.fleet.slot("other"), "Other")
        sibling.goal("What passed?", text=PRIVATE)
        with patch.dict(os.environ, self.env):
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
        with patch.dict(os.environ, self.env):
            self.assertEqual(self.invoke("builder", "--decide", "--steps", "2"), {"states": ["ready"]})
            self.assertEqual(helper.a.inspect()["goals"][0]["phase"], "summarize")
            self.assertEqual(self.invoke("builder"), {"states": ["completed"]})
        helper.llama.request.assert_called_once()
        self.assertEqual(helper.a.inspect()["goals"][0]["result"], "stdio")


class OperatorWorker(_Commands):
    def test_fresh_processes_share_only_the_operator_store(self):
        self.assertEqual(self.process("absent", code=1), {"states": ["check slot"]})
        self.assertFalse(self.fleet.slot("absent").file.exists())
        self.batch()
        wrong = dict(self.env, AGENT_KEY=base64.b64encode(os.urandom(32)).decode())
        self.assertEqual(self.process("agent-00", env=wrong, code=1), {"states": ["check slot"]})
        other = dict(self.env, AGENT_DATA_DIR=str(operator_directory(self)))
        self.assertEqual(self.process("agent-00", env=other, code=1), {"states": ["check slot"]})
        self.assertFalse(list(Path(other["AGENT_DATA_DIR"]).iterdir()))
        names = ["agent-%02d" % i for i in range(42)]
        expected = {self.fleet.slot(name).file for name in names}
        # Current Linux workers retain an empty actor-local advisory inode
        # for cross-process execution liveness, not a stored activity flag.
        import stat, struct
        from studio import agent_activity
        if (sys.platform == "linux" and struct.calcsize("P") == 8
                and os.uname().machine in ("x86_64", "aarch64")):
            for name in names:
                slot = self.fleet.slot(name)
                person = Agent(slot)
                marker = slot.file.with_name(slot.file.name + "." +
                    agent_store.digest([person.actor, person.identity]) + ".active")
                self.assertEqual(agent_activity.agent_key(person), marker)
                info = marker.lstat()
                self.assertTrue(stat.S_ISREG(info.st_mode))
                self.assertEqual((stat.S_IMODE(info.st_mode), info.st_uid, info.st_size),
                                 (0o600, os.geteuid(), 0))
                self.assertIs(agent_activity._ofd(marker), False)
                expected.add(marker)
        self.assertEqual(set(self.fleet.directory.iterdir()), expected)
        self.assertEqual(self.process("agent-00"), {"states": ["idle"]})
