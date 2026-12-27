"""Read retained engineering receipts; no former central builder is reconstructed."""
import json
from hashlib import sha256

from studio import cloud_engineering, org_engineering as eng, org_store as store
from tests.historical_engineering_fixture import PriorEngineering, BASE, HEAD, PATCH

# Fixed old test artifact used by the retained maintenance receipt fixtures.
TEST = "tests/test_double.py"
REGRESSION = """import unittest
from example import double

class Double(unittest.TestCase):
    def test_two(self):
        self.assertEqual(double(2), 4)
"""


class HistoricalBuilder(PriorEngineering):
    def test_tested_head_and_receipt_survive_reopening(self):
        self.job()
        with store.database(self.path) as db:
            job=db.execute("SELECT * FROM org_coding").fetchone()
            proof=db.execute("SELECT * FROM org_engineering_receipts WHERE id=%s",(job["receipt_id"],)).fetchone()
            self.assertEqual((job["engineer_id"],job["head"],proof["head"]),("rpc",HEAD,HEAD))
            self.assertEqual((proof["base"],proof["patch_sha256"]),(BASE,sha256(PATCH.encode()).hexdigest()))
            report=eng.summary(db,job["case_id"])
            self.assertTrue(all(report[name]=="passed" for name in eng._LOCAL))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        job,=cloud_engineering.read(self.service,{"job":"1"})["jobs"]
        self.assertEqual(job["receipt"]["head"],HEAD)
        self.assertEqual(job["patch"],PATCH)
        self.assertFalse(job["current"])

    def test_modified_receipt_does_not_certify_another_commit(self):
        self.job()
        with store.database(self.path,write=True) as db:
            row=db.execute("SELECT evidence FROM org_engineering_receipts").fetchone()
            evidence=json.loads(row[0])
            evidence["full"]["commit"]="f"*40
            db.execute("UPDATE org_engineering_receipts SET evidence=%s",(store.compact(evidence),))
        with store.database(self.path) as db:
            report=eng.summary(db,1)
            self.assertEqual(report["full"],"unknown")
            self.assertEqual(report["reproduction"],"passed")
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
