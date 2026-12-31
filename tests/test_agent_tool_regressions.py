"""Replacement eligibility after real Wasm measurements, retries and restarts."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_tools as tools, agent_wasm, org_store
from studio import source_ref
from studio.agent import Agent
from tests.test_agent_tools import NOW, copy_tool, module
from tests import seeded_roster


def log(lane, crate, code):
    return dict(input=f"build {lane} crate[{crate}] {lane} error{{{code}}} {lane}", output=f"{crate}|{code}")


TRAIN = [log("a", "core", "E1"), log("b", "sync", "F2")]
REVIEW = [log("c", "rpc", "G3"), log("d", "io", "H4")]
NARROW = [log("x", "peer", "J5"), log("x", "node", "K6")]
FRESH = [log("x", "data", "L7"), log("x", "bridge", "M8")]


def identity(*values):
    return [dict(input=value, output=value) for value in values]


def echo(*values, name="echo", source=None, kind="string"):
    return dict(copy_tool(), name=name, tests=identity(*values), contract=dict(input=kind, output=kind),
                source=source or copy_tool()["source"])


class Replacement(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tools"
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.open()
        self.addCleanup(lambda: self.db.close())

    def open(self):
        if hasattr(self, "db"):
            self.db.commit()
            self.db.close()
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row

    def request(self, key):
        return dict(now=NOW, objective="test", request_id=key)

    def author(self, proposal, key):
        item = tools.author(self.db, "maker", proposal, **self.request(key))
        self.assertTrue(item["ok"], item)
        return item["id"], item["version"]

    def review(self, tool, cases, key):
        tools.submit(self.db, "maker", *tool, now=NOW, reviewer="checker")
        return tools.evaluate(self.db, "checker", *tool, cases, **self.request(key))

    def approve(self, tool):
        tools.approve(self.db, "checker", *tool, now=NOW, reason="Verified independently.")

    def release(self, version, check):
        tool = self.author(echo(f"case-{version}", f"example-{version}"), f"new-{version}")
        result = self.review(tool, check, f"blind-{version}")
        self.assertTrue(result["ok"], result)
        self.approve(tool)
        return tool

    def active(self, tool):
        for actor in ("maker", "peer"):
            card, = tools.discover(self.db, actor, "echo")
            self.assertEqual((card["id"], card["version"]), tool)

    def retained_lineage(self):
        self.author(echo("a", "b", "c"), "first")
        shared = self.author(echo("c", "d", "e"), "second")
        self.assertTrue(self.review(shared, identity("blind", "fresh"), "check-second")["ok"])
        self.approve(shared)
        old = self.author(echo("discarded"), "third")
        self.assertTrue(self.review(old, identity("old", "obsolete"), "check-third")["ok"])
        self.approve(old)
        draft = self.author(echo("six", "seven", "a"), "fourth")
        tools.withdraw(self.db, "maker", *old, now=NOW, reason="Retire this release.")
        self.open()
        return draft

    def test_authoring_reopen_and_review_use_the_current_schema(self):
        contract = echo("one")["contract"]
        self.assertEqual(tools.author_batches(self.db, "maker", "echo", contract, NOW), (1, None))
        self.assertFalse(tools.installed(self.db))
        draft = self.author(echo("first"), "draft")
        self.open()
        trace = []
        self.db.set_trace_callback(trace.append)
        try:
            self.assertEqual(self.author(echo("first"), "draft"), draft)
            tools.author_batches(self.db, "maker", "echo", contract, NOW)
            self.assertTrue(self.review(draft, identity("next", "last"), "check")["ok"])
            self.approve(draft)
            self.active(draft)
        finally:
            self.db.set_trace_callback(None)
        self.assertFalse([s for s in trace if s.lstrip().upper().startswith(("CREATE", "ALTER"))])

    def test_interrupted_registry_creation_can_retry_after_reopen(self):
        def interrupt(action, *args):
            return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_INDEX else sqlite3.SQLITE_OK
        self.db.set_authorizer(interrupt)
        with self.assertRaises(sqlite3.DatabaseError):
            self.author(echo("first"), "draft")
        self.open()
        self.assertFalse(tools.installed(self.db))
        self.active(self.release(1, identity("next", "last")))

    def test_missing_review_data_does_not_prevent_a_separate_review(self):
        original = self.release(1, identity("blue", "red"))
        self.db.execute("DROP TABLE agent_tool_holdouts")
        self.open()
        draft = self.author(echo("second", name="separate"), "separate")
        self.assertTrue(self.review(draft, identity("next", "last"), "check")["ok"])
        self.approve(draft)
        self.active(original)
        self.assertEqual(self.db.execute("SELECT count(*) FROM agent_tool_holdouts").fetchone()[0], 1)

    def test_history_keeps_exact_cases_through_a_withdrawn_ancestor(self):
        tool, version = self.retained_lineage()
        contract = copy_tool()["contract"]
        expected = identity("six", "seven", "a", "c", "d", "e", "blind", "fresh", "b")
        self.assertEqual(tools._history(self.db, tool, version, contract, NOW), expected)
        self.db.execute("UPDATE agent_tool_holdouts SET cases='[]'")
        with self.assertRaises(ValueError):
            tools._history(self.db, tool, version, contract, NOW)

    def test_regression_batches_charge_independently_when_the_compiled_module_changes(self):
        tool, version = self.retained_lineage()
        row, manifest = tools._version(self.db, tool, version)
        digest = json.loads(row["validation"])["module_sha256"]
        for module_hash, state in ((digest, "completed"), ("0" * 64, "failed")):
            request = tools._request("checker", "test", state, "review", [tool, version])
            check = dict(ok=True, module_sha256=module_hash)
            tools._regress(self.db, "checker", NOW, request, tool, version, manifest, version, check)
            self.assertTrue(check["fresh_ok"])
            self.assertEqual(check["ok"], state == "completed")
            if not check["ok"]:
                self.assertIn("Compiled tool changed", check["error"])
            summary = check["regression"]
            self.assertEqual((summary["total"], summary["passed"]), (9, 9))
            self.assertEqual(len(summary["usage_refs"]), 2)
            self.assertNotEqual(*summary["usage_refs"])
            batches = []
            for ref in summary["usage_refs"]:
                result, charge = self.db.execute("""SELECT result,state FROM agent_tool_runs
                    JOIN org_cost_usage ON usage_ref=ref WHERE ref=? AND phase='regression'""", (ref,)).fetchone()
                self.assertEqual(charge, state)
                batches.append(json.loads(result))
            self.assertEqual([b["total"] for b in batches], [6, 3])
            self.assertGreater(summary["fuel"], 0)
            self.assertEqual(summary["fuel"], sum(batch["fuel"] for batch in batches))

    def test_rejected_or_explicitly_empty_history_does_not_run_or_charge(self):
        tool, version = self.author(echo("first"), "initial")
        _, manifest = tools._version(self.db, tool, version)
        request = tools._request("checker", "test", "rejected", "review", [tool, version])
        before = self.db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0]
        self.db.execute("UPDATE agent_tool_versions SET parent=version")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected execution")):
            for cases, error in ((None, "Invalid tool lineage."), ([], "No previous cases available.")):
                check = dict(ok=True)
                tools._regress(self.db, "checker", NOW, request, tool, version, manifest, version, check, cases=cases)
                self.assertFalse(check["ok"])
                self.assertEqual(check["error"], error)
                self.assertEqual(check["regression"]["usage_refs"], [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], before)
        self.assertFalse(self.db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='regression'").fetchone())

    def test_prior_blind_alone_catches_a_regression_across_three_releases_and_restarts(self):
        # Only the first review covers a value starting with "Z". The candidate
        # passes the original author tests and everything in the second release.
        self.release(1, identity("Zebra", "ant"))
        self.open()
        current = self.release(2, identity("dog", "cat"))
        trap = copy_tool()["source"].replace("(memory.copy", """(if
            (i32.eq (i32.load8_u (i32.const 0)) (i32.const 90)) (then unreachable)) (memory.copy""")
        draft = self.author(echo("blue", "red", source=trap), "draft")
        self.active(current)
        with self.assertRaises(ValueError):
            tools.execute(self.db, "maker", *draft, "blue", **self.request("unreleased"))
        self.open()
        tools.submit(self.db, "maker", *draft, reviewer="checker", now=NOW)
        with self.assertRaisesRegex(ValueError, "unseen"):
            tools.evaluate(self.db, "checker", *draft, identity("Zebra", "kite"), **self.request("reuse"))
        fresh = identity("lion", "horse")
        result = tools.evaluate(self.db, "checker", *draft, fresh, **self.request("check"))
        self.assertFalse(result["ok"])
        self.assertTrue(result["fresh_ok"])
        self.assertEqual((result["passed"], result["total"], result["baseline"]["passed"]), (2, 2, 2))
        guard = result["regression"]
        self.assertEqual((guard["version"], guard["passed"], guard["total"]), (2, 7, 8))
        self.assertEqual(len(guard["usage_refs"]), 2)
        self.assertEqual(sorted(tuple(r) for r in self.db.execute("""SELECT phase,state FROM agent_tool_runs
            JOIN org_cost_usage ON ref=usage_ref WHERE version=3 AND agent_tool_runs.actor='checker'""")),
            [("regression", "completed"), ("regression", "failed"), ("review", "completed")])
        self.open()
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Replayed an operation")):
            self.assertEqual(result, tools.evaluate(self.db, "checker", *draft, fresh, **self.request("check")))
            with self.assertRaises(ValueError):
                self.approve(draft)
            self.active(current)
            cards = tools.versions(self.db, "maker")
            self.assertEqual(cards[0]["state"], "rejected")
            self.assertNotIn("Zebra", json.dumps([cards, result, tools.export_state(self.db, "maker"),
                                                  tools.implementation(self.db, "maker", *draft)]))
        self.assertEqual(tools.execute(self.db, "peer", *current, "Zebra", **self.request("again"))["value"],
                         "Zebra")

    def test_repeated_examples_cannot_replace_a_missing_private_regression_summary(self):
        self.author(echo("blue", "green"), "initial")
        revised = self.author(echo("blue", "green", "red"), "revision")
        self.open()
        self.assertEqual(tools.publish(self.db, "maker", *revised)["manifest"]["tests"],
                         identity("blue", "green", "red"))
        self.db.execute("""UPDATE agent_tool_versions SET validation=json_remove(validation, '$.regression')
                           WHERE tool=? AND version=?""", revised)
        self.open()
        self.assertEqual(tools.discover(self.db, "maker"), [])
        with self.assertRaises(ValueError):
            tools.publish(self.db, "maker", *revised)
        with self.assertRaises(ValueError):
            tools.execute(self.db, "maker", *revised, "red", **self.request("blocked"))
        with self.assertRaises(ValueError):
            tools.submit(self.db, "maker", *revised, reviewer="checker", now=NOW)

    def test_missing_holdout_requires_exact_reviewer_recovery(self):
        suite = identity("Zebra", "ant")
        current = self.release(1, suite)
        self.db.execute("DROP TABLE agent_tool_holdouts")
        self.open()
        draft = self.author(echo("new"), "draft")
        failed = self.review(draft, identity("horse", "dog"), "blind")
        self.assertFalse(failed["ok"])
        self.assertIn("Restore", failed["error"])
        self.active(current)
        changed = [suite[0], dict(input="ant", output="different")]
        for actor, cases in (("maker", suite), ("stranger", suite), ("checker", changed)):
            with self.assertRaises(ValueError):
                tools.restore_review_cases(self.db, actor, *current, cases, now=NOW)
        tools.restore_review_cases(self.db, "checker", *current, suite, now=NOW)
        self.open()
        self.active(self.release(3, identity("bird", "fish")))

    def test_approval_rechecks_suite_and_rejects_replacement_with_changed_history(self):
        current = self.release(1, identity("blue", "red"))
        draft = self.author(echo("new"), "draft")
        check = self.review(draft, identity("gold", "rose"), "review")
        self.assertTrue(check["regression"]["ok"])
        self.active(current)
        self.db.execute("UPDATE agent_tool_holdouts SET cases=? WHERE ref!=?",
                        (json.dumps(identity("blue", "yellow")), check["usage_ref"]))
        self.open()
        with self.assertRaises(ValueError):
            self.approve(draft)
        self.active(current)

    def test_missing_regression_batch_cannot_be_approved_or_used_as_a_private_tool(self):
        current = self.release(1, identity("green", "blue"))
        draft = self.author(echo("test"), "draft")
        result = self.review(draft, identity("red", "orange"), "review")
        self.assertTrue(result["ok"])
        self.db.execute("DELETE FROM agent_tool_runs WHERE phase='regression'")
        self.open()
        with self.assertRaises(ValueError):
            self.approve(draft)
        self.active(current)
        with self.assertRaises(ValueError):
            tools.publish(self.db, "maker", *draft)

    def test_approved_replacement_backup_copies_local_compatibility_without_review_authority(self):
        self.release(1, identity("hidden-one", "hidden-two"))
        current = self.release(2, identity("hidden-three", "hidden-four"))
        backup = tools.export_state(self.db, "maker")
        self.assertNotIn("hidden-", json.dumps(backup))
        self.assertTrue(all(r["phase"] == "author" for r in backup["receipts"]))
        restored = self.enterContext(closing(sqlite3.connect(":memory:")))
        restored.row_factory = sqlite3.Row
        tools.restore_state(restored, "maker", backup)
        self.assertFalse(tools.discover(restored, "peer"))
        head, = tools.discover(restored, "maker")
        self.assertEqual((head["id"], head["version"], head["shared"]), (*current, False))

    def test_transfer_must_preserve_the_receiving_registry_history(self):
        current = self.release(1, identity("blue", "red"))
        other = Agent.create(self.path.parent / "other", "Other")
        proposal = dict(echo(), source=module("""(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 0)))
                                                 (i32.const 1)"""),
                        tests=identity("a", "b"))
        entry = other.author(proposal, objective="echo")
        with other.store() as db:
            selected = tools.publish(db, other.actor, entry["id"], entry["version"])
        receipt = tools.import_candidate(self.db, "maker", selected, **self.request("transfer"))
        self.assertEqual((receipt["id"], receipt["version"]), (current[0], 2))
        self.active(current)
        result = self.review((receipt["id"], 2), identity("c", "d"), "review")
        self.assertEqual((result["fresh_ok"], result["ok"], result["regression"]["passed"]), (True, False, 0))
        self.active(current)

    def test_later_draft_fences_checked_version_and_rollback_skips_unreleased_draft(self):
        current = self.release(1, identity("blue", "red"))
        draft = self.author(echo("new"), "draft")
        self.assertTrue(self.review(draft, identity("gold", "rose"), "check")["ok"])
        latest = self.author(echo("another"), "latest")
        with self.assertRaises(ValueError):
            self.approve(draft)
        self.assertTrue(self.review(latest, identity("green", "yellow"), "final")["ok"])
        self.approve(latest)
        self.active(latest)
        self.assertEqual(tools.rollback(self.db, "checker", *latest, now=NOW, reason="Undo."), 1)
        self.active(current)

    def test_typed_contract_change_must_be_a_separate_specialist(self):
        current = self.release(1, identity("blue", "red"))
        numbers = echo(10, 20, kind="integer")
        draft = self.author(numbers, "incompatible")
        refused = self.review(draft, identity(30, 40), "check")
        self.assertFalse(refused["ok"])
        self.assertIn("contract", refused["error"])
        self.active(current)
        specialist = self.author(dict(numbers, name="numbers"), "specialist")
        self.assertTrue(self.review(specialist, identity(30, 40), "valid")["ok"])
        self.approve(specialist)
        self.assertEqual(tools.execute(self.db, "peer", *specialist, 123, **self.request("read"))["value"], 123)
        self.active(current)

    def test_direct_private_author_rejects_changed_outputs_even_on_retry_after_restore(self):
        person = Agent.create(self.path.parent / "private", "Builder")
        first = person.author(echo("blue", "red"), objective="echo")
        initial = dict(echo(), source=module("""(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 0)))
                                                (i32.const 1)"""),
                       tests=[dict(input=s, output=s[0]) for s in ("blue", "red")])
        result = person.author(initial, objective="echo")
        self.assertFalse(result["ok"])
        self.assertEqual((result["passed"], result["regression"]["passed"]), (2, 0))
        person.export(self.path.parent / "export")
        restored = Agent.restore(self.path.parent / "restored", self.path.parent / "export")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Duplicate validation")):
            self.assertEqual(restored.author(initial, objective="echo"), result)
            inactive, active = restored.inspect()["tools"]
            self.assertEqual((inactive["state"], active["personal"], active["digest"]),
                             ("failed", True, first["digest"]))

    def test_generated_private_revision_cannot_replace_with_a_narrower_parser(self):
        person = Agent.create(self.path.parent / "personal", "Builder")
        first = person.synthesize("parser", TRAIN, objective="diagnostics")
        second = person.synthesize("parser", NARROW, objective="diagnostics")
        self.assertFalse(second["ok"])
        self.assertEqual(second["regression"]["total"], 3)
        self.assertEqual(second["regression"]["passed"], 0)
        changed = Agent(person.path)
        self.assertTrue(changed.synthesize("x-only", NARROW, objective="diagnostics")["ok"])
        item = log("e", "cipher", "N9")
        goal = changed.goal("diagnostics", tool=first["id"], **source_ref.record(item["input"]))
        self.assertEqual(changed.run(goal=goal, steps=3)["text"], item["output"])
