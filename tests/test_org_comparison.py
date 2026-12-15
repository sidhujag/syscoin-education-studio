import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from studio.org_comparison import compare


class ComparisonEvidenceTests(unittest.TestCase):
    def test_offline_reads_do_not_refresh_the_snapshot_or_open_work(self):
        with TemporaryDirectory() as directory, patch("socket.socket", side_effect=AssertionError("offline")):
            path = Path(directory) / "absent.sqlite"
            brief = compare(path, 1_797_350_400)
            self.assertEqual(brief, compare(path, 1_900_000_000))
            self.assertFalse(path.exists())
        self.assertEqual(set(brief), {"title", "body", "sources", "attention"})
        self.assertFalse(brief["attention"])
        self.assertIn("14 Dec 2026", brief["body"])
        self.assertEqual(json.loads(json.dumps(brief)), brief)

    def test_deployment_claims_are_distinct_from_targets_and_devnet_work(self):
        brief = compare(None, 0)
        body = brief["body"]
        self.assertLessEqual(len(body), 1100)
        for detail in ("settled on Ethereum", "proposed L1", "targeted Q1 2027", "simulated Bitcoin",
                       "BLS ChainLocks", "Core mainnet", "testnet", "in integration", "L1 verifier"):
            self.assertIn(detail, body)
        self.assertEqual(re.findall(r"\[\d+\]", body), [s["title"].split()[0] for s in brief["sources"]])
        for source in brief["sources"]:
            self.assertEqual(set(source), {"title", "url"})
            url = urlsplit(source["url"])
            self.assertEqual(url.scheme, "https")
            self.assertIn(url.netloc, {"l1.starknet.io", "community.starknet.io", "github.com"})
            if url.netloc == "github.com":
                self.assertRegex(url.path, r"/blob/[a-f0-9]{40}/")
