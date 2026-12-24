"""Independent Git artifacts and bounded local verification, without hosted jobs."""
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_ci, org_engineering as eng, org_patch
from tests.test_cloud_ci import SimulatedSandbox


REGRESSION = """import unittest
from example import normalize

class Regression(unittest.TestCase):
    def test_spaces(self):
        self.assertEqual(normalize(" A "), "a")
"""


class GitEvidence(TestCase):
    def test_exact_recovered_bundle_bytes_and_verification(self):
        root=Path(self.enterContext(TemporaryDirectory())).resolve()
        sdk=SimulatedSandbox()
        self.enterContext(patch.object(cloud_ci,"_sdk",return_value=sdk))
        for endpoint in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(endpoint,side_effect=AssertionError("No network")))
        source=root/"source"
        source.mkdir()
        eng._git(source,"init","--quiet","--template=")
        (source/"example.py").write_text("def normalize(value): return value\n")
        eng._git(source,"add","example.py")
        eng._git(source,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","Base")
        base=eng._head(source)
        work=root/"work"
        org_patch.checkout(source,base,work)
        head=org_patch.commit(work,base,[
            dict(path="example.py",before="return value",content="return value.strip().lower()"),
            dict(path="test_normalize.py",content=REGRESSION)],subject="Normalize text")
        evidence=cloud_ci.run(work,base,head,["test_normalize.py"],[],root/"logs",lambda:None)
        expected=eng._diff(work,base,head)
        sample=org_patch._git(work,"show",head+":example.py")
        bundle=root/"verified.bundle"
        eng._git(work,"bundle","create",str(bundle),"HEAD")
        bundle_digest=sha256(bundle.read_bytes()).hexdigest()
        rmtree(source)
        rmtree(work)
        restored=root/"restored"
        restored.mkdir()
        eng._git(restored,"init","--quiet","--template=")
        eng._git(restored,"bundle","verify",str(bundle))
        loaded=eng._git(restored,"bundle","unbundle",str(bundle)).decode().split()[0]
        self.assertEqual(loaded,head)
        self.assertEqual(eng._git(restored,"rev-parse",head+"^").decode().strip(),base)
        eng._git(restored,"update-ref","--no-deref","HEAD",head)
        self.assertEqual(eng._diff(restored,base,head),expected)
        self.assertEqual(sha256(org_patch._git(restored,"show",head+":example.py")).hexdigest(),
                         sha256(sample).hexdigest())
        self.assertEqual(sha256(bundle.read_bytes()).hexdigest(),bundle_digest)
        again=cloud_ci.run(restored,base,head,["test_normalize.py"],[],root/"recheck",lambda:None)
        self.assertEqual(set(evidence),set(eng._LOCAL))
        self.assertEqual(set(again),set(eng._LOCAL))
        for result in (evidence,again):
            for phase,row in result.items():
                self.assertEqual(row["status"],"passed")
                self.assertEqual(row["exit"],int(phase=="reproduction"))
                self.assertEqual(row["commit"],base if phase=="reproduction" else head)
        self.assertEqual(sdk.destroyed,[str(i) for i in range(1,11)])
