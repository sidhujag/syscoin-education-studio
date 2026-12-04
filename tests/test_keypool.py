import concurrent.futures
from email.utils import formatdate
import json
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from studio.keypool import KeyPool, KeyPoolConfigurationError, KeyPoolUnavailable, provision, retry_after, write_profiles


def profile(name, group="shared", role="general", capacity=2, key=None):
    return {"key": key or "synthetic-" + name, "name": name, "group": group, "roles": [role], "capacity": capacity}


class KeyPoolTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name) / ".studio"
        self.path = self.folder / "openai-profiles.json"
        self.now = 100.0

    def pool(self, *profiles):
        write_profiles(self.path, list(profiles))
        return KeyPool(clock=lambda: self.now, environ={"STUDIO_OPENAI_PROFILES_FILE": str(self.path)})

    def test_many_keys_share_one_capacity_and_429_cool_together(self):
        pool = self.pool(profile("a"), profile("b"))
        with pool.lease() as first, pool.lease() as second:
            self.assertNotEqual(first.name, second.name)
            self.assertEqual(pool.status()["roles"]["general"]["capacity"], 2)
            self.assertEqual(pool.status()["totals"]["capacity"], 2)
            self.assertEqual(pool.status()["totals"]["available"], 0)
            with self.assertRaises(KeyPoolUnavailable) as saturation:
                with pool.lease():
                    self.fail("A third concurrent lease exceeded the shared quota group.")
            self.assertGreater(saturation.exception.retry_after, 0)
            first.cooldown(16)
        self.assertTrue(pool.configured())
        self.assertFalse(pool.available())
        records = pool.status()["roles"]["general"]
        self.assertEqual(records["cooling_groups"], 1)
        self.assertEqual(records["active"], 0)
        with self.assertRaises(KeyPoolUnavailable) as cooling:
            with pool.lease():
                self.fail("A key bypassed its quota group's hold.")
        self.assertEqual(cooling.exception.retry_after, 16)
        self.now += 16
        self.assertTrue(pool.available())

    def test_distinct_projects_share_fairly_and_only_the_limited_group_cools(self):
        pool = self.pool(
            profile("a", "project-a", capacity=1),
            profile("b", "project-b", capacity=1),
            profile("c", "project-b", capacity=1),
        )
        seen = []
        for _ in range(4):
            with pool.lease() as entry:
                seen.append((entry.group, entry.name))
        self.assertEqual([group for group, _ in seen], ["project-a", "project-b", "project-a", "project-b"])
        self.assertNotEqual(seen[1][1], seen[3][1])
        with pool.lease() as entry:
            self.assertEqual(entry.group, "project-a")
            entry.cooldown(45)
        with pool.lease() as entry:
            self.assertEqual(entry.group, "project-b")
        self.assertEqual(pool.status()["roles"]["general"]["capacity"], 2)
        self.assertEqual(pool.status()["roles"]["general"]["available"], 1)

    def test_revocation_freezes_profile_and_hard_quota_freezes_entire_group(self):
        pool = self.pool(profile("a"), profile("b"))
        with pool.lease() as revoked:
            revoked.block(group=False)
        # A distinct later request may use a valid key. The pool only selects once per call.
        with pool.lease() as valid:
            self.assertNotEqual(valid.name, revoked.name)
            valid.block()
        self.assertTrue(pool.configured())
        self.assertFalse(pool.available())
        with self.assertRaises(KeyPoolUnavailable) as hard:
            with pool.lease():
                self.fail("A hard quota was bypassed.")
        self.assertIsNone(hard.exception.retry_after)
        self.now += 86_400
        self.assertFalse(pool.available())
        self.assertEqual(pool.status()["roles"]["general"]["blocked_groups"], 1)

    def test_roles_are_isolated_and_private_credential_reserves_a_shared_slot(self):
        pool = self.pool(
            profile("ordinary"),
            profile("review-only", role="private_review"),
            profile("daybreak-only", "authorized-daybreak", role="daybreak", capacity=1),
        )
        with pool.lease("general") as general:
            self.assertEqual(general.name, "ordinary")
            self.assertFalse(pool.available("general"))
            self.assertTrue(pool.available("private_review"))
            with pool.lease("private_review") as review:
                self.assertEqual(review.name, "review-only")
                self.assertFalse(pool.available("general"))
                with pool.lease("daybreak") as enabled:
                    self.assertEqual(enabled.name, "daybreak-only")
                    enabled.cooldown(9)
        self.assertTrue(pool.available("general"))
        self.assertFalse(pool.available("daybreak"))
        self.assertEqual(pool.status()["totals"]["capacity"], 3)
        self.assertEqual(pool.status()["totals"]["available"], 2)
        self.assertNotIn("synthetic-", json.dumps(pool.status()))
        self.assertNotIn("review-only", json.dumps(pool.status()))

    def test_profile_file_is_owner_only_rejects_symlinks_and_never_falls_back(self):
        pool = self.pool(profile("secured"))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertTrue(pool.configured())
        self.path.chmod(0o644)
        pool = KeyPool(environ={"STUDIO_OPENAI_PROFILES_FILE": str(self.path), "OPENAI_API_KEY": "legacy"})
        self.assertFalse(pool.configured())
        self.assertIn("owned by this user", pool.status()["error"])
        self.path.chmod(0o600)
        alternative = self.folder / "link.json"
        alternative.symlink_to(self.path)
        linked = KeyPool(environ={"STUDIO_OPENAI_PROFILES_FILE": str(alternative), "OPENAI_API_KEY": "legacy"})
        self.assertFalse(linked.available())
        self.assertNotIn("legacy", str(linked.status()))

    def test_write_refuses_overwrite_and_disallows_duplicate_keys(self):
        pool = self.pool(profile("existing"))
        written = self.path.read_bytes()
        with self.assertRaises(KeyPoolConfigurationError):
            write_profiles(self.path, [profile("replacement")])
        self.assertEqual(self.path.read_bytes(), written)
        with self.assertRaises(KeyPoolConfigurationError):
            write_profiles(
                self.folder / "duplicate.json",
                [profile("a", "g1", key="test-duplicate"), profile("b", "g2", key="test-duplicate")],
            )
        with self.assertRaises(KeyPoolConfigurationError):
            write_profiles(
                self.folder / "mixed_role.json",
                [{**profile("bad"), "roles": ["general", "daybreak"]}],
            )
        with self.assertRaises(KeyPoolConfigurationError):
            write_profiles(
                self.folder / "bad_cap.json",
                [profile("first", capacity=1), profile("second", capacity=2)],
            )
        self.assertTrue(pool.available())

    def test_legacy_single_key_never_enables_reserved_roles(self):
        env = {"OPENAI_API_KEY": "test-default"}
        pool = KeyPool(environ=env)
        with pool.lease() as bound:
            self.assertEqual(bound.key, "test-default")
            self.assertNotIn(bound.key, repr(bound))
            self.assertFalse(pool.configured("daybreak"))
            self.assertFalse(pool.configured("private_review"))
        env["OPENAI_API_KEY"] = ""
        self.assertFalse(pool.configured())

    def test_header_parser_honors_seconds_and_absolute_time(self):
        self.assertEqual(retry_after({"retry-after": "29"}), 29.0)
        self.assertIsNone(retry_after({"Retry-After": "invalid"}))
        self.assertIsNone(retry_after({"Retry-After": "inf"}))
        with patch("studio.keypool.time.time", return_value=1000.0):
            self.assertEqual(retry_after({"Retry-After": formatdate(1030, usegmt=True)}), 30.0)

    def test_interactive_provision_uses_hidden_entry_and_no_public_echo(self):
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stderr.isatty", return_value=True):
            with patch("builtins.input", side_effect=["1", "desk", "", "", "1"]):
                with patch("studio.keypool.getpass.getpass", return_value="synthetic-hidden") as secret:
                    target = provision(self.path)
        self.assertEqual(target, self.path)
        self.assertTrue(secret.called)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        pool = KeyPool(environ={"STUDIO_OPENAI_PROFILES_FILE": str(target)})
        self.assertTrue(pool.available())
        self.assertNotIn("synthetic-hidden", json.dumps(pool.status()))

    def test_concurrent_workers_cannot_oversubscribe_group(self):
        pool = self.pool(profile("a", capacity=2), profile("b", capacity=2))
        start = threading.Barrier(8)
        finish = threading.Barrier(8)

        def run():
            start.wait(timeout=3)
            try:
                with pool.lease():
                    finish.wait(timeout=3)
                    return True
            except KeyPoolUnavailable:
                finish.wait(timeout=3)
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as threads:
            outcomes = list(threads.map(lambda _: run(), range(8)))
        self.assertEqual(sum(outcomes), 2)
        self.assertEqual(pool.status()["roles"]["general"]["active"], 0)


if __name__ == "__main__":
    unittest.main()
