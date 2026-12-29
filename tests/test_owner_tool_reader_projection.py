"""Member inspection shows assigned reviews without materializing runnable artifacts."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_wasm, cloud_inspection, org_peer_methods, org_store
from tests import test_app_skills, test_peer_skills
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements
from tests.native_signed_checks import assert_read_only, schema, stored_text
from tests.test_agent_peer_tools import echo


class InspectionReaders(TestCase):
    def setUp(self):
        self.peer = setup_fixture(self, test_peer_skills.PeerSkills())
        self.w = self.peer.w
        self.manager = self.peer.manager.sync()["actor"]
        self.head = self.peer.head.sync()["actor"]

    def read(self, workspace, member):
        revision = workspace.revision()
        with org_store.database(workspace) as db:
            before = schema(db), stored_text(db)
            with trace_statements() as statements, \
                    patch.object(org_peer_methods, "artifact", side_effect=AssertionError("Loaded source")), \
                    patch.object(agent_wasm, "run", side_effect=AssertionError("Ran a tool")):
                cards = cloud_inspection.view(db, self.w.service.swarm, member, self.w.now)["tools"]
            assert_read_only(statements)
            self.assertEqual(before, (schema(db), stored_text(db)))
        self.assertEqual(workspace.revision(), revision)
        for card in cards:
            self.assertEqual((card["scope"], card["awaiting"]), ("review", member))
            self.assertTrue(card["reviewer_name"])
            self.assertLessEqual(set(card), {"id", "version", "name", "state", "scope", "awaiting",
                                            "reviews_left", "reviewer_name", "skill", "independent"})
        return {card["id"]: card for card in cards}

    def test_owner_status_does_not_compute_reader_metadata(self):
        f, workspace = self.peer, self.w.workspace
        tool = f.submit(echo(), "module")["id"]
        key = org_peer_methods.key(tool)
        self.assertEqual(self.read(workspace, self.manager)[key]["state"], "pending")
        self.assertFalse(self.read(workspace, self.head))
        self.assertFalse(self.read(workspace, self.w.members[0]))
        f.approve(tool)
        self.assertFalse(self.read(workspace, self.manager))
        self.assertFalse(self.read(workspace, self.head))
        skill = f.submit(test_app_skills.skill(), "guide")["id"]
        key = org_peer_methods.key(skill)
        f.review(f.manager, skill, "check", test_peer_skills.WORKED)
        card = self.read(workspace, self.manager)[key]
        self.assertTrue(card["skill"])
        self.assertEqual(card["state"], "checked")
        self.assertEqual(card["independent"], dict(passed=2, tested=2, assessment="examples"))
        f.review(f.manager, skill, "endorse")
        self.assertFalse(self.read(workspace, self.manager))
        self.assertEqual(self.read(workspace, self.head)[key]["reviews_left"], 1)
        f.a.withdraw(skill, grant=f.ga, operation="withdraw")
        self.assertFalse(self.read(workspace, self.head))

    def test_owner_status_does_not_compute_reader_metadata_postgres(self):
        f, workspace = self.peer, self.w.workspace
        current = {}
        for n in range(16):
            artifact = dict(test_app_skills.skill(), name=f"Check label {n}",
                            instructions=f"Compare label {n} with the signed copy.")
            entry = f.submit(artifact, f"publish-{n}", title=artifact["name"])["id"]
            current[org_peer_methods.key(entry)] = artifact["name"]
            if not n:
                self.assertEqual(self.read(workspace, self.manager).keys(), current.keys())
        cold = reopen_workspace(self, workspace)
        large = self.read(cold, self.manager)
        self.assertEqual({key: card["name"] for key, card in large.items()}, current)
        self.assertEqual(large, self.read(workspace, self.manager))
        f.a.withdraw(entry, grant=f.ga, operation="withdraw")
        del large[org_peer_methods.key(entry)]
        self.assertEqual(self.read(cold, self.manager), large)
