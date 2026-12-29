"""Exact Git artifact recovery; execute only the trusted in-tree synthetic regression."""
from hashlib import sha256
from pathlib import Path
from shutil import copytree, rmtree
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

# Trusted fixture only: no user repository or provider. The retired hosted
# patch planner is not needed to exercise exact recovery of a Git artifact.
def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath="+os.devnull,
        "-c", "core.fsmonitor=false", *args], stdin=subprocess.DEVNULL,
        capture_output=True, check=True, timeout=60,
        env={"PATH":os.defpath,"LANG":"C","LC_ALL":"C",
             "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,
             "GIT_ALLOW_PROTOCOL":"","GIT_TERMINAL_PROMPT":"0",
             "GIT_NO_LAZY_FETCH":"1","GIT_NO_REPLACE_OBJECTS":"1"}).stdout


def head(repo):
    return git(repo,"rev-parse","--verify","HEAD^{commit}").decode().strip()


def diff(repo,base,tip):
    return git(repo,"diff","--no-ext-diff","--no-textconv","--no-color",
               "--binary","--full-index",base,tip,"--")


REGRESSION = """import unittest
from example import normalize

class Regression(unittest.TestCase):
    def test_spaces(self):
        self.assertEqual(normalize(" A "), "a")
"""


class GitEvidence(TestCase):
    def test_exact_recovered_bundle_bytes_and_verification(self):
        root=Path(self.enterContext(TemporaryDirectory())).resolve()
        def verify(repo):
            # This executes only the two fixture files created below, never
            # source obtained from a provider or an arbitrary user repository.
            return subprocess.run([sys.executable,"-B","-m","unittest","test_normalize"],
                                  cwd=repo,env={},capture_output=True,text=True,timeout=10)
        for endpoint in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(endpoint,side_effect=AssertionError("No network")))
        source=root/"source"
        source.mkdir()
        git(source,"init","--quiet","--template=")
        (source/"example.py").write_text("def normalize(value): return value\n")
        git(source,"add","example.py")
        git(source,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","Base")
        base=head(source)
        work=root/"work"
        copytree(source,work)
        (work/"example.py").write_text("def normalize(value): return value.strip().lower()\n")
        (work/"test_normalize.py").write_text(REGRESSION)
        git(work,"add","example.py","test_normalize.py")
        git(work,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","Normalize text")
        tip=head(work)
        self.assertEqual(git(work,"rev-parse",tip+"^").decode().strip(),base)
        self.assertEqual(head(source),base)
        base_work=root/"baseline"
        copytree(source,base_work)
        (base_work/"test_normalize.py").write_text(REGRESSION)
        original=verify(base_work)
        self.assertEqual(original.returncode,1)
        self.assertIn("AssertionError: ' A ' != 'a'",original.stderr)
        self.assertEqual(verify(work).returncode,0)
        expected=diff(work,base,tip)
        self.assertTrue(expected)
        sample=git(work,"show",tip+":example.py")
        bundle=root/"verified.bundle"
        git(work,"bundle","create",str(bundle),"HEAD")
        bundle_digest=sha256(bundle.read_bytes()).hexdigest()
        rmtree(source)
        rmtree(work)
        restored=root/"restored"
        restored.mkdir()
        git(restored,"init","--quiet","--template=")
        git(restored,"bundle","verify",str(bundle))
        loaded=git(restored,"bundle","unbundle",str(bundle)).decode().split()[0]
        self.assertEqual(loaded,tip)
        self.assertEqual(git(restored,"rev-parse",tip+"^").decode().strip(),base)
        git(restored,"update-ref","--no-deref","HEAD",tip)
        self.assertEqual(diff(restored,base,tip),expected)
        self.assertEqual(sha256(git(restored,"show",tip+":example.py")).hexdigest(),
                         sha256(sample).hexdigest())
        self.assertEqual(sha256(bundle.read_bytes()).hexdigest(),bundle_digest)
        exact=root/"recovered"
        copytree(restored,exact)
        git(exact,"checkout","--detach",tip)
        rmtree(restored)
        self.assertEqual(head(exact),tip)
        self.assertEqual((exact/"example.py").read_bytes(),sample)
        self.assertEqual((exact/"test_normalize.py").read_text(),REGRESSION)
        self.assertEqual(verify(exact).returncode,0)
