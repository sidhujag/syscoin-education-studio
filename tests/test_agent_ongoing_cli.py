"""Opt in to ongoing work via real commands, encrypted test slots and signed offline Studio."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cli, agent_cloud, agent_inference as ai
from studio import agent_initiative, agent_models, agent_online, agent_worker
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_hiring as host, test_agent_model_pool as pool
from tests.test_agent_initiative_revisit import choice


MANAGED = dict(route=pool.MODEL, pool=pool.LABEL, input_rate=2, output_rate=4, provider_managed=True)
GOAL = "Verify the build"


class Ongoing(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,host.Hiring())
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(f.fleet)))
        self.enterContext(patch.object(wire, "https", return_value=f.send))
        self.model = self.enterContext(patch.object(agent_models, "complete",
                                                    return_value=(json.dumps(choice()), pool.USAGE)))

    def run_cli(self, command, *args, code=0):
        log = StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            status = command(list(args))
        self.assertEqual(status, code, log.getvalue())
        for value in pool.VALUES:
            self.assertNotIn(value, log.getvalue())
        return json.loads(log.getvalue())

    def grant(self, *terms, route=pool.MODEL, code=0):
        return self.run_cli(lambda argv: agent_cli.main(Agent, argv), "--cloud", host.PARENT,
                            "grant-model", route, "--private", "--input-rate", "2",
                            "--output-rate", "4", *terms, code=code)

    def approve(self, *args):
        return self.run_cli(wire.main, "--cloud", host.PARENT, "--studio", host.ORIGIN, *args)

    def limits(self, agent):
        with agent.store() as db:
            return {r["route"]: (r["calls"], r["budget_micros"]) for r in ai.discover(db, agent.actor)}

    def test_grant_cli_pool_and_single_account_keep_explicit_caps(self):
        pooled = ("--pool", pool.LABEL)
        self.assertTrue(self.grant(*pooled, "--provider-managed")["pooled"])
        self.assertEqual(self.limits(self.f.agent)[pool.MODEL], (None, None))
        with patch("sys.stdin", StringIO(pool.VALUES[1])):
            self.grant("--label", "mine", "--stdin", "--provider-managed", "--calls", "7", route=pool.OTHER)
        self.assertEqual(self.limits(self.f.agent)[pool.OTHER], (7, None))
        self.grant(*pooled, "--provider-managed", "--calls", "0", code=2)
        with self.assertRaises(SystemExit) as error:
            self.grant(*pooled, "--budget-micros", "303")
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.limits(self.f.agent)[pool.MODEL], (None, None))
        self.grant(*pooled, "--budget-micros", "303", "--calls", "4")
        self.assertEqual(self.limits(self.f.agent)[pool.MODEL], (4, 303))
        self.model.assert_not_called()

    def test_volunteer_and_review_require_explicit_duration_and_approval(self):
        focus = self.f.root / "focus"
        focus.write_text("Ask how to help with the build.")
        for command, flags, stop in (("volunteer", ["--focus", str(focus)], "stand-down"),
                                     ("organize", ["--review"], "stop-placement")):
            args = [command, "build", "--objective", GOAL, *flags]
            for invalid in (["--approve"], ["--approve", "--calls", "3", "--ongoing"], ["--ongoing"]):
                with self.subTest(command=command, invalid=invalid), self.assertRaises(SystemExit) as error:
                    self.approve(*args, *invalid)
                self.assertEqual(error.exception.code, 2)
            self.assertEqual(self.approve(*args, "--approve", "--calls", "3")["limit"], 3)
            report = self.approve(*args, "--approve", "--ongoing")
            self.assertEqual((report["limit"], report["calls"], report["state"]), (None, 0, "active"))
            if command == "organize":
                self.assertTrue(report["standing"])
            self.assertEqual(self.approve(stop, "build")["state"], "stopped")
        self.model.assert_not_called()

    def test_worker_and_push_need_paid_permission_and_respect_pause_and_stop(self):
        self.grant("--pool", pool.LABEL, "--provider-managed")
        args = [host.PARENT, "--participate", "ongoing"]
        push = agent_online.Inbox()
        event = {host.PARENT: "work"}
        self.assertEqual(push.respond([host.PARENT], event), [])
        self.assertEqual(self.run_cli(agent_worker.main, *args, code=1)["states"], ["held"])
        self.model.assert_not_called()
        args.append("--allow-paid-participation")
        self.f.agent.pause()
        self.assertEqual(push.respond(args, event), ["idle"])
        self.model.assert_not_called()
        self.f.agent.resume()
        self.assertEqual(push.respond(args, event), ["ready"])
        self.assertEqual(self.run_cli(agent_worker.main, *args)["states"], ["waiting"])
        status = self.approve("stand-down", "participate")
        self.assertEqual((status["state"], status["limit"], status["calls"]), ("stopped", None, 1))
        self.assertEqual(push.respond(args, event), ["idle"])
        self.model.assert_called_once()

    def test_worker_restart_with_new_flags_cannot_lift_previous_terms(self):
        self.grant("--pool", pool.LABEL, "--provider-managed")
        args = [host.PARENT, "--allow-paid-participation", "--participate"]
        self.assertEqual(self.run_cli(agent_worker.main, *args, "2")["states"], ["ready"])
        self.assertEqual(self.run_cli(agent_worker.main, *args, "ongoing", code=1)["states"], ["held"])
        report = self.approve("initiative", "participate")
        self.assertEqual((report["limit"], report["calls"]), (2, 1))
        self.model.assert_called_once()

    def test_host_explicit_ongoing_works_after_restart_and_config_edits_hold(self):
        terms = dict(grants=[MANAGED], participate="ongoing", allow_paid_participation=True)
        cfg = self.f.load(**terms)
        child = self.f.invite(cfg)
        self.f.place()
        self.assertEqual(self.f.sweep(cfg), ["ready"])
        self.assertEqual(self.f.sweep(self.f.load(**terms)), ["waiting"])
        self.assertEqual(self.limits(child)[pool.MODEL], (None, None))
        status = agent_initiative.status(child, "participate")
        self.assertEqual((status["limit"], status["calls"]), (None, 1))
        self.model.assert_called_once()

    def test_reloading_host_never_expands_previous_approval(self):
        finite = self.f.load(grants=[dict(MANAGED, calls=4)], participate=2, allow_paid_participation=True)
        child = self.f.invite(finite)
        self.f.place()
        self.assertEqual(self.f.sweep(finite), ["ready"])
        for limit, grant in (("ongoing", dict(MANAGED, calls=4)), (2, MANAGED)):
            changed = self.f.load(grants=[grant], participate=limit, allow_paid_participation=True)
            self.assertEqual(self.f.sweep(changed), ["check slot"])
        self.assertEqual(self.f.sweep(finite), ["waiting"])
        self.assertEqual(self.limits(child)[pool.MODEL], (4, None))
        self.assertEqual(agent_initiative.status(child, "participate")["limit"], 2)
        self.model.assert_called_once()

    def test_malformed_or_implicit_permissions_stay_disabled(self):
        self.assertEqual(self.f.load(grants=[MANAGED]).participate, 0)
        for grant in (dict(MANAGED, calls=None), dict(MANAGED, calls="ongoing"), dict(MANAGED, calls=False),
                      dict(MANAGED, provider_managed=1), dict(MANAGED, budget_micros=100),
                      {k:v for k,v in host.PAID.items() if k != "calls"}, dict(route="llama:local")):
            with self.subTest(grant=grant), self.assertRaises(ValueError):
                self.f.load(grants=[grant])
        for value in (True, None, -1, 5001, "0", "unlimited"):
            with self.subTest(participate=value), self.assertRaises(ValueError):
                self.f.load(grants=[MANAGED], participate=value)
        with self.assertRaises(ValueError):
            self.f.load(participate="ongoing")
        for invalid in ("0", "-1", "5001", "none"):
            self.assertEqual(self.run_cli(agent_worker.main, "--participate", invalid, host.PARENT, code=2),
                             {"error":"invalid arguments"})
        self.model.assert_not_called()
