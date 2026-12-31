"""Executable pure tools under actual Wasmtime. No provider or service access."""
from contextlib import closing
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_synthesis, agent_tools as tools, agent_wasm as wasm


TRAIN = [{"input": "one|first{alpha} x", "output": "alpha"},
         {"input": "two!first{beta}.", "output": "beta"}]
BLIND = [{"input": "other first{gamma}!", "output": "gamma"},
         {"input": "new first{délta}?", "output": "délta"}]
CONTRACT = {"input": "string", "output": "string"}
NOW = 1800000000


def module(body, *, before="", pages="1 1"):
    return (f'(module {before} (memory (export "memory") {pages})'
            f'(func (export "run") (param i32) (result i32) {body}))')


def copy_tool():
    # A separately authored non-numerical tool, independent of the example learner.
    return dict(name="echo", purpose="Return the supplied value as plain text.",
                contract=CONTRACT, tests=TRAIN[:1],
                source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)"))


class Isolation(TestCase):
    def test_data_segment_and_runtime_write_under_child_limits(self):
        sources = {
            "data": module("(i32.const 1)", before='(data (i32.const 32768) "A")'),
            "store": module("(i32.store8 (i32.const 32768) (i32.const 65)) (i32.const 1)"),
        }
        for name, source in sources.items():
            with self.subTest(initialization=name):
                cases = wasm.run(source, CONTRACT, ["example", "again"])["cases"]
                self.assertEqual([case.get("value") for case in cases], ["A", "A"], cases)
                for case in cases:
                    self.assertGreater(case["fuel"], 0)

    def test_engine_rejects_imports_before_instantiation(self):
        text = module("(i32.const 0)", before='(import "host" "reader" (func $reader))')
        out = wasm.run(text, CONTRACT, ["test"])
        self.assertIn("Imports", out["cases"][0]["error"])

    def test_fuel_memory_output_type_and_bad_source(self):
        fixtures = [
            (module("(loop $spin (br $spin)) (i32.const 0)"), "trapped"),
            (module("(i32.const 0)", before='(data (i32.const 65535) "AB")'), "trapped"),
            (module("(i32.const 0)", pages="2 2"), "memory"),
            (module("(i32.const 0)", pages="1"), "memory"),
            (module("(i32.const 4097)"), "length"),
            (module("(i32.const -1)"), "length"),
            (module("(i32.store8 (i32.const 32768) (i32.const 255)) (i32.const 1)"), "UTF-8"),
            ("(module (func))", "memory"),
            ("(module invalid)", "Invalid"),
        ]
        for source, reason in fixtures:
            with self.subTest(reason=reason):
                result = wasm.run(source, CONTRACT, ["input"])
                self.assertIn(reason, result["cases"][0]["error"])
        bad = wasm.run(copy_tool()["source"], dict(input="string", output="integer"), ["true"])
        self.assertIn("contract", bad["cases"][0]["error"])

    def test_child_has_no_inherited_environment_or_shell(self):
        with patch.object(subprocess, "run", wraps=subprocess.run) as launcher:
            out = wasm.run(copy_tool()["source"], CONTRACT, ["世界", "ok"])
        self.assertEqual([c["value"] for c in out["cases"]], ["世界", "ok"])
        self.assertEqual(launcher.call_count, 1)
        cmd, kwargs = launcher.call_args.args[0], launcher.call_args.kwargs
        self.assertEqual(cmd[1:4], ["-I", "-S", "-B"])
        self.assertEqual(kwargs["env"], {})
        self.assertTrue(kwargs["close_fds"])
        self.assertFalse(kwargs.get("shell"))
        self.assertLessEqual(kwargs["timeout"], 3)
        self.assertEqual(set(json.loads(kwargs["input"])), {"source", "inputs"})

    def test_missing_runtime_timeout_and_unavailable_process_fail_closed(self):
        for exc in (OSError, subprocess.TimeoutExpired("worker", 1)):
            with self.subTest(exc=exc), patch.object(subprocess, "run", side_effect=exc):
                result = wasm.run(copy_tool()["source"], CONTRACT, ["input"])
                self.assertNotIn("value", result["cases"][0])
        with patch.object(wasm.importlib.util, "find_spec", return_value=None), patch.object(subprocess, "run") as run:
            result = wasm.run(copy_tool()["source"], CONTRACT, ["input"])
            run.assert_not_called()
            self.assertIn("Isolation unavailable", result["cases"][0]["error"])

    def test_store_is_fresh_even_in_a_single_batch(self):
        source = module("""(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 65000)))
                           (i32.store8 (i32.const 65000) (i32.const 65)) (i32.const 1)""")
        out = wasm.run(source, CONTRACT, ["one", "two"])
        self.assertEqual([r["value"] for r in out["cases"]], ["\x00", "\x00"])

    def test_typed_contract_strict_integer_and_byte_bounds(self):
        for kind, value in (("integer", 9007199254740993), ("boolean", False),
                            ("strings", ["A", "文"]), ("string", "0.00250000 SYS")):
            with self.subTest(kind=kind):
                out = wasm.run(copy_tool()["source"], dict(input=kind, output=kind), [value])
                self.assertEqual(out["cases"][0]["value"], value)
        for kind, value in (("integer", True), ("string", "文"*12000), ("integer", 2**63),
                            ("strings", [1]), ("boolean", "true")):
            with self.assertRaises(ValueError):
                wasm.encode(value, kind)


class Registry(TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")))

    def request(self, key):
        return dict(objective="study:first-build", request_id=key, now=NOW)

    def candidate(self, suffix="", examples=TRAIN):
        record = tools.synthesize(self.db, "maker", "fixture", examples, **self.request("create"+suffix))
        self.assertTrue(record["ok"], record)
        return record["id"], record["version"]

    def approved(self, suffix=""):
        key, version = self.candidate(suffix)
        tools.submit(self.db, "maker", key, version, reviewer="checker", now=NOW)
        fresh = [dict(t, input=suffix+t["input"]) for t in BLIND]
        result = tools.evaluate(self.db, "checker", key, version, fresh, **self.request("review"+suffix))
        self.assertTrue(result["ok"])
        tools.approve(self.db, "checker", key, version, now=NOW, reason="Unseen outputs matched.")
        return key, version

    def test_own_ranked_exact_selector_verifies_only_eligible_current_methods(self):
        from studio import agent_discovery as discovery
        db=self.db
        sample=dict(input="sample",output="sample")
        extra=dict(input="additional",output="additional")
        def author(actor,name,operation,tests=None):
            proposal=dict(copy_tool(),name=name,purpose="Copy the sample.",
                          tests=[sample] if tests is None else tests)
            receipt=tools.author(db,actor,proposal,objective="inspection",request_id=operation,now=NOW)
            self.assertTrue(receipt["ok"],receipt)
            return receipt
        target=author("maker","echo","exact-own")
        # An author's tool name can be another current tool's opaque ID.
        collision=author("maker",target["id"],"exact-collision")
        foreign=author("peer","echo","exact-foreign")
        tools.submit(db,"peer",foreign["id"],foreign["version"],reviewer="checker",now=NOW)
        review=tools.evaluate(db,"checker",foreign["id"],foreign["version"],
            [dict(input="fresh one",output="fresh one"),dict(input="fresh two",output="fresh two")],
            **self.request("exact-review"))
        self.assertTrue(review["ok"],review)
        tools.approve(db,"checker",foreign["id"],foreign["version"],now=NOW,reason="Unseen input matched.")
        for i in range(6):
            author("maker",f"unrelated-{i}",f"exact-unrelated-{i}")
        damaged=author("maker","damaged","exact-damaged")
        retired=author("maker","retired","exact-retired")
        tools.withdraw(db,"maker",retired["id"],retired["version"],now=NOW,reason="Withdrawn.")
        db.execute("UPDATE agent_tool_versions SET digest='damaged' WHERE tool=?",(damaged["id"],))
        public=tools.discover(db,"maker",shared_only=True)
        self.assertEqual([c["id"] for c in public],[foreign["id"]])

        def row(tool,phase="plan",goal="echo"):
            return dict(id="exact-goal",objective=goal,tool=tool,phase=phase,step=0,brief="sample")
        def broad(r,*,choosing=False,value="sample"):
            query=r["objective"] if r["phase"]=="learn" else ""
            cards=[c for c in tools.discover(db,"maker",query) if c["author"]=="maker"]
            return discovery.rank(cards,r,value,db=db,choosing=choosing)
        def actual(r,*,choosing=False,value="sample"):
            return discovery.ranked(db,"maker",r,value,choosing=choosing)

        with patch.object(wasm,"run",side_effect=AssertionError("Discovery cannot execute a guest.")):
            expected=broad(row("echo"))
            with patch.object(tools,"_checked_version",wraps=tools._checked_version) as verification:
                found=actual(row("echo"))
            self.assertEqual(found,expected)
            self.assertEqual([card["id"] for _,card in found],[target["id"]])
            old_pin=discovery.pin(found[0][1])
            self.assertEqual(verification.call_count,1,"Exact own selector verified unrelated active methods")
            for selector,ids,count in ((target["id"],{target["id"],collision["id"]},2),
                    (collision["id"],{collision["id"]},1),
                    ("unknown",set(),0),("ECHO",set(),0),
                    (foreign["id"],set(),0),("damaged",set(),1),("retired",set(),0)):
                r=row(selector)
                expected=broad(r)
                with patch.object(tools,"_checked_version",wraps=tools._checked_version) as verification:
                    found=actual(r)
                self.assertEqual(found,expected)
                self.assertEqual({c["id"] for _,c in found},ids)
                self.assertEqual(verification.call_count,count)
            for selector in ("","auto","echo",target["id"]):
                for choosing in (True,False):
                    for phase,goal in (("plan","echo"),("learn","sample")):
                        r=row(selector,phase,goal)
                        self.assertEqual(actual(r,choosing=choosing),broad(r,choosing=choosing))
            self.assertEqual(tools.discover(db,"maker",shared_only=True),public)

        replacement=author("maker","echo","exact-revision",[sample,extra])
        self.assertEqual(replacement["id"],target["id"])
        self.assertGreater(replacement["version"],target["version"])
        current=actual(row("echo"))
        self.assertEqual(current,broad(row("echo")))
        self.assertEqual(current[0][1]["version"],replacement["version"])
        self.assertFalse(discovery.same_operation(current[0][1],old_pin))
        failed=tools.author(db,"maker",dict(copy_tool(),tests=[dict(input="sample",output="wrong")]),
                           **self.request("exact-failed-replacement"))
        self.assertFalse(failed["ok"])
        self.assertEqual(actual(row("echo")),current)

        approved,v1=self.approved("exact-own-approved")
        revised=[dict(t,input="static:"+t["input"].replace("one|","").replace("two!","")) for t in TRAIN]
        _,v2=self.candidate("exact-rejected",revised)
        tools.submit(db,"maker",approved,v2,reviewer="checker",now=NOW)
        reject=tools.evaluate(db,"checker",approved,v2,
            [dict(t,input="live:"+t["input"]) for t in BLIND],**self.request("exact-rejected-review"))
        self.assertFalse(reject["ok"])
        check=row("fixture",goal="fixture")
        got=actual(check,choosing=True,value=TRAIN[0]["input"])
        self.assertEqual(got,broad(check,choosing=True,value=TRAIN[0]["input"]))
        self.assertEqual([(c["id"],c["version"]) for _,c in got],[(approved,v1)])
        self.assertIn(foreign["id"],{c["id"] for c in tools.discover(db,"maker",shared_only=True)})
        db.execute("DELETE FROM agent_tool_runs WHERE tool=? AND phase='review'",(foreign["id"],))
        self.assertNotIn(foreign["id"],{c["id"] for c in tools.discover(db,"maker",shared_only=True)})
        self.assertEqual(actual(row("echo")),current)

    def test_personal_inventory_reuses_the_selected_version_rows(self):
        ids = []
        for i in range(6):
            proposal = dict(copy_tool(), name=f"echo-{i}", purpose=f"Inspection {i % 2}",
                            tests=[dict(input="sample", output="sample")])
            receipt = tools.author(self.db, "maker", proposal, objective="inspection",
                                   request_id=f"author-{i}", now=NOW+i)
            self.assertTrue(receipt["ok"])
            ids.append(receipt["id"])
        tools.withdraw(self.db, "maker", ids[3], 1, now=NOW+7, reason="Retired tool")
        # A historical version with invalid evidence is still excluded, not
        # treated as verified just because the inventory query selected it.
        self.db.execute("UPDATE agent_tool_versions SET digest='changed' WHERE tool=?", (ids[4],))
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            self.assertEqual([card["id"] for card in tools.discover(self.db, "maker")],
                             [ids[i] for i in (5,2,1,0)])
            self.assertEqual([card["id"] for card in tools.discover(self.db, "maker", "Inspection 1")],
                             [ids[i] for i in (5,1,2,0)])
            cards = tools.versions(self.db, "maker")
            self.assertEqual([card["id"] for card in cards], [ids[i] for i in (5,3,2,1,0)])
            self.assertEqual([(card["state"], card["personal"]) for card in cards],
                             [("private", True), ("withdrawn", False)] + [("private", True)] * 3)
        finally:
            self.db.set_trace_callback(None)
        # Every joined row already contains the full manifest. These simple
        # private versions have no historical lineage that needs a point read.
        self.assertFalse(any("WHERE t.id=" in sql for sql in queries), queries)
        with self.assertRaises(ValueError):
            tools.implementation(self.db, "maker", ids[4], 1)

    def test_private_tool_belongs_to_the_active_worker(self):
        from studio import agent_session_skills as skills
        from studio.agent import Agent

        agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Lee", actor="maker")
        proposal = dict(copy_tool(), tests=[dict(input="tag", output="tag")])
        tool = agent.author(proposal, objective="Practice")
        key, version = tool["id"], tool["version"]
        with patch.object(wasm, "run", side_effect=AssertionError("Implicit tool execution")):
            with agent.store(write=True) as db:
                item, = skills.snapshot(db, "maker")
                self.assertEqual((item["id"], item["version"]), (key, version))
                self.assertEqual(skills.snapshot(db, "peer"), [])
                _, checked = tools.author_batches(db, "maker", "echo", CONTRACT, NOW)
                self.assertEqual(checked, (key, version, CONTRACT, proposal["tests"]))
                self.assertEqual(tools.export_state(db, "maker")["author"], "maker")
                with self.assertRaisesRegex(ValueError, "current local identity"):
                    tools.execute(db, "peer", key, version, "tag", **self.request("use"))
                with self.assertRaisesRegex(ValueError, "current local identity"):
                    tools.export_state(db, "peer")
                with self.assertRaisesRegex(ValueError, "current local identity"):
                    tools.author_batches(db, "peer", "echo", CONTRACT, NOW)
            agent.pause()
            with agent.store() as db:
                self.assertEqual(skills.snapshot(db, "maker"), [])
            agent.resume()
        with agent.store(write=True) as db:
            self.assertTrue(skills.current(db, "maker", [item]))
            result = tools.execute(db, "maker", key, version, "fresh", **self.request("use"))
            self.assertEqual(result["value"], "fresh")

    def test_complete_contract_author_tests_and_different_runtime_output(self):
        key, version = self.candidate()
        artifact = tools.publish(self.db, "maker", key, version)
        program = artifact["manifest"]
        self.assertEqual(artifact["digest"], wasm.digest(program))
        marker = "probe" + wasm.digest(TRAIN)[:8]
        variation = dict(input=TRAIN[0]["input"].replace(TRAIN[0]["output"], marker, 1), output=marker)
        self.assertEqual(program["tests"], [*TRAIN, variation])
        self.assertEqual(program["limits"], wasm.LIMITS)
        self.assertEqual(program["capabilities"], [])
        self.assertEqual(program["dependencies"], [])
        self.assertEqual(program["abi"], wasm.ABI)
        self.assertEqual(program["runtime"], "wasmtime==" + wasm.ENGINE)
        self.assertEqual(program["contract"], CONTRACT)
        other = [dict(t, input=t["input"].replace("first", "other")) for t in TRAIN]
        self.assertNotEqual(agent_synthesis.proposal("fixture", other)["source"], program["source"])
        self.assertFalse(tools.discover(self.db, "peer"))
        with self.assertRaises(ValueError):
            tools.publish(self.db, "peer", key, version)

    def test_variation_probe_changes_slices_not_equal_literal_captions(self):
        from studio.agent import Agent
        root = Path(self.enterContext(TemporaryDirectory()))
        agent = Agent.create(root / "worker", "Builder")
        for name, template in (("status label", "Ready: {}"), ("repeated status", "Ready: {} / {}")):
            with self.subTest(name=name):
                examples = [dict(input=f"status=[{word}]", output=template.format(word, word))
                            for word in ("Ready", "Done")]
                objective = "Format a status with a fixed caption."
                receipt = agent.synthesize(name, examples, objective=objective)
                self.assertTrue(receipt["ok"], receipt)
                self.assertEqual(receipt["passed"], 3)
                self.assertEqual(agent.synthesize(name, examples, objective=objective), receipt)
                with agent.store(write=True) as db:
                    artifact = tools.publish(db, agent.actor, receipt["id"], receipt["version"])["manifest"]
                    marker = agent_synthesis._probe(examples)
                    self.assertEqual(artifact["tests"], [*examples,
                        dict(input=f"status=[{marker}]", output=template.format(marker, marker))])
                    result = tools.execute(db, agent.actor, receipt["id"], receipt["version"],
                                           "status=[Pending]", **self.request("use:" + name))
                    self.assertEqual(result["value"], template.format("Pending", "Pending"))

    def test_matching_fragment_of_neighbor_is_not_a_delimiter(self):
        inputs = [{"input": "e{E001aa}mk[zk_011]", "output": "zk_011|E001aa"},
                  {"input": "e{E108aa}mk[zk_122]", "output": "zk_122|E108aa"}]
        current = tools.synthesize(self.db, "maker", "parts", inputs, **self.request("parts"))
        self.assertTrue(current["ok"], current)
        result = tools.execute(self.db, "maker", current["id"], 1, "e{E555bb}mk[random]",
                               **self.request("changed"))
        self.assertEqual(result["value"], "random|E555bb")

    def test_learn_reordered_fields_without_known_output_separator_or_tags(self):
        examples = [{"input": "xx Э?7B|a anchor<left>a", "output": "left :: 7B"},
                    {"input": "xy Э?18|b anchor<right>b", "output": "right :: 18"}]
        item = tools.synthesize(self.db, "maker", "labels", examples, **self.request("induce"))
        self.assertTrue(item["ok"])
        got = tools.execute(self.db, "maker", item["id"], 1, "zz Э?33|c anchor<south>c",
                            **self.request("south"))
        self.assertEqual(got["value"], "south :: 33")

    def test_no_self_approval_duplicate_training_or_repeat_validation(self):
        key, v = self.candidate()
        with self.assertRaises(ValueError):
            tools.submit(self.db, "maker", key, v, reviewer="maker", now=NOW)
        tools.submit(self.db, "maker", key, v, reviewer="checker", now=NOW)
        for actor, cases in (("maker", BLIND), ("unassigned", BLIND), ("checker", [BLIND[0]]),
                             ("checker", TRAIN), ("checker", [BLIND[0], BLIND[0]])):
            with self.assertRaises(ValueError):
                tools.evaluate(self.db, actor, key, v, cases, **self.request("refused"))
        with self.assertRaises(ValueError):
            tools.approve(self.db, "checker", key, v, now=NOW, reason="No test yet.")
        result = tools.evaluate(self.db, "checker", key, v, BLIND, **self.request("actual"))
        self.assertEqual(result, tools.evaluate(self.db, "checker", key, v, BLIND, **self.request("actual")))
        self.assertEqual(tools.discover(self.db, "peer"), [])
        with self.assertRaises(ValueError):
            tools.approve(self.db, "maker", key, v, now=NOW, reason="Self approval.")
        with self.assertRaises(ValueError):
            tools.evaluate(self.db, "checker", key, v, BLIND, **self.request("rerun"))
        self.assertNotIn("gamma", json.dumps(tools.versions(self.db, "maker")))
        self.assertNotIn("gamma", json.dumps(tools.export_state(self.db, "maker")))


    def test_artifact_identity_idempotency_and_unknown_cost(self):
        key, v = self.approved()
        with patch.object(wasm, "run", wraps=wasm.run) as sandbox:
            self.assertEqual(self.candidate(), (key, v))
            call = ("reader", key, v, "run first{9 tablets}.")
            result = tools.execute(self.db, *call, **self.request("run"))
            self.assertEqual(result, tools.execute(self.db, *call, **self.request("run")))
            with self.assertRaises(ValueError):
                tools.execute(self.db, "reader", key, v, "first{old}", **self.request("run"))
            self.assertEqual(sandbox.call_count, 1)
        self.assertEqual(result["value"], "9 tablets")
        self.assertEqual(tools.result(self.db, "reader", result["usage_ref"]), result)
        with self.assertRaises(ValueError):
            tools.result(self.db, "maker", result["usage_ref"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_cost_receipts").fetchone()[0], 0)
        tools.withdraw(self.db, "checker", key, v, now=NOW+1, reason="Evidence withdrawn.")
        self.assertEqual(tools.discover(self.db, "reader"), [])
        with self.assertRaises(ValueError):
            tools.execute(self.db, *call, **self.request("run"))
        with self.assertRaises(ValueError):
            tools.result(self.db, "reader", result["usage_ref"])

    def test_rejected_revision_preserves_baseline_and_failed_evidence(self):
        key, v1 = self.approved()
        revised = [dict(t, input="static:"+t["input"].replace("one|", "").replace("two!", "")) for t in TRAIN]
        _, v2 = self.candidate("new", revised)
        tools.submit(self.db, "maker", key, v2, reviewer="checker", now=NOW)
        cases = [dict(t, input="live:"+t["input"]) for t in BLIND]
        rejected = tools.evaluate(self.db, "checker", key, v2, cases, **self.request("negative"))
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["baseline"]["passed"], 2)
        self.assertEqual(rejected["baseline"]["suite_sha256"], rejected["suite_sha256"])
        self.assertGreater(rejected["elapsed_ns"], 0)
        with self.assertRaises(ValueError):
            tools.approve(self.db, "checker", key, v2, now=NOW, reason="Failed tests.")
        self.assertEqual(tools.discover(self.db, "reader")[0]["version"], v1)
        card = tools.versions(self.db, "maker")[0]
        self.assertEqual(card["state"], "rejected")
        self.assertEqual(card["evaluation"]["baseline"]["passed"], 2)
        self.assertTrue(card["evaluation"]["error"])
        self.assertEqual(card["evaluation"]["regression"]["passed"], 0)
        self.assertEqual(sorted(r[0] for r in self.db.execute("""SELECT phase FROM agent_tool_runs
            JOIN org_cost_usage ON ref=usage_ref WHERE state='failed'""")), ["regression", "review"])

    def test_rollback_uses_only_approved_unwithdrawn_parent(self):
        key, v1 = self.approved()
        _, v2 = self.approved("two")
        _, v3 = self.approved("three")
        self.assertEqual(tools.discover(self.db, "reader")[0]["version"], v3)
        with self.assertRaises(ValueError):
            tools.rollback(self.db, "reader", key, v3, now=NOW, reason="Roll back.")
        tools.withdraw(self.db, "checker", key, v2, now=NOW, reason="One case invalid.")
        self.assertEqual(tools.rollback(self.db, "maker", key, v3, now=NOW, reason="Slow."), v1)
        self.assertEqual(tools.discover(self.db, "reader")[0]["version"], v1)
        self.assertEqual(tools.rollback(self.db, "checker", key, v1, now=NOW, reason="Stop."), 0)
        self.assertEqual(tools.discover(self.db, "reader"), [])

    def test_private_backup_and_selected_transfer_cannot_import_authority(self):
        key, v = self.approved()
        bundle = tools.export_state(self.db, "maker")
        backup = self.enterContext(closing(sqlite3.connect(":memory:")))
        backup.row_factory = sqlite3.Row
        tools.restore_state(backup, "maker", bundle)
        self.assertEqual(tools.discover(backup, "maker")[0]["id"], key)
        self.assertEqual(tools.discover(backup, "reader"), [])
        self.assertEqual(tools.discover(backup, "maker", shared_only=True), [])
        self.assertEqual(tools.execute(backup, "maker", key, v, "first{ok}", **self.request("local"))["value"], "ok")
        self.assertEqual(backup.execute("SELECT count(*) FROM agent_tool_decisions").fetchone()[0], 0)
        with self.assertRaises(ValueError):
            tools.restore_state(backup, "peer", bundle)
        data = tools.publish(self.db, "maker", key, v)
        handoff = tools.import_candidate(backup, "recipient", data, **self.request("transfer"))
        self.assertTrue(handoff["ok"])
        self.assertNotEqual(handoff["id"], key)
        self.assertEqual(handoff["digest"], data["digest"])
        self.assertEqual(tools.discover(backup, "reader"), [])
        bad = copy.deepcopy(data)
        bad["manifest"]["source"] += " "
        with self.assertRaises(ValueError):
            tools.import_candidate(backup, "recipient", bad, **self.request("modified"))

    def test_unowned_execution_or_missing_evidence_cannot_be_shared(self):
        key, v = self.approved()
        self.db.execute("DELETE FROM agent_tool_runs WHERE phase='review'")
        self.assertFalse(tools.discover(self.db, "reader"))
        with self.assertRaises(ValueError):
            tools.execute(self.db, "reader", key, v, "first{A}", **self.request("denied"))
        self.db.execute("UPDATE agent_tool_versions SET manifest='{}'")
        self.assertFalse(tools.discover(self.db, "maker"))
        with self.assertRaises(ValueError):
            tools.execute(self.db, "maker", key, v, "first{B}", **self.request("damaged"))

    def test_reject_extra_rights_and_hold_malformed_isolation(self):
        for altered in (dict(capabilities=["http"]), dict(dependencies=["network"]),
                        dict(limits={"memory_bytes": -1}), dict(reviewer="maker")):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                tools.author(self.db, "maker", dict(copy_tool(), **altered), **self.request("invalid"))
        failed = tools.author(self.db, "maker", copy_tool(), **self.request("negative"))
        self.assertFalse(failed["ok"])
        self.assertEqual(tools.discover(self.db, "maker"), [])
        self.assertEqual(tools.versions(self.db, "maker")[0]["state"], "failed")
        corrected = dict(copy_tool(), tests=[dict(input="first", output="first")])
        record = tools.author(self.db, "maker", corrected, **self.request("revised"))
        self.assertEqual(record["version"], 2)
        self.assertTrue(record["ok"])
        with self.assertRaises(ValueError):
            tools.submit(self.db, "maker", record["id"], 1, reviewer="checker", now=NOW)

    def test_restore_replays_only_own_private_attempts_without_running_again(self):
        key, v = self.candidate()
        run = tools.execute(self.db, "maker", key, v, "first{left}", **self.request("execute"))
        backup = self.enterContext(closing(sqlite3.connect(":memory:")))
        backup.row_factory = sqlite3.Row
        bundle = tools.export_state(self.db, "maker")
        with patch.object(wasm, "run", side_effect=AssertionError("Duplicate execution")):
            tools.restore_state(backup, "maker", bundle)
            result = tools.synthesize(backup, "maker", "fixture", TRAIN, **self.request("create"))
            self.assertEqual((result["id"], result["version"]), (key, v))
            self.assertEqual(run, tools.execute(backup, "maker", key, v, "first{left}", **self.request("execute")))
        self.assertEqual(len(tools.versions(backup, "maker")), 1)
