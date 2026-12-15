"""All repositories, plans and cases are disposable synthetic fixtures."""

from contextlib import closing, redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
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
        self.assertEqual(code,rc,err.getvalue()+out.getvalue())
        for hidden in ("Unrelated work","python3","example.py","synthetic output",str(self.root)):
            self.assertNotIn(hidden,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def check(self):
        return self.cli("check", self.cli("prepare"))

    def record(self, receipt, kind, status, *, rc=0, **extra):
        fact = self.root/"fact.json"
        proof = self.root/"proof.json"
        proof.write_text(json.dumps({"kind":kind,"observed":status,"commit":self.head}))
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
