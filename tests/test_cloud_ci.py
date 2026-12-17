"""Disposable fixture repositories only. No Vercel credentials or remote requests."""
import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from studio import cloud_ci as ci, org_engineering as eng

_CASE = """import os, unittest
from pathlib import Path
from example import answer

class Regression(unittest.TestCase):
    def test_fix(self):
        self.assertFalse(Path('.git').exists())
        self.assertFalse(Path('untracked').exists())
        self.assertNotIn('PRIVATE_EXAMPLE', os.environ)
        Path(os.environ['TMPDIR'], 'sentinel').touch(exist_ok=False)
        self.assertEqual(answer, 42)
"""


class SimulatedSandbox:
    """Only for trusted in-tree tests and fixtures. Never run submitted code here."""
    def __init__(self):
        self.SandboxClient = NS(create=lambda **kw:self)
        self.SandboxServiceOptions = NS
        self.NetworkPolicy = NS(deny_all=lambda: "deny-all")
        self.creations, self.uploads, self.commands, self.destroyed = [], [], [], []
        self.closed = 0
        self.policy = "deny-all"
        self.failure = None

    async def aclose(self):
        self.closed += 1

    @asynccontextmanager
    async def create_sandbox(self, **kw):
        self.creations.append(kw)
        key = str(len(self.creations))
        with TemporaryDirectory() as folder:
            async def upload(path, payload):
                self.uploads.append(path)
                (Path(folder) / path).write_bytes(payload)
                if self.failure == "write":
                    raise RuntimeError("PRIVATE_EXAMPLE")

            async def execute(command, args, **options):
                assert command == "python3" and args[:5] == ["-I","-B","-S","-u","-c"]
                assert options == dict(capture_output=True, kill_after=45)
                self.commands.append(args[-2])
                if self.failure == "hang":
                    await asyncio.sleep(60)
                if self.failure == "transport":
                    raise RuntimeError("PRIVATE_EXAMPLE")
                if self.failure == "no_receipt":
                    return NS(returncode=0, session_id=key, stdout=b'[1, "", ""]')
                if self.failure == "malformed":
                    return NS(returncode=0, session_id=key, stdout=b'Ran 2 tests OK')
                if self.failure == "stale":
                    return NS(returncode=0, session_id='old', stdout=b'[0,"5342",""]')
                # Use the same outer deadline as run_command. The supervised
                # process has its own 30-second ceiling, including under load.
                result = subprocess.run([sys.executable,*args], cwd=folder, env={},
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=options["kill_after"])
                return NS(returncode=result.returncode, session_id=key, stdout=result.stdout)

            session = NS(id=key,network_policy=NS(mode=self.policy),
                         fs=NS(write_bytes=upload),run_command=execute)
            try:
                yield NS(current_session=session)
            finally:
                self.destroyed.append(key)
                if self.failure == "cleanup":
                    raise RuntimeError("PRIVATE_EXAMPLE")


class TestCloudCI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.logs = self.root / "logs"
        self.sdk = SimulatedSandbox()
        self.enterContext(patch.object(ci, "_sdk", return_value=self.sdk))
        self.git("init", "-q", "--template=")
        (self.repo/"tests").mkdir()
        (self.repo/"example.py").write_text("answer = 41")
        self.base = self.commit()
        self.name = "tests/test_example.py"

    def git(self,*args):
        eng._git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args)

    def commit(self):
        self.git("add",".")
        self.git("commit","-qm","fixture")
        return eng._head(self.repo)

    def candidate(self, case=_CASE):
        (self.repo/self.name).write_text(case)
        (self.repo/"example.py").write_text("answer = 42")
        self.head = self.commit()

    def check(self, guard=lambda:None, commands=None):
        return ci.run(self.repo,self.base,self.head,[self.name],
                      [] if commands is None else commands,self.logs,guard)

    def test_function_readiness_is_an_offline_configuration_hint(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(ci,"_sdk",side_effect=AssertionError):
            self.assertFalse(ci.configured())
            os.environ.update(VERCEL_ENV='production',VERCEL_DEPLOYMENT_ID='dpl_fixture',
                              VERCEL_PROJECT_ID='prj_fixture')
            self.assertTrue(ci.configured())
            os.environ['VERCEL_PROJECT_ID']=' '
            self.assertFalse(ci.configured())
            os.environ['VERCEL_OIDC_TOKEN_FILE']='/etc/synthetic'
            self.assertTrue(ci.configured())
            os.environ['VERCEL_ENV']='preview'
            self.assertFalse(ci.configured())

    def test_studio_scope_runs_under_the_actual_isolated_python_limits(self):
        # The tiny checkout alone cannot exercise Studio's SQLite schema,
        # optional SDK imports or the platform-neutral verification fixture.
        base = Path(__file__).resolve().parents[1]
        src = self.root / "src"
        self.assertNotIn("tests/test_cloud_ci.py", ci.STUDIO_SCOPE)
        for pattern in ("studio/*.py", "tests/*.py", "sources/catalog.json", "sources/*.md"):
            for source in base.glob(pattern):
                self.assertFalse(source.is_symlink())
                target = src / source.relative_to(base)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
        name = "tests/test_regression_fixture.py"
        (src / name).write_text("import unittest\nclass Regression(unittest.TestCase):\n"
                                "    def test_fixture(self): self.assertTrue(__debug__)\n")
        code, log, receipt = ci._launch(self.root, "full", [name], [], lambda: None, studio=True)
        self.assertEqual(code, 0, log[-1600:])
        self.assertIsNotNone(receipt)
        for module in ci.STUDIO_SCOPE:
            self.assertIn(Path(module).stem.encode(), log)
        self.assertIn(b"test_regression_fixture", log)
        self.assertEqual(self.sdk.commands, ["full"])

    def test_five_fresh_denied_sandboxes_exact_evidence_and_pinned_sources(self):
        self.candidate()
        (self.repo/"example.py").write_text("raise AssertionError('uncommitted')")
        (self.repo/"untracked").touch()
        with patch.dict(os.environ, PRIVATE_EXAMPLE="fixture"):
            result = self.check()
        self.assertEqual(self.sdk.commands, list(eng._LOCAL))
        self.assertEqual(self.sdk.closed, 5)
        self.assertEqual(self.sdk.destroyed, list("12345"))
        self.assertEqual(len({row["name"] for row in self.sdk.creations}), 5)
        for config in self.sdk.creations:
            self.assertEqual(config, dict(name=config["name"],network_policy='deny-all',persistent=False,
                                          execution_time_limit=90,destroy=True))
        for job in eng._LOCAL:
            log = self.logs/(job+".log")
            code = int(job=="reproduction")
            self.assertEqual(result[job],dict(status='passed',exit=code,expected=code,
                             commit=self.base if code else self.head,log_sha256=sha256(log.read_bytes()).hexdigest()))
            self.assertEqual(log.stat().st_mode & 0o777,0o600)
        self.assertIn('AssertionError: 41 != 42',(self.logs/"reproduction.log").read_text())

    def test_import_error_and_skip_cannot_prove_reproduction(self):
        self.candidate(_CASE.replace("        self.assertEqual(answer, 42)",
                                     "        if answer==41: self.skipTest('not run')"))
        self.assertEqual(self.check()["reproduction"]["status"],"failed")
        self.logs = self.root/"second"
        self.candidate("import missing_fixture_module\n"+_CASE)
        evidence = self.check()
        self.assertEqual(evidence["reproduction"]["status"],"failed")
        self.assertEqual(evidence["full"]["status"],"failed")

    def test_no_paid_extra_commands_or_unknown_overlay(self):
        self.candidate()
        with self.assertRaises(eng.Refused):
            self.check(commands=[["python3","-m","unittest"]])
        self.name = "tests/test_absent.py"
        with self.assertRaises(eng.Refused):
            self.check()
        self.assertFalse(self.sdk.creations)

    def test_different_regressions_cannot_receive_a_matched_pass(self):
        self.candidate(_CASE + "\nif answer == 42:\n    Regression.test_extra = Regression.test_fix\n"
                       "    del Regression.test_fix\n")
        result = self.check()
        self.assertEqual(result["reproduction"]["status"], "passed")
        for phase in ("repeat", "focused", "full"):
            self.assertEqual((result[phase]["exit"], result[phase]["status"]), (0, "failed"))
            self.assertIn("tests changed", (self.logs/(phase+".log")).read_text())

    def test_isolation_must_be_confirmed_before_upload(self):
        self.candidate()
        self.sdk.policy = "allow-all"
        with self.assertRaises(eng.Refused):
            self.check()
        self.assertEqual(self.sdk.uploads,[])
        self.assertEqual(self.sdk.destroyed,["1"])

    def test_preexecution_stop_propagates_and_destroys(self):
        self.candidate()
        def guard():
            if self.sdk.uploads:
                raise RuntimeError("withdrawn")
        with self.assertRaisesRegex(RuntimeError,"withdrawn"):
            self.check(guard=guard)
        self.assertEqual(self.sdk.commands,[])
        self.assertEqual(self.sdk.destroyed,["1"])

    def test_no_fallback_or_receipt_on_infrastructure_failure(self):
        self.candidate()
        for reason in ("write","transport","no_receipt","stale","malformed","cleanup"):
            with self.subTest(reason=reason):
                self.sdk.failure=reason
                with self.assertRaisesRegex(eng.Refused,"unavailable") as failure:
                    self.check()
                self.assertNotIn("PRIVATE_EXAMPLE",str(failure.exception))
                self.assertFalse(list(self.logs.iterdir()))
        self.assertEqual((len(self.sdk.creations),len(self.sdk.destroyed),self.sdk.closed),(6,6,6))

    def test_timeout_cleans_up(self):
        self.candidate()
        self.sdk.failure="hang"
        with patch.object(ci,"_PHASE_SECONDS",.15), self.assertRaises(eng.Refused):
            self.check()
        self.assertEqual(self.sdk.destroyed,["1"])
        self.assertEqual(self.sdk.closed,1)

    def test_stop_during_remote_execution_cleans_up_without_another_phase(self):
        self.candidate()
        self.sdk.failure="hang"
        def guard():
            if self.sdk.commands:
                raise RuntimeError("withdrawn")
        with self.assertRaisesRegex(RuntimeError,"withdrawn"):
            self.check(guard=guard)
        self.assertEqual(self.sdk.commands,["reproduction"])
        self.assertEqual(self.sdk.destroyed,["1"])
        self.assertEqual(self.sdk.closed,1)
