"""Current public evidence uses the same per-board independent operator fold."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_agent_library, org_peer_access, org_peers, org_standing
from tests import test_peer_records as peers


class BoardAdopters(TestCase):
    def setUp(self):
        self.f = f = peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()

    def test_current_profile_and_reference_list_fold_each_contribution_once(self):
        f = self.f
        a, b = f.a.sync(), f.b.sync()
        root = f.a.publish(peers.need(), grant=a["grant"], operation="adopter-root")["id"]
        refs = []
        for index in range(4):
            ref = f.a.publish(dict(peers.recipe(root), title=f"Compiler method {index}",
                                   body=f"Inspect the compiler output for step {index}."),
                              grant=a["grant"], operation=f"adopter-method-{index}")["id"]
            refs.append(ref)
            for sample in range(3):
                name = f"{index}-{sample}"
                check = peers.evidence(ref, "pass", f"initial-{name}")
                f.b.publish(check, grant=b["grant"], operation=f"adopter-check-{name}")
                f.b.publish(peers.evidence(ref, "used", f"fresh-{name}", validation=check["receipt"]),
                            grant=b["grant"], operation=f"adopter-use-{name}")
        objection = f.b.publish(peers.evidence(refs[-1], "fail", "regression"),
                                grant=b["grant"], operation="adopter-objection")["id"]
        f.b.withdraw(objection, grant=b["grant"], operation="adopter-withdraw-objection")
        original = org_peers.Board._validators
        visited = []
        def fold(board, record):
            visited.append(record["id"])
            return original(board, record)
        with f.w.db() as db:
            scope = org_peer_access.Scope(db, f.w.now, "owner", owner=True, read_only=True)
            with patch.object(org_peers.Board, "_validators", fold):
                profile = org_standing._work(scope, a["actor"])
            self.assertEqual(sorted(visited), sorted(refs))
            self.assertEqual({k:profile[k] for k in ("contributions", "checked", "used", "contested", "adopters")},
                             dict(contributions=4, checked=3, used=3, contested=1, adopters=1))
        visited.clear()
        with f.w.db() as db:
            scope, grants = org_agent_library._access(db, f.w.now, b["actor"])
            adopters = {}
            with patch.object(org_peers.Board, "_validators", fold):
                page = org_agent_library._board(scope, grants, "", adopters=adopters, kinds={"method"})
            self.assertEqual(sorted(visited), sorted(refs))
            self.assertEqual({r["id"] for r in page["contributions"]}, set(refs))
            self.assertEqual(adopters[refs[-1]], set())
            self.assertTrue(adopters[refs[0]])
            self.assertEqual(adopters[refs[0]], adopters[refs[1]])
            self.assertEqual(adopters[refs[0]], adopters[refs[2]])
