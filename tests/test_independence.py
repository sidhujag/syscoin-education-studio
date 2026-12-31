"""Exercise both commands with real local inference and disposable Studio data."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from scripts import independence as demo
from studio import agent_inference as ai, agent_store, agent_wasm


def read(folder, name):
    return json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))


class Controls(unittest.TestCase):
    def test_disposable_workspace_is_released_after_interruption(self):
        from tests.native_pg_fixture import native_workspace
        from tests.pg_fixture import pg_pool
        from studio import org_store
        from unittest.mock import patch
        with TemporaryDirectory() as tmp, self.assertRaises(InterruptedError):
            with native_workspace("demo") as workspace:
                connected=demo._child_env(workspace)
                schema=connected["STUDIO_INDEPENDENCE_TEST_SCHEMA"]
                with patch.object(demo,"find_spec",return_value=type("Spec",(),{"origin":__file__})()), \
                     patch.object(demo.subprocess,"run",side_effect=InterruptedError()) as launch:
                    with self.assertRaises(InterruptedError):
                        demo._cold(Path(tmp),"resume")
                    self.assertEqual(launch.call_args.kwargs["env"],{})
                self.assertEqual(demo._child_env(workspace),connected)
                with org_store.database(workspace) as db:
                    self.assertTrue(db.table_exists("org_members"))
                raise InterruptedError()
        with pg_pool() as pool, pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regnamespace(%s)",(schema,)).fetchone()[0])

    def test_unsupported_input_and_an_incorrect_value_do_not_count_as_successes(self):
        rows = [{"id": str(i), "answer": {"state": "completed", "text": "wrong"},
                 "receipt": {"ok": True, "value": "expected"}} for i in range(2)]
        rows.append({"id": "2", "answer": {"state": "held"}})
        result = demo._score({"rows": rows}, {"0": "expected", "1": None, "2": "another"})
        self.assertEqual((result["exact"], result["wrong"], result["failed"]), (0, 1, 1))
        self.assertEqual(result["false_positive"], 1)
        with self.assertRaises(ValueError):
            demo._score({"rows": rows}, {"2": "another"})

    def test_unfinished_tool_attempt_cannot_score_as_delivered(self):
        rows = [dict(id="1", answer={"state": "held"}, receipt={"ok": True, "value": "correct"})]
        score = demo._score({"rows": rows}, {"1": "correct"})
        self.assertEqual((score["exact"], score["failed"]), (0, 1))

    def test_mismatched_archive_stops_before_studio_creation(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp) / "offline"
            home.mkdir()
            demo._save(home / "portable.json", dict(data={}, sha256="changed"))
            demo._save(home / "report.json", dict(sha256="changed"))
            with self.assertRaisesRegex(ValueError, "Archive changed"):
                demo.connected(tmp)
            self.assertFalse((Path(tmp) / "connected").exists())


@unittest.skipUnless(find_spec("wasmtime"), "Install the optional tools dependency.")
class Independence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="independence demo ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.first, cls.second = cls.root / "offline", cls.root / "connected"
        cls.reports = []
        for action in ("offline", "connected"):
            proc = subprocess.run([sys.executable, "-B", "-m", "scripts.independence", action, tmp.name],
                                  cwd=demo.ROOT, stdout=subprocess.PIPE, text=True, check=True, timeout=120)
            cls.reports.append(json.loads(proc.stdout))
        cls.before, cls.after = cls.reports

    def test_cold_restarts_same_identity_and_unavailable_database(self):
        self.assertEqual(self.before, read(self.first, "report"))
        self.assertEqual(self.after, read(self.second, "report"))
        self.assertEqual(self.before["identity"], self.after["identity"])
        self.assertEqual(self.after["sha256"], agent_store.digest(read(self.first, "portable")["data"]))
        processes = self.before["processes"] + self.after["processes"]
        self.assertEqual(len({r["pid"] for r in processes} - {os.getpid()}), 9)
        absent = [p["stage"] for p in processes if not p["workspace_before"] and not p["workspace_after"]]
        self.assertEqual(absent, ["begin", "calibrate", "finish", "alone", "resume"])
        self.assertEqual(self.after["workspace_backend"],"postgresql")
        self.assertFalse((self.second / "studio.db").exists())
        # The connected command's disposable test schema must be dropped,
        # even though every online child reopened the same native workspace.
        from tests.pg_fixture import pg_pool
        with pg_pool() as pool, pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regnamespace(%s)",(self.after["workspace_schema"],)).fetchone()[0])
        self.assertFalse((self.second / "parked.db").exists())

    def test_predeclared_reviews_select_provider_after_learning_and_restart(self):
        checks = {c["id"]: c for c in read(self.first, "benchmarks")}
        trials = read(self.first, "calibrate")["attempts"]
        self.assertEqual(len(trials), 6)
        for row in self.before["measurements"]:
            attempts = {t["id"]: t["receipt"] for t in trials if t["receipt"]["route"] == row["route"]}
            self.assertEqual(set(attempts), set(checks))
            self.assertEqual(row["passed"], sum(attempts[k]["text"] == c["expected"] for k, c in checks.items()))
        self.assertTrue(self.before["switched"])
        self.assertEqual(self.before["initial_route"], "local:extractive")
        self.assertFalse(self.before["diagnostic_in_first_answer"])
        self.assertEqual(self.before["chosen"], "bm25:passages")
        self.assertIn("paired checks", self.before["reason"])
        state = read(self.first, "inspection")
        self.assertFalse(state["connected"])
        records = [r for r in state["checkpoints"] if r["goal"] == self.before["task"]]
        self.assertEqual([r["phase"] for r in records], ["input", "learn", "plan", "tool", "summarize"])
        self.assertEqual(read(self.first, "finish")["answer"]["receipt"]["route"], self.before["chosen"])
        self.assertEqual(records[-3]["receipt"]["route"], self.before["initial_route"])
        self.assertIn("No current paired checks", records[-3]["receipt"]["factors"])
        self.assertEqual(records[-2]["receipt"]["tool"]["digest"], self.before["method"])
        self.assertEqual(self.before["result"]["text"], read(self.first, "work")["expected"])
        self.assertTrue(self.before["correct"])

    def test_only_selected_examples_transfer_and_recipients_test_private_methods(self):
        joined = read(self.second, "attach")
        self.assertNotEqual(joined["peer_identity"], joined["identity"])
        self.assertCountEqual(self.after["examples_from"], [demo.AUTHOR, demo.PEER])
        for folder, name, author, recipient in (
                (self.first, "local", demo.AUTHOR, joined["peer_identity"]),
                (self.second, "peer", demo.PEER, joined["identity"])):
            artifact = read(folder, name)
            manifest = artifact["manifest"]
            self.assertEqual(manifest["source"], (folder / f"{name}.wat").read_text())
            self.assertEqual(manifest["capabilities"], [])
            lesson = joined["lessons"][author]
            self.assertEqual(lesson["selection"]["kind"], "memory")
            self.assertEqual(lesson["selection"]["actor"], author)
            self.assertEqual(lesson["learned"]["author"], recipient)
            self.assertNotEqual(lesson["learned"]["digest"], artifact["digest"])
            self.assertEqual(len(lesson["checks"]), 2)
            for case in lesson["checks"]:
                self.assertNotIn(case["trial"]["input"], {r["input"] for r in manifest["tests"]})
                self.assertEqual(case["receipt"]["value"], case["trial"]["output"])
                self.assertEqual(case["receipt"]["digest"], lesson["learned"]["digest"])
        dispatch = read(self.second, "dispatch")
        self.assertEqual(dispatch["consumed"]["value"], dispatch["peer_case"]["output"])
        self.assertEqual(dispatch["consumed"]["digest"], joined["lessons"][demo.PEER]["learned"]["digest"])
        self.assertIn("no longer current", self.after["withdrawn_selection"])

    def test_blind_matched_workload_and_identical_resource_ceilings(self):
        alone, opted = [read(self.second, name) for name in ("alone", "opted")]
        cases, expected = read(self.second, "workload"), read(self.second, "answer-key")
        hashes = read(self.second, "commitment")
        self.assertEqual(hashes["workload"], agent_store.digest(cases))
        self.assertEqual(hashes["labels"], agent_store.digest(expected))
        self.assertTrue(all(set(c) == {"id", "log"} for c in cases))
        self.assertEqual(alone["allowance"], opted["allowance"])
        for single, team in zip(alone["rows"], opted["rows"], strict=True):
            if expected[single["id"]] is None:
                self.assertIsNone(single["plan"])
                self.assertIsNone(team["plan"])
            elif single["plan"] is None:
                self.assertEqual(team["source"], "peer_examples")
            else:
                self.assertEqual(single["plan"]["plan"], team["plan"]["plan"])
                self.assertEqual(single["inferences"][0]["tokens"], team["inferences"][0]["tokens"])
        for name, arm in (("alone", alone), ("opted", opted)):
            self.assertEqual(arm["workload"], hashes["workload"])
            self.assertEqual(arm["identity"], self.before["identity"])
            self.assertEqual(arm["allowance"]["limits"], agent_wasm.LIMITS)
            self.assertEqual(arm["allowance"]["capabilities"], [])
            attempts = 3 if name == "alone" else 6
            self.assertEqual(arm["usage"]["model_calls"], attempts)
            self.assertEqual(arm["usage"]["tool_runs"], attempts)
            self.assertEqual(arm["usage"]["unpriced_tools"], attempts)
            self.assertEqual(arm["usage"]["no_method"], len(cases) - attempts)
            self.assertEqual(len({r["receipt"]["usage_ref"] for r in arm["rows"] if r["receipt"]}), attempts)
            for row in arm["rows"]:
                if row["plan"] is None:
                    self.assertEqual(row["answer"]["state"], "help")
                    self.assertIsNone(row["receipt"])
                    self.assertFalse(row["inferences"])
                    continue
                self.assertEqual(row["plan"]["tool"], row["receipt"]["tool"])
                if row["answer"]["state"] == "completed":
                    self.assertEqual(row["answer"]["receipt"], dict(
                        delivery="exact", usage_ref=row["receipt"]["usage_ref"]))
                    self.assertEqual(row["answer"]["text"], row["receipt"]["value"])
            self.assertEqual(self.after["scores"][name], demo._score(arm, expected))
            self.assertEqual(self.after["scores"][name]["false_positive"], 0)
            bad, = [r for r in arm["rows"] if expected[r["id"]] is None]
            self.assertIsNone(bad["receipt"])
            self.assertIsNone(bad["source"])
            for key in ("attempts", "unknown"):
                self.assertEqual(arm["ledger_after"][key] - arm["ledger_before"][key], arm["ledger"][key])
            # A refusal spent no calls. Consume the unused test allowance,
            # then check that neither route can spend an extra call.
            with agent_store.database(self.second / f"{name}.db", detached=True) as db:
                for i in range(len(cases) - attempts):
                    extra = ai.infer(db, arm["identity"], "Repeat the check.", objective=demo.OBJECTIVE,
                                     request_id=f"unused-{i}", now=int(time.time()), allow_external=False)
                    self.assertEqual(extra["state"], "completed")
                for route in demo.agent_models.LOCAL:
                    held = ai.infer(db, arm["identity"], "One more?", objective=demo.OBJECTIVE,
                                    request_id="over-" + route, now=int(time.time()), route=route,
                                    allow_external=False)
                    self.assertEqual(held["state"], "held")
                    self.assertIn("allowance", held["reason"])
        self.assertEqual(self.after["scores"]["alone"]["exact"], 3)
        self.assertEqual(self.after["scores"]["opted"]["exact"], 6)
        self.assertEqual(self.after["scores"]["opted"]["peer_examples"], 3)
        self.assertEqual(self.after["additional_exact"], 3)

    def test_full_summary_control_counts_only_actual_calls_and_attempts(self):
        for name, completed in (("alone", 3), ("opted", 6)):
            arm = read(self.second, name)["summarized"]
            self.assertFalse(arm["exact"])
            self.assertEqual(arm["allowance"]["model_calls"], 14)
            attempts = completed  # Both declined the unsupported diagnostic before dispatch.
            self.assertEqual(arm["usage"]["model_calls"], attempts + completed)
            self.assertEqual(arm["usage"]["summary_calls"], completed)
            self.assertEqual(arm["usage"]["tool_runs"], attempts)
            self.assertEqual(arm["ledger"]["attempts"], 2 * attempts + completed)
            self.assertEqual(arm["ledger"]["unknown"], attempts)
            self.assertEqual(self.after["summarized"][name]["scores"], self.after["scores"][name])
            self.assertEqual(self.after["summarized"][name]["usage"], arm["usage"])

    def test_assignment_completes_offline_and_reconciles_once(self):
        start, resume, end = [read(self.second, name) for name in ("dispatch", "resume", "reconcile")]
        self.assertEqual(start["plan"]["next"], "tool")
        self.assertEqual(start["goal"], resume["final"]["goal"])
        self.assertEqual([r["state"] for r in resume["queued"]], ["queued", "queued"])
        self.assertEqual([r["operation"] for r in end["records"]], [resume["acceptance"], resume["reply"]])
        self.assertTrue(all(r["parent"] == start["operation"] for r in end["records"]))
        self.assertEqual(end["records"][-1]["text"], start["expected"])
        self.assertEqual(end["task"]["state"], "answered")
        self.assertEqual((end["events"], end["workspace_costs"]["attempts"], end["repeated"]), (3, 0, []))
        self.assertFalse(read(self.second, "inspection")["connected"])

    def test_previous_evidence_is_not_overwritten(self):
        for command in (demo.offline, demo.connected):
            with self.assertRaises((ValueError, FileExistsError)):
                command(self.root)
        self.assertEqual(self.before, read(self.first, "report"))
        self.assertEqual(self.after, read(self.second, "report"))
