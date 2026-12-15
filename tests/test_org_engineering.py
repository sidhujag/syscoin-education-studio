"""All repositories, plans and cases are disposable synthetic fixtures."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_cases, org_engineering as eng, org_store


NOW = 1_800_000_000
PROGRAM = """import os
from pathlib import Path
assert not Path('.git').exists()
assert not Path('untracked.txt').exists()
assert 'TEST_PRIVATE' not in os.environ
print('synthetic output stays outside the case')
raise SystemExit(RESULT)
"""


class Workspace(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.enterContext(patch.dict(os.environ, {"TEST_PRIVATE":"example", "HOME":str(self.root)}, clear=True))
        self.enterContext(patch("time.time", return_value=NOW))
        self.repo = self.root/"example repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.base = self.commit(3)
        self.head = self.commit(0)
        (self.repo/"untracked.txt").write_text("Unrelated work")
        (self.repo/"example.py").write_text("Uncommitted owner's edit")
        self.db = self.root/"temporary #1.sqlite"
        org_store.init(self.db,NOW)
        self.conn = self.enterContext(closing(sqlite3.connect(self.db)))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(org_cases.SCHEMA+eng.SCHEMA)
        with self.conn:
            for number in (1,2):
                org_cases.act(self.conn,NOW,dict(action="case_create",lead_id="engineering",title="SDK example",
                    url=f"https://github.com/syscoin/example/issues/{number}",approved=True,
                    due_at=NOW+86400, criteria="Quickstart works", call_budget=2, next_action="Run the example"))
        self.plan = self.root/"owner.json"
        self.commands = dict(reproduce=["python3","example.py"], expected_failure=3,
             build=["python3","-m","compileall","-q","."], focused=["python3","example.py"],
             full=["python3","example.py"])
        self.plan.write_text(json.dumps(self.commands))
        self.artifacts = self.root/"evidence"

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                             "-c","core.hooksPath="+os.devnull, *args], cwd=self.repo, env=eng._environment(),
                             check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip().decode()

    def commit(self, result):
        (self.repo/"example.py").write_text(PROGRAM.replace("RESULT",str(result)))
        self.git("add","example.py")
        self.git("commit","-qm","Fixture version")
        return self.git("rev-parse","HEAD")

    def cli(self, command, receipt=None, *, rc=0, case=1, **fields):
        args = ["--db",str(self.db),"--case",str(case),command]
        if command not in ("status","inspect"):
            fields.setdefault("repo",self.repo)
        if receipt:
            fields.setdefault("receipt",receipt["id"])
        if command in ("prepare","check"):
            fields.setdefault("artifacts",self.artifacts)
        if command=="prepare":
            fields = dict({"base":self.base,"head":self.head,"plan":self.plan},**fields)
        if command=="check":
            fields.setdefault("plan_sha256",receipt["plan_sha256"])
            fields.setdefault("patch_sha256",receipt["patch_sha256"])
        for name, value in fields.items():
            args.extend(["--"+name.replace("_","-"),str(value)])
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = eng.main(args)
        if rc is None:
            # The reproduction can fail without interrupting the plan. Every
            # head step must still pass in the complete-plan helper.
            self.assertIn(code, (0, 1), err.getvalue())
            result = json.loads(out.getvalue())
            for key in eng._LOCAL[1:]:
                self.assertEqual(result[key],"passed")
            self.assertEqual(result["reproduction"], "failed" if code else "passed")
        else:
            self.assertEqual(code,rc,err.getvalue()+out.getvalue())
        for hidden in ("Unrelated work","python3","example.py","synthetic output",str(self.root)):
            self.assertNotIn(hidden,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def check(self):
        return self.cli("check", self.cli("prepare"),rc=None)

    def record(self, receipt, kind, status, *, rc=0, report=None, **extra):
        fact = self.root/"fact.json"
        proof = self.root/"proof.json"
        if report is None and kind=="ci":
            report = dict(head_sha=self.head, status="queued" if status=="pending" else "completed",
                          conclusion={"passed":"success","failed":"failure","pending":None}[status])
        proof.write_text(json.dumps(report or {"kind":kind,"observed":status,"commit":self.head}))
        row = dict(kind=kind, status=status, head=self.head, at=NOW-60,
                   evidence_sha256=sha256(proof.read_bytes()).hexdigest())
        fact.write_text(json.dumps({**row, **extra}))
        return self.cli("record",receipt,rc=rc,fact=fact,proof=proof)

    def test_cli_checks_both_pins_and_preserves_checkout(self):
        prepared = self.cli("prepare")
        self.assertEqual(prepared["patch_review"],"pending")
        diff = (self.artifacts/"change.patch").read_bytes()
        self.assertEqual(sha256(diff).hexdigest(),prepared["patch_sha256"])
        self.assertIn(b"+raise SystemExit(0)", diff)
        result = self.cli("check",prepared)
        self.assertEqual((result["base"],result["head"],result["patch_review"]),(self.base,self.head,"approved"))
        self.assertTrue(result["current"])
        self.assertEqual(result["phase"],"tested")
        for name in eng._LOCAL:
            self.assertEqual(result[name],"passed")
        for name in eng._FACTS:
            self.assertEqual(result[name],"unknown")
        self.assertEqual((self.repo/"example.py").read_text(),"Uncommitted owner's edit")
        self.assertEqual((self.repo/"untracked.txt").read_text(),"Unrelated work")
        row = self.conn.execute("SELECT evidence FROM org_engineering_receipts WHERE id=?",(result["id"],)).fetchone()
        steps = json.loads(row[0])
        for name in eng._LOCAL:
            self.assertEqual(steps[name]["commit"], self.base if name=="reproduction" else self.head)
            self.assertEqual(steps[name]["log_sha256"],sha256((self.artifacts/(name+".log")).read_bytes()).hexdigest())
        self.assertEqual(steps["reproduction"]["exit"],3)
        with patch.object(eng, "_git", side_effect=AssertionError("Unexpected Git read")):
            self.assertEqual(self.cli("status"),result)
            self.assertEqual(self.cli("inspect",result)["recorded_evidence"],steps)
            self.cli("inspect",result,case=2,rc=2)
            self.assertEqual(eng.summary(self.conn, 1), result)
            self.assertIsNone(eng.summary(self.conn, 2))
            board = org_cases.board(self.conn,NOW)
            self.assertEqual(board["cases"][0]["engineering"],result)
            self.assertIsNone(board["cases"][1]["engineering"])
        self.cli("check",prepared,rc=2)
        self.assertEqual(self.cli("status"),result)

    def test_reject_unpinned_revision_wrong_checkout_changed_plan_or_patch_before_execution(self):
        self.cli("prepare",base="HEAD~1",rc=2)
        self.cli("prepare",head=self.head[:12],rc=2)
        self.cli("prepare",base=self.head,rc=2)
        self.cli("prepare",artifacts=self.repo/"new",rc=2)
        self.cli("prepare",case=999,rc=2)
        prepared = self.cli("prepare")
        with patch.object(eng, "_step", side_effect=AssertionError("Unexpected test")):
            self.cli("check",prepared,case=2,rc=2)
            self.cli("check",prepared,repo=self.root,rc=2)
            self.cli("check",prepared,patch_sha256="d"*64,rc=2)
            self.cli("check",prepared,plan_sha256="d"*64,rc=2)
            (self.artifacts/"plan.json").write_text("{}")
            self.cli("check",prepared,rc=2)
            (self.artifacts/"plan.json").write_bytes(self.plan.read_bytes())
            (self.artifacts/"change.patch").write_text("wrong patch")
            self.cli("check",prepared,rc=2)
        self.assertEqual(self.cli("status"),prepared)

    def test_head_change_invalidates_review_and_all_facts_until_new_approval(self):
        result = self.record(self.check(),"ci","passed")
        self.head = self.commit(4)
        self.cli("refresh",result,rc=2)
        stale = self.cli("status")
        self.assertFalse(stale["current"])
        self.assertEqual(stale["phase"],"stale")
        self.assertEqual(stale["ci"],"unknown")
        self.assertEqual(stale["patch_review"],"pending")
        saved = self.cli("inspect",result)
        self.assertFalse(saved["current"])
        self.assertEqual(saved["ci"],"unknown")
        self.assertEqual(saved["recorded_evidence"]["ci"]["status"],"passed")
        self.record(stale,"review","approved",rc=2)
        new = self.cli("prepare",artifacts=self.root/"fresh")
        self.assertEqual(new["head"], self.head)
        self.assertNotEqual(new["patch_sha256"],result["patch_sha256"])
        self.assertEqual(new["patch_review"],"pending")
        self.assertEqual(new["ci"],"unknown")

    def test_head_changes_mid_command_stop_later_steps(self):
        prepared = self.cli("prepare")
        actual = eng._step
        def move(*args):
            row = actual(*args)
            self.commit(5)
            return row
        with patch.object(eng,"_step",side_effect=move) as steps:
            self.cli("check",prepared,rc=2)
        self.assertEqual(steps.call_count,1)
        self.assertEqual(self.cli("status")["phase"],"stale")

    def test_owner_facts_are_distinct_and_release_requires_exact_tag_ancestry(self):
        tested = self.check()
        self.record(tested,"ci","passed",head=self.base,rc=2)
        self.record(tested,"ci","passed",at=NOW+10,rc=2)
        self.record(tested,"ci","passed",evidence_sha256="missing",rc=2)
        self.record(tested,"ci","passed",evidence_sha256="f"*64,rc=2)
        self.record(tested,"ci","passed",rc=2,
                    report=dict(head_sha=self.base,status="completed",conclusion="success"))
        self.record(tested,"ci","passed",rc=2,
                    report=dict(head_sha=self.head,status="completed",conclusion="failure"))
        self.record(tested,"ci","passed",rc=2,
                    report=dict(head_sha=self.head,status="queued",conclusion=None))
        draft = self.record(tested,"draft_pr","draft")
        ci = self.record(draft,"ci","passed")
        self.record(ci,"ci","failed",at=NOW-100,rc=2)
        self.record(draft,"review","approved",rc=2)
        review = self.record(ci,"review","approved")
        self.assertEqual(review["merge"],"unknown")
        merge = self.record(review,"merge","merged",commit=self.head)
        self.assertEqual(merge["release"],"unknown")
        self.git("tag","v0",self.base)
        self.git("tag","v1",self.head)
        self.record(merge,"release","included",tag="v0",commit=self.base,rc=2)
        self.record(merge,"release","included",tag="v0",commit=self.head,rc=2)
        release = self.record(merge,"release","included",tag="v1",commit=self.head)
        self.assertEqual(release["release"],"included")
        self.assertEqual(release["deployment"],"unknown")
        deployed = self.record(release,"deployment","deployed",commit=self.head)
        for key, status in dict(ci="passed",review="approved",draft_pr="draft",merge="merged",
                                release="included",deployment="deployed").items():
            self.assertEqual(deployed[key],status)
        rollback = self.record(deployed,"deployment","rolled_back",at=NOW,commit=self.base)
        self.assertEqual(rollback["deployment"],"rolled_back")
        self.assertEqual(rollback["release"],"included")

    def test_case_changes_and_lead_changes_have_separate_effects(self):
        prepared = self.cli("prepare")
        with self.conn:
            self.conn.execute("UPDATE org_cases SET revision=revision+1 WHERE id=1")
        self.assertFalse(self.cli("status")["current"])
        self.cli("check",prepared,rc=2)
        fresh = self.cli("refresh",prepared)
        self.assertTrue(fresh["current"])
        with self.conn:
            self.conn.execute("UPDATE org_cases SET lead_id='operations', revision=revision+1 WHERE id=1")
        self.cli("refresh",fresh,rc=2)
        with self.conn:
            self.conn.execute("UPDATE org_cases SET status='answered', revision=revision+1 WHERE id=1")
        self.cli("prepare",artifacts=self.root/"closed",rc=2)

    def test_release_refresh_checks_tag_and_retains_other_independent_facts(self):
        original = self.record(self.check(),"ci","pending",at=NOW-3600)
        self.git("tag","version-1",self.head)
        included = self.record(original,"release","included",tag="version-1",commit=self.head)
        with patch("time.time",return_value=NOW+3600):
            fresh = self.cli("refresh",included)
        self.assertEqual(fresh["at"],NOW+3600)
        self.assertEqual(fresh["observed_at"],{"ci":NOW-3600,"release":NOW-60})
        self.git("tag","-f","version-1",self.base)
        changed = self.cli("refresh",fresh)
        self.assertTrue(changed["current"])
        self.assertEqual((changed["release"],changed["full"],changed["ci"]),("unknown","passed","pending"))
        self.assertEqual(changed["observed_at"],{"ci":NOW-3600})
        self.assertEqual(self.cli("inspect",included)["recorded_evidence"]["release"]["status"],"included")
        self.git("tag","-f","version-1",self.head)
        self.record(changed,"release","included",tag="version-1",commit=self.head,rc=2)
        restored = self.record(changed,"release","included",tag="version-1",commit=self.head,at=NOW-1)
        self.git("tag","-d","version-1")
        observed = self.record(restored,"review","approved")
        self.assertEqual(observed["release"],"unknown")
        self.assertEqual(observed["review"],"approved")

    def test_delayed_ci_after_retesting_same_head_cannot_replace_a_newer_failure(self):
        failed = self.record(self.check(),"ci","failed",at=NOW-10)
        self.artifacts = self.root/"again"
        latest = self.check()
        self.assertEqual(latest["head"],failed["head"])
        self.assertEqual(latest["ci"],"unknown")
        for old in (NOW-500,NOW-10):
            self.record(latest,"ci","passed",at=old,rc=2)
        self.assertEqual(self.cli("status"),latest)
        self.record(latest,"ci","pending",at=NOW-8,rc=2,
                    report=dict(head_sha=self.head,status="completed",conclusion="failure"))
        passed = self.record(latest,"ci","passed",at=NOW-1)
        self.assertEqual((passed["ci"],passed["observed_at"]["ci"]),("passed",NOW-1))

    def test_missing_base_script_is_not_a_reproduced_failure_even_for_exit_two(self):
        (self.repo/"new.py").write_text('print("head only")\n')
        self.git("add","new.py")
        self.git("commit","-qm","New test")
        self.head = self.git("rev-parse","HEAD")
        self.plan.write_text(json.dumps(dict(self.commands,reproduce=["python3","-I","--","new.py"],
                                             expected_failure=2)))
        with patch.object(eng, "_step", side_effect=AssertionError("Missing script should not run")):
            self.cli("check",self.cli("prepare"),rc=2)
        invalid = self.cli("status")
        self.assertEqual((invalid["phase"],invalid["reproduction"]),("interrupted","unknown"))

    def add_unittest(self, method, value):
        (self.repo/"test_amount.py").write_text(
            f"import unittest\nclass Amount(unittest.TestCase):\n"
            f"    def {method}(self): self.assertEqual({value}, 1)\n")
        self.git("add","test_amount.py")
        self.git("commit","-qm","Synthetic amount test")
        return self.git("rev-parse","HEAD")

    def unittest_plan(self, selector):
        self.head = self.add_unittest("test_decimal",1)
        self.plan.write_text(json.dumps(dict(self.commands,expected_failure=1,
            reproduce=["python3","-B","-m","unittest",selector])))

    def test_missing_unittest_module_and_selector_are_logged_as_failed(self):
        for mode in ("module","selector"):
            with self.subTest(mode=mode):
                if mode=="selector":
                    self.base = self.add_unittest("test_other",0)
                self.artifacts = self.root/mode
                self.unittest_plan("test_amount.Amount.test_decimal")
                receipt = self.cli("check",self.cli("prepare"),rc=1)
                self.assertEqual((receipt["phase"],receipt["reproduction"],receipt["repeat"]),
                                 ("tested","failed","passed"))
                log = (self.artifacts/"reproduction.log").read_bytes()
                self.assertIn(b"ModuleNotFoundError" if mode=="module" else b"AttributeError",log)
                proof = self.cli("inspect",receipt)["recorded_evidence"]["reproduction"]
                self.assertEqual((proof["exit"],proof["log_sha256"]),(1,sha256(log).hexdigest()))

    def test_real_unittest_failure_and_fixed_head_are_valid(self):
        self.base = self.add_unittest("test_decimal",0)
        self.unittest_plan("test_amount.Amount.test_decimal")
        result = self.cli("check",self.cli("prepare"))
        self.assertEqual((result["reproduction"],result["repeat"]),("passed","passed"))
        self.assertIn("AssertionError",(self.artifacts/"reproduction.log").read_text())

    def test_unittest_zero_tests_fails_even_when_exit_matches(self):
        # Python versions differ on the exit code for an empty suite.
        argv = [sys.executable,"-m","unittest","discover","-p","unmatched_*.py"]
        observed = eng._step(self.repo,argv,0,self.root/"first.log")
        result = eng._step(self.repo,argv,observed["exit"],self.root/"second.log")
        self.assertIn("Ran 0 tests",(self.root/"second.log").read_text())
        self.assertEqual(result["status"],"failed")

    def test_failed_build_and_non_reproduction_never_count_as_success(self):
        self.plan.write_text(json.dumps(dict(self.commands,expected_failure=2,build=["python3","missing.py"])))
        result = self.cli("check",self.cli("prepare"),rc=1)
        self.assertEqual((result["reproduction"],result["build"]),("failed","failed"))
        self.assertEqual((result["repeat"],result["full"],result["focused"]),("unknown",)*3)
        self.assertEqual(result["ci"],"unknown")

    def test_reject_incomplete_export_and_keep_success_receipt_unavailable(self):
        (self.repo/".gitattributes").write_text("example.py export-ignore\n")
        self.git("add",".gitattributes")
        self.git("commit","-qm","Ignore example")
        self.head = self.git("rev-parse","HEAD")
        prepared = self.cli("prepare")
        self.cli("check",prepared,rc=2)
        result = self.cli("status")
        self.assertEqual(result["phase"],"interrupted")
        self.assertEqual(result["full"],"unknown")
        self.cli("refresh",result,rc=2)
        self.cli("check",prepared,rc=2)

    def test_reject_transformed_export_before_any_head_command(self):
        (self.repo/".gitattributes").write_text("version.txt export-subst\n")
        (self.repo/"version.txt").write_text("$Format:%H$\n")
        self.git("add",".gitattributes","version.txt")
        self.git("commit","-qm","Export a substituted version")
        self.head = self.git("rev-parse","HEAD")
        self.cli("check",self.cli("prepare"),rc=2)
        self.assertEqual(self.cli("status")["phase"],"interrupted")
        self.assertTrue((self.artifacts/"reproduction.log").exists())
        self.assertFalse((self.artifacts/"build.log").exists())

    def test_changed_input_during_build_never_produces_passed_receipt(self):
        self.plan.write_text(json.dumps(dict(self.commands,build=["python3","-c",
            "from pathlib import Path; Path('example.py').write_text('changed fixture')"])))
        self.cli("check",self.cli("prepare"),rc=2)
        self.assertEqual(self.cli("status")["phase"],"interrupted")
        self.assertFalse((self.artifacts/"focused.log").exists())
        self.assertEqual((self.repo/"example.py").read_text(),"Uncommitted owner's edit")

    def test_lead_retirement_while_running_prevents_more_steps(self):
        owner = self.cli("prepare")
        actual = eng._step
        def retire(*args):
            row = actual(*args)
            with self.conn:
                self.conn.execute("UPDATE org_members SET active=0, retired_at=? WHERE id='engineering'",(NOW,))
            return row
        with patch.object(eng,"_step",side_effect=retire) as calls:
            self.cli("check",owner,rc=2)
        self.assertEqual(calls.call_count,1)
        self.assertFalse(self.cli("status")["current"])
        self.assertEqual(self.cli("status")["full"],"unknown")

    def test_two_approvals_spend_one_receipt_once(self):
        selected = self.cli("prepare")
        args = ["--db",str(self.db),"--case","1","check","--artifacts",str(self.artifacts),
                "--repo",str(self.repo),"--receipt",str(selected["id"]),
                "--plan-sha256",selected["plan_sha256"],"--patch-sha256",selected["patch_sha256"]]
        def approve(_):
            try:
                return eng.run(eng._parser().parse_args(args))["phase"]
            except eng.Refused:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(approve,range(2)),["tested","conflict"])
        phases = [r[0] for r in self.conn.execute("SELECT phase FROM org_engineering_receipts ORDER BY id")]
        self.assertEqual(phases,["prepared","checking","tested"])

    def test_current_case_snapshot_changes_with_engineering_receipt_only(self):
        owner = self.cli("prepare")
        context = {}
        org_cases.attach(self.conn,{"id":"engineering"},NOW,context)
        self.assertTrue(org_cases.current(self.conn,context))
        self.cli("check",owner)
        self.assertFalse(org_cases.current(self.conn,context))
        fresh = {}
        org_cases.attach(self.conn,{"id":"engineering"},NOW,fresh)
        self.assertTrue(org_cases.current(self.conn,fresh))
        self.assertEqual(fresh["daily_cases"][0]["engineering"]["focused"],"passed")
        for text in ("example.py", "synthetic output", str(self.root), "owner.json", "TEST_PRIVATE"):
            self.assertNotIn(text,json.dumps(fresh))

    def test_timeout_has_distinct_outcome_and_empty_log_digest(self):
        with patch.object(eng,"_TIMEOUT",0.05):
            actual = eng._step(self.root,[sys.executable,"-c","import time; time.sleep(10)"],
                               0,self.root/"test-timeout.log")
        self.assertEqual(actual,dict(status="timeout",exit=None,log_sha256=sha256(b"").hexdigest()))

    def test_empty_and_malformed_receipts_do_not_expose_private_material(self):
        self.assertIsNone(self.cli("status"))
        self.assertIsNone(eng.summary(self.conn,True))
        self.cli("prepare")
        with self.conn:
            self.conn.execute("UPDATE org_engineering_receipts SET phase='tested',evidence='not json'")
        self.assertIsNone(self.cli("status"))
        with self.conn:
            wrong = dict(focused={"status":"passed","commit":self.base,"log_sha256":"b"*64,"expected":0,"exit":0},
                         ci={"status":"passed"})
            self.conn.execute("UPDATE org_engineering_receipts SET evidence=?",(json.dumps(wrong),))
        self.assertEqual(self.cli("status")["focused"],"unknown")
        self.assertEqual(self.cli("status")["ci"],"unknown")
        with self.conn:
            self.conn.execute("UPDATE org_engineering_receipts SET evidence='{}',at='private metadata'")
        self.assertIsNone(self.cli("status"))
