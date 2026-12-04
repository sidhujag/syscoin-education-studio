import json
import tempfile
import unittest
from pathlib import Path

from studio import source_registry
from studio.swarm import Swarm, MAX_SOURCES

ROOT = Path(__file__).resolve().parents[1]


class ManagedSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.swarm = Swarm(Path(tmp.name) / "studio.sqlite", ROOT / "sources")
        self.reference = dict(source_id="coordination-notes", title="Coordination notebooks",
            url="https://superdapp.ai/assets/files/aida-whitepaper.pdf", status="research notes",
            summary="A notebook for comparing coordinated agent memory.", excerpt="This is an attributed research note.")

    def test_new_and_updated_references_are_frozen_per_campaign(self):
        with self.swarm._connection(write=True) as db:
            source_registry.save(db, **self.reference)
        topic = "Compare the coordination-notes to Syscoin agent memory"
        original = self.swarm.create_run(topic, 1, "demo")
        with self.swarm._connection(write=True) as db:
            for i in range(MAX_SOURCES):
                source_registry.save(db, **{**self.reference, "source_id":f"miscellaneous-{i}", "title":f"Other reference {i}"})
            source_registry.save(db, **{**self.reference, "excerpt":"A correction to the attributed research note."})
        latest = self.swarm.create_run(topic, 1, "demo")
        with self.swarm._connection() as db:
            catalogs = {r["id"]:json.loads(r["catalog"]) for r in db.execute("SELECT id,catalog FROM runs")}
        self.assertEqual(self.reference["excerpt"], catalogs[original]["coordination-notes"]["excerpt"])
        self.assertEqual("A correction to the attributed research note.", catalogs[latest]["coordination-notes"]["excerpt"])
        self.assertLessEqual(len(catalogs[latest]), MAX_SOURCES)
        self.assertGreater(len(self.swarm.research_sources()), MAX_SOURCES)
        self.assertTrue(catalogs[latest]["coordination-notes"]["status"].startswith("Owner-supplied"))

    def test_reserved_reference_and_local_or_credential_bearing_urls_are_rejected(self):
        for replacement in (dict(source_id="latest-release"), dict(url="https://127.0.0.1/test"), dict(url="https://host.local/test"),
                            dict(url="https://user:pass@docs.syscoin.org/test"), dict(url="file:///private/docs")):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError), self.swarm._connection(write=True) as db:
                source_registry.save(db, **{**self.reference, **replacement})
