"""The pilot must survive disposable Git workspaces and independently verifiable local receipts."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts import engineering_pilot as pilot
from studio import org_engineering, org_patch


class Pilot(TestCase):
    def test_repair_verifies_locally_without_second_publication(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            record=pilot.run(root)
            self.assertEqual(json.loads((root/"engineering.json").read_text()),record)
            self.assertEqual(record["state"],"verified")
            self.assertIsNone(record["cost_micros"])
            self.assertEqual(record["human_interventions"],0)
            self.assertLessEqual(record["calls"],record["call_limit"])
            self.assertTrue(all(t["status"]=="completed" for t in record["turns"]))
            self.assertIn("coordinator",{t["member_id"] for t in record["turns"]})
            review=record["private_review"]
            first,repair=record["builds"]
            self.assertEqual(review["actor"],first["engineer"])
            self.assertNotIn(review["reviewer"],[first["engineer"],repair["engineer"]])
            self.assertEqual(len({r["grant_id"] for r in record["grants"]}),2)
            self.assertEqual(record["draft"]["head"],first["head"])
            self.assertNotEqual(first["head"],repair["head"])
            self.assertEqual(record["draft"]["ci"],"failed")
            self.assertEqual(record["draft"]["failed"],[pilot.CI])
            self.assertIn("ready",record["draft"]["followup"])
            self.assertEqual(sum(method=="POST" and path.endswith("/pulls")
                                 for method,path in record["requests"]),1)
            self.assertEqual(sum("check-runs?" in path for _,path in record["requests"]),2)
            self.assertTrue(all(method in ("GET","POST") for method,_ in record["requests"]))

            # Neither original working tree is available. Recover the exact bytes
            # from both bundles, verify receipts and run the independent check again.
            repo=root/"verify"
            repo.mkdir()
            pilot.git(repo,"init","--quiet","--template=")
            for build,expected in ((first,"failure"),(repair,"success")):
                self.assertEqual(build["base"],record["pin"])
                bundle=str(root/build["bundle"])
                pilot.git(repo,"bundle","verify",bundle)
                head=pilot.git(repo,"bundle","unbundle",bundle).split()[0]
                self.assertEqual(head,build["head"])
                self.assertEqual(pilot.git(repo,"rev-parse",head+"^"),record["pin"])
                pilot.git(repo,"update-ref","--no-deref","HEAD",head)
                diff=org_engineering._diff(repo,record["pin"],head)
                self.assertEqual(diff,(root/build["patch"]).read_bytes())
                self.assertEqual(sha256(diff).hexdigest(),build["patch_sha256"])
                source=org_patch._git(repo,"show",head+":sample.py")
                self.assertEqual(sha256(source).hexdigest(),build["source_sha256"])
                self.assertEqual(pilot.compatibility(source.decode())["status"],expected)
                self.assertEqual(build["compatibility"]["status"],expected)
                self.assertEqual(set(build["checks"]),set(org_engineering._LOCAL))
                for phase,result in build["checks"].items():
                    self.assertEqual(result["exit"],int(phase=="reproduction"))
                    self.assertEqual(result["status"],"passed")
                    self.assertEqual(result["commit"],record["pin"] if phase=="reproduction" else head)
