"""Offline peer-method boundaries, using independent personal stores."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import (agent_peer_tools as peers, agent_store as store, agent_tools as tools,
                    agent_wasm as wasm, org_expenses)
from studio.agent import Agent
from tests.test_agent_tools import BLIND, CONTRACT, NOW, TRAIN, copy_tool, module


GOAL = org_expenses.objective_id("Summarize the approved build evidence")
USE = "a different first{tested} case"
FRESH = [dict(c, input="new " + c["input"]) for c in BLIND]


def request(key, objective=GOAL):
    return dict(objective=objective, request_id=key, now=NOW)


def echo(kind="string"):
    return dict(name="Echo", purpose="Copy a checked value", source=copy_tool()["source"],
                contract=dict(input=kind, output=kind), abi=wasm.ABI, runtime="wasmtime==" + wasm.ENGINE)


class LocalMethods(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.author, self.peer = self.root / "maker", self.root / "checker"
        Agent.create(self.author, "Maker", actor="alice").remember("private author note")
        store.create(self.peer, "Checker", "bob")

    def make(self, db):
        return peers.create(db, "alice", TRAIN, name="Build tag", purpose="Extract the first label",
                            **request("make"))

    def method(self):
        with store.database(self.author, write=True) as db:
            item = self.make(db)
            self.assertTrue(item["ok"], item)
            return peers.share(db, "alice", item["id"], item["version"], now=NOW)

    def test_create_share_without_private_inputs_or_registry_metadata(self):
        artifact = self.method()
        self.assertEqual(set(artifact), {"name", "purpose", "source", "contract", "runtime", "abi"})
        with store.database(self.author, write=True) as db, patch.object(wasm, "run") as run:
            item = self.make(db)
            self.assertEqual((item["calls"], item["executions"], item["passed"]), (1, 3, 3))
            self.assertIsNone(item["cost_micros"])
            self.assertEqual(peers.share(db, "alice", item["id"], 1, now=NOW), artifact)
            self.assertEqual(peers.receipt(db, "alice", item["receipt_id"]), item)
            for value in ["private author note", "probe", "alice", item["id"], GOAL,
                          *(value for case in TRAIN for value in case.values())]:
                self.assertNotIn(value, json.dumps(artifact))
            with self.assertRaises(ValueError):
                peers.share(db, "bob", item["id"], 1, now=NOW)
            tools.withdraw(db, "alice", item["id"], 1, now=NOW, reason="Retired.")
            with self.assertRaises(ValueError):
                peers.share(db, "alice", item["id"], 1, now=NOW)
            run.assert_not_called()

    def test_envelope_and_identity_do_not_execute_or_write(self):
        valid = echo()
        with store.database(self.peer) as db, patch.object(wasm, "run") as run:
            checked = peers.validate(valid)
            self.assertEqual(checked, valid)
            self.assertIsNot(checked["contract"], valid["contract"])
            code = peers.fingerprint(valid)
            self.assertRegex(code, "^[0-9a-f]{64}$")
            self.assertEqual(peers.fingerprint(dict(valid, name="Other", purpose="Retitled")), code)
            self.assertNotEqual(peers.fingerprint(echo("integer")), code)
            self.assertNotEqual(peers.fingerprint(dict(valid, source=module("(i32.const 0)"))), code)
            self.assertIsNone(peers.validation(db, "bob", valid, objective=GOAL))
            self.assertEqual(peers.pinned(db, "bob", objective=GOAL), [])
            self.assertEqual(db.total_changes, 0)
            for changed in ({"name": " "}, {"name": "x"*73}, {"purpose": "y"*241}, {"examples": []},
                            {"tests": []}, {"credentials": ""}, {"capabilities": []}, {"dependencies": []},
                            {"abi": "host"}, {"runtime": "wasmtime==1"}, {"contract": dict(CONTRACT, file=True)},
                            {"contract": {"input": "file", "output": "string"}}, {"source": "open('file')"},
                            {"source": module("(i32.const 0)", before='(import "host" "run" (func))')},
                            {"source": "(module (;" + "文"*9000 + ";))"}):
                with self.subTest(field=list(changed)), self.assertRaises(ValueError):
                    peers.validate(dict(valid, **changed))
            run.assert_not_called()

    def test_check_and_run_are_distinct_and_idempotent_across_restart(self):
        method = self.method()
        with store.database(self.peer, write=True) as db:
            with patch.object(wasm, "run", wraps=wasm.run) as sandbox:
                check = peers.evaluate(db, "bob", method, BLIND, **request("trial"))
                self.assertEqual(sandbox.call_args.args, (method["source"], CONTRACT, [c["input"] for c in BLIND]))
            self.assertEqual((check["ok"], check["passed"], check["calls"], check["executions"]), (True, 2, 1, 2))
            self.assertGreater(check["elapsed_ns"], 0)
            self.assertIsNone(check["cost_micros"])
            self.assertFalse(check["pinned"])
            self.assertFalse(tools.discover(db, "bob"))
            self.assertNotIn("gamma", json.dumps(check))
        with store.database(self.peer, write=True) as db:
            self.assertTrue(peers.validation(db, "bob", method, objective=GOAL)["current"])
            result = peers.run(db, "bob", method, USE, **request("use"))
            self.assertEqual(result["value"], "tested")
            self.assertEqual(result["validation_ref"], check["receipt_id"])
            self.assertTrue(result["fresh"])
            self.assertEqual((result["calls"], result["executions"]), (1, 1))
        with store.database(self.peer, write=True) as db, patch.object(wasm, "run") as run:
            self.assertEqual(peers.run(db, "bob", method, USE, **request("use")), result)
            self.assertEqual(peers.evaluate(db, "bob", method, BLIND, **request("trial")), check)
            self.assertEqual(peers.receipt(db, "bob", result["receipt_id"]), result)
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT objective,actor,state FROM org_cost_usage ORDER BY rowid")],
                [(GOAL, "bob", "completed")]*2)
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_receipts").fetchall())
            for key, value in (("use", "changed"), ("trial", USE)):
                with self.assertRaises(ValueError):
                    peers.run(db, "bob", method, value, **request(key))
            run.assert_not_called()

    def test_only_exact_actor_objective_and_checked_artifact(self):
        method = self.method()
        with store.database(self.peer, write=True) as db:
            peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            with patch.object(wasm, "run") as run:
                for actor, artifact, objective in (("alice", method, GOAL), ("bob", method, "other"),
                        ("bob", dict(method, name="Other"), GOAL), ("bob", echo(), GOAL),
                        ("bob", dict(method, source=method["source"]+" "), GOAL)):
                    with self.subTest(actor=actor, name=artifact["name"]), self.assertRaises(ValueError):
                        peers.run(db, actor, artifact, USE, **request("read", objective))
                db.execute("UPDATE person SET paused=1")
                with self.assertRaises(ValueError):
                    peers.run(db, "bob", method, USE, **request("paused"))
                run.assert_not_called()

    def test_previous_inputs_are_never_fresh_checks_or_fresh_use(self):
        method = self.method()
        with store.database(self.peer, write=True) as db:
            for cases in ([], BLIND[:1], [BLIND[0], BLIND[0]]):
                with self.assertRaises(ValueError):
                    peers.evaluate(db, "bob", method, cases, **request("trial"))
            peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            for n, value in enumerate((BLIND[0]["input"], USE, USE)):
                result = peers.run(db, "bob", method, value, **request(f"run-{n}"))
                self.assertEqual(result["fresh"], n == 1)
            for previous in (BLIND[0], dict(input=USE, output="tested")):
                with self.assertRaises(ValueError):
                    peers.evaluate(db, "bob", dict(method, name="Renamed"), [previous, FRESH[0]],
                                   **request("different"))

    def test_negative_check_retires_current_use_without_erasing_pass(self):
        method = self.method()
        incorrect = [FRESH[0], dict(FRESH[1], output="should fail")]
        with store.database(self.peer, write=True) as db:
            first = peers.evaluate(db, "bob", method, BLIND, pin=True, **request("first"))
            self.assertEqual(peers.pinned(db, "bob", objective=GOAL), [method])
            failed = peers.evaluate(db, "bob", method, incorrect, pin=True, **request("fail"))
            self.assertEqual((failed["ok"], failed["passed"], failed["total"], failed["pinned"]),
                             (False, 1, 2, False))
            self.assertTrue(failed["error"])
        with store.database(self.peer, write=True) as db, patch.object(wasm, "run") as run:
            self.assertEqual(peers.evaluate(db, "bob", method, BLIND, pin=True, **request("first")), first)
            self.assertEqual(peers.pinned(db, "bob", objective=GOAL), [])
            self.assertFalse(peers.validation(db, "bob", method, objective=GOAL)["current"])
            with self.assertRaises(ValueError):
                peers.run(db, "bob", method, USE, **request("use"))
            self.assertEqual(peers.receipt(db, "bob", failed["receipt_id"]), failed)
            self.assertEqual(db.execute("SELECT state FROM org_cost_usage WHERE usage_ref=?",
                                        (failed["usage_ref"],)).fetchone()[0], "failed")
            run.assert_not_called()

    def test_hold_decline_and_pin_are_local_even_after_export(self):
        method = self.method()
        archive = self.root / "checkpoint.json"
        with store.database(self.peer, write=True) as db:
            peers.suspend(db, "bob", method, reason="Skip for now", **request("decline"))
            self.assertFalse(peers.validation(db, "bob", method, objective=GOAL)["current"])
            peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            saved = peers.pin(db, "bob", method, **request("pin"))
            self.assertFalse(tools.discover(db, "bob"))
            peers.run(db, "bob", method, "x first{private_output}?", **request("private"))
            store.export(db, archive)
        for text in ("private_output", "Skip for now", "memory.copy", "gamma", "Build tag"):
            self.assertNotIn(text, archive.read_text())
        restored = self.root / "restored"
        store.restore(restored, archive)
        with store.database(restored, write=True) as db:
            self.assertIsNone(peers.validation(db, "bob", method, objective=GOAL))
            with self.assertRaises(ValueError):
                peers.evaluate(db, "bob", method, BLIND, **request("trial"))
        with store.database(self.peer, write=True) as db:
            self.assertEqual(peers.pinned(db, "bob", objective=GOAL), [method])
            peers.suspend(db, "bob", method, reason="Case mismatch", **request("leave"))
            self.assertEqual(peers.pin(db, "bob", method, **request("pin")), saved)
            self.assertFalse(peers.pinned(db, "bob", objective=GOAL))
            self.assertFalse(peers.validation(db, "bob", method, objective=GOAL)["current"])
            with self.assertRaises(ValueError):
                peers.fork(db, "bob", method, BLIND, name="Clone", purpose="Try it", **request("fork"))
            with self.assertRaises(ValueError):
                peers.run(db, "bob", method, USE, **request("use"))

    def test_fork_enters_discovery_by_explicit_choice_only(self):
        method = self.method()
        options = dict(name="My labels", purpose="Private parser", **request("fork"))
        with store.database(self.peer, write=True) as db:
            peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            self.assertFalse(tools.discover(db, "bob"))
            local = peers.fork(db, "bob", method, BLIND, **options)
            self.assertEqual([c["id"] for c in tools.discover(db, "bob")], [local["id"]])
            self.assertEqual(peers.fork(db, "bob", method, BLIND, **options), local)
            with self.assertRaises(ValueError):
                peers.fork(db, "bob", method, BLIND, **dict(options, request_id="other"))
            copy = peers.share(db, "bob", local["id"], local["version"], now=NOW)
            self.assertEqual(peers.fingerprint(copy), peers.fingerprint(method))
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 2)

    def test_training_inputs_cannot_be_reused_as_local_blind_proof_on_a_renamed_copy(self):
        method = self.method()
        with store.database(self.author, write=True) as db, patch.object(wasm, "run") as sandbox:
            with self.assertRaises(ValueError):
                peers.evaluate(db, "alice", dict(method, purpose="Another caption"), TRAIN, **request("trial"))
            sandbox.assert_not_called()

    def test_synthesis_failure_without_a_guest_and_failed_private_regression(self):
        with store.database(self.author, write=True) as db:
            invalid = [dict(case, output="identical") for case in TRAIN]
            decline = peers.create(db, "alice", invalid, name="Constant", purpose="Ignore",
                                   **request("constant"))
            self.assertFalse(decline["ok"])
            self.assertTrue(decline["error"])
            self.assertEqual((decline["calls"], decline["executions"]), (0, 0))
            self.assertEqual(peers.receipt(db, "alice", decline["receipt_id"]), decline)
            first = self.make(db)
            changed = [dict(c, input=c["input"].replace("first", "second")) for c in TRAIN]
            bad = peers.create(db, "alice", changed, name="Build tag", purpose="Extract the second label",
                               **request("new"))
            self.assertEqual((bad["ok"], bad["passed"], bad["regression"]["passed"]), (False, 3, 0))
            self.assertEqual((bad["calls"], bad["executions"]), (2, 6))
            with self.assertRaises(ValueError):
                peers.share(db, "alice", bad["id"], bad["version"], now=NOW)
            self.assertEqual(peers.fingerprint(peers.share(db, "alice", first["id"], 1, now=NOW)),
                             first["fingerprint"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 3)

    def test_failed_sandbox_and_first_actual_attempt_are_distinguishable(self):
        method = self.method()
        with store.database(self.peer, write=True) as db:
            with patch.object(wasm, "engine_path", return_value=None):
                absent = peers.evaluate(db, "bob", method, BLIND, **request("offline"))
            self.assertEqual((absent["ok"], absent["calls"], absent["executions"]), (False, 1, 0))
            self.assertEqual(absent["error"], wasm.UNAVAILABLE)
            actual = peers.evaluate(db, "bob", method, BLIND, **request("online"))
            self.assertTrue(actual["ok"])
            trapped = peers.run(db, "bob", method, "no supported fields", **request("trap"))
            self.assertFalse(trapped["ok"])
            self.assertNotIn("value", trapped)
            self.assertEqual((trapped["calls"], trapped["executions"]), (1, 1))
            self.assertIn("trapped", trapped["error"])
            with patch.object(wasm, "run") as sandbox:
                self.assertEqual(peers.evaluate(db, "bob", method, BLIND, **request("offline")), absent)
                self.assertEqual(peers.run(db, "bob", method, "no supported fields", **request("trap")), trapped)
                sandbox.assert_not_called()

    def test_unsafe_output_or_changed_module_is_not_returned(self):
        method = self.method()
        with store.database(self.peer, write=True) as db:
            check = peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            for index, (module_id, value) in enumerate((("0"*64, "wrong code"),
                                                       (check["module_sha256"], "password=" + "x"*22))):
                with patch.object(wasm, "run", return_value=dict(
                        cases=[dict(value=value)], module_sha256=module_id, elapsed_ns=12)):
                    result = peers.run(db, "bob", method, USE, **request(f"recheck-{index}"))
                self.assertFalse(result["ok"])
                self.assertNotIn(value, json.dumps(result))
                self.assertNotIn("value", result)

    def test_private_typed_values_and_objective_binding(self):
        method = echo("integer")
        goal = "Summarize the approved build evidence"
        with store.database(self.peer, write=True) as db:
            cases = [dict(input=v, output=v) for v in (-3, 0)]
            peers.evaluate(db, "bob", method, cases, **request("trial", goal))
            self.assertTrue(peers.validation(db, "bob", method, objective=GOAL)["current"])
            large = 2**53+1
            self.assertEqual(peers.run(db, "bob", method, large, **request("use"))["value"], large)
            with self.assertRaises(ValueError):
                peers.run(db, "bob", method, True, **request("invalid"))
            self.assertEqual([r[0] for r in db.execute("SELECT DISTINCT objective FROM org_cost_usage")], [GOAL])

    def test_check_lives_in_the_caller_transaction_and_tampered_receipts_fail_closed(self):
        method = self.method()
        with self.assertRaises(RuntimeError), store.database(self.peer, write=True) as db:
            peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            raise RuntimeError("caller abort")
        with store.database(self.peer, write=True) as db:
            self.assertIsNone(peers.validation(db, "bob", method, objective=GOAL))
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_usage").fetchone())
            check = peers.evaluate(db, "bob", method, BLIND, **request("trial"))
            db.execute("UPDATE agent_peer_tool_receipts SET result='{}' WHERE ref=?", (check["receipt_id"],))
            with self.assertRaises(ValueError):
                peers.receipt(db, "bob", check["receipt_id"])
            with self.assertRaises(ValueError):
                peers.run(db, "bob", method, USE, **request("bad"))

    def test_archive_restore_keeps_native_training_and_use_separate_from_blind_checks(self):
        archive, restored = self.root / "author.json", self.root / "restored"
        with store.database(self.author, write=True) as db:
            own = tools.synthesize(db, "alice", "Local parser", TRAIN, **request("native"))
            tools.execute(db, "alice", own["id"], own["version"], USE, **request("native-use"))
            method = peers.share(db, "alice", own["id"], own["version"], now=NOW)
            store.export(db, archive)
        store.restore(restored, archive)
        with store.database(restored, write=True) as db:
            for cases in (TRAIN, [BLIND[0], dict(input=USE, output="tested")]):
                with self.assertRaises(ValueError):
                    peers.evaluate(db, "alice", method, cases, **request("check"))
            passed = peers.evaluate(db, "alice", method, BLIND, **request("check"))
            self.assertTrue(passed["ok"])
            self.assertFalse(peers.run(db, "alice", method, USE, **request("repeat"))["fresh"])

    def test_oversize_synthesis_has_a_stable_nonexecution_receipt(self):
        examples = [dict(c, output="Q"*300+" "+c["output"]) for c in TRAIN]
        options = dict(name="Long prefix", purpose="Decorate labels", **request("large"))
        with store.database(self.author, write=True) as db, patch.object(wasm, "run") as sandbox:
            failure = peers.create(db, "alice", examples, **options)
            self.assertEqual((failure["ok"], failure["calls"], failure["executions"]), (False, 0, 0))
            self.assertTrue(failure["error"])
            self.assertEqual(peers.create(db, "alice", examples, **options), failure)
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_usage").fetchone())
            self.assertFalse(tools.discover(db, "alice"))
            sandbox.assert_not_called()
