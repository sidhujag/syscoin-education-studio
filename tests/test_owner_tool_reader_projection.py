"""The owner only needs the aggregate status of deliberately transferred tools."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_synthesis, agent_tools, cloud_inspection, org_store
from studio.agent import Agent
from studio.agent_connector import Studio
from tests import seeded_roster
from tests.tool_signatures import sign_release


NOW = 1800000000
OBJECTIVE = "Which component failed?"


class InspectionReaders(TestCase):
    def exercise(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "studio.db"
        seeded_roster.init(path, NOW)
        with org_store.database(path, write=True) as db:
            db.execute("UPDATE org_control SET goal=?", (OBJECTIVE,))
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            self.enterContext(patch.object(pg_workspace, "_initial_image", return_value=path.read_bytes()))
            path = pg_workspace.Workspace(pool, None)
        author = Agent.create(root / "author.db", "Synthetic contributor", actor="auxpow")
        host = Studio(path, "auxpow", clock=lambda: NOW)
        host.authorize(author, kinds=["tool"], expires=NOW+3600)
        author.connect(host)
        swarm = SimpleNamespace(org_deployment="")
        versions, discover = agent_tools.versions, agent_tools.discover

        def detailed(read):
            def original(*args, **kwargs):
                # Full reader descriptions are still required by the SDK.
                kwargs.pop("reader_metadata", None)
                return read(*args, **kwargs)
            return original

        def paired():
            with org_store.database(path) as db:
                db.execute("PRAGMA query_only=ON")
                schema = db.execute("PRAGMA schema_version").fetchone()[0]
                original_changes = db.total_changes
                def read():
                    return [cloud_inspection.view(db, swarm, member, NOW)
                            for member in ("auxpow", "protocol", "marketing")]
                with patch.object(agent_tools, "versions", side_effect=detailed(versions)), \
                        patch.object(agent_tools, "discover", side_effect=detailed(discover)), \
                        patch.object(agent_synthesis, "reader", wraps=agent_synthesis.reader) as reader:
                    expected = read()
                    self.assertGreater(reader.call_count, 0)
                with patch.object(agent_synthesis, "reader", wraps=agent_synthesis.reader) as reader:
                    self.assertEqual(read(), expected)
                    self.assertEqual(reader.call_count, 0)
                self.assertEqual(db.total_changes, original_changes)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], schema)
                self.assertFalse(any("reader" in card or "tests" in card or "manifest" in card
                                     for item in expected for card in item["tools"]))
                return expected

        ids = []
        for n in range(16):
            examples = [dict(input=f"{prefix} crate[{value}]", output=value)
                        for prefix,value in (("A",f"core-{n}"),("B",f"driver-{n}"))]
            receipt = author.synthesize(f"component-{n}", examples, objective=OBJECTIVE,
                                        request_id=f"create-{n}")
            self.assertTrue(receipt["ok"], receipt)
            operation = author.share("tool", receipt["id"], version=receipt["version"])
            remote, = author.sync(only=operation)
            self.assertEqual((remote["state"],remote["review"]),("shared","pending"))
            ids.append(remote["id"])
            if n < 4:
                with org_store.database(path, write=True) as db:
                    blind = [dict(input=f"Blind {label} crate[{value}]", output=value)
                             for label,value in (("one","network"),("two","storage"))]
                    check = agent_tools.evaluate(db, "protocol", remote["id"], remote["version"], blind,
                              objective=OBJECTIVE, request_id=f"check-{n}", now=NOW)
                    self.assertTrue(check["ok"],check)
                    if n == 1:
                        agent_tools.reject(db,"protocol",remote["id"],remote["version"],now=NOW,
                                           reason="Synthetic review requests a revision.")
                    elif n != 2:
                        sign_release(db, "protocol", remote["id"], remote["version"], now=NOW,
                                     reason="Independent examples matched.")
            if n == 0:
                small = paired()
                self.assertEqual(len(small[0]["tools"]), 1)
                self.assertEqual(small[2]["tools"][0]["scope"], "shared")

        large = paired()
        self.assertEqual(len(large[0]["tools"]), 16)
        self.assertEqual({r["state"] for r in large[0]["tools"]}, {"approved","rejected","checked","pending"})
        self.assertEqual({r["id"] for r in large[2]["tools"]},{ids[0], ids[3]})
        with org_store.database(path) as db:
            # Existing SDK/worker calls still get checked reader metadata.
            cards = agent_tools.discover(db, "marketing", shared_only=True, now=NOW)
            self.assertEqual({c["id"] for c in cards}, {ids[0], ids[3]})
            self.assertTrue(all(c.get("reader") for c in cards))
            status = agent_tools.discover(db, "marketing", shared_only=True, now=NOW, reader_metadata=False)
            self.assertEqual([c["id"] for c in status], [c["id"] for c in cards])
            self.assertTrue(all(c.get("manual_only") and "reader" not in c for c in status))
            self.assertTrue(any(c.get("reader") for c in agent_tools.versions(db, "auxpow", now=NOW)))
            self.assertTrue(any(c.get("reader") for c in agent_tools.versions(db, "protocol", review=True, now=NOW)))
        with author.store() as db:
            self.assertTrue(all(c.get("reader") for c in agent_tools.discover(db,author.actor)))
        # A separate write still rechecks current availability; no cached
        # display information can bring the withdrawn version back.
        with org_store.database(path,write=True) as db:
            agent_tools.withdraw(db,"auxpow",ids[0],1,now=NOW,reason="The input format changed.")
        final = paired()
        self.assertEqual([r["id"] for r in final[2]["tools"]],[ids[3]])
        with org_store.database(path) as db:
            self.assertEqual([r["id"] for r in agent_tools.discover(db,"marketing",shared_only=True,now=NOW)],[ids[3]])

    def test_owner_status_does_not_compute_reader_metadata(self):
        self.exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL.")
    def test_owner_status_does_not_compute_reader_metadata_postgres(self):
        self.exercise(postgres=True)
