"""Disposable registrations and local Git objects only. No real GitHub connection."""

from pathlib import Path
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_source as source, org_coding, org_engineering as eng, org_patch, org_store
from tests.hosted_fixture import hosted


NAME = "example/hello-world"
BASE = "a" * 40
SOURCES = Path(__file__).resolve().parents[1] / "sources"


def pins(value):
    return patch.dict(os.environ, {"CLOUD_REPOSITORIES": value})


def registry(swarm):
    with org_store.database(swarm.db_path) as db:
        return {r["name"]: r for r in db.execute("SELECT * FROM org_repositories")}


class CloudRegistry(TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.swarm = hosted(path, SOURCES)
        org_store.init(path)
        self.enterContext(pins(f"{NAME}@{BASE}"))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("No fetch at registration")))

    def test_stable_registration_permissions_and_owner_removal(self):
        self.assertTrue(source.configured())
        initial = source.configure(self.swarm)
        row = registry(self.swarm)[NAME]
        self.assertTrue(source.allowed(row))
        self.assertEqual((row["path"], row["base"], row["target"], row["can_submit"], row["runner"]),
                         ("cloud", BASE, BASE, 0, ""))
        self.assertRegex(row["identity"], "^[0-9a-f]{64}$")
        self.assertRegex(row["registration"], "^[0-9a-f]{32}$")
        restart = SimpleNamespace(db_path=self.swarm.db_path)
        self.assertEqual(source.configure(restart), initial)
        with pins(f"other/repo@{BASE},{NAME}@{'b'*40}"):
            self.assertFalse(source.allowed(row))
            source.configure(restart)
            changed = registry(restart)
            self.assertEqual(set(changed), {NAME, "other/repo"})
            self.assertNotEqual(row["registration"], changed[NAME]["registration"])
            self.assertEqual(row["identity"], changed[NAME]["identity"])
        with pins(""):
            self.assertFalse(source.configured())
            self.assertEqual(source.configure(restart), [])
            self.assertFalse(registry(restart))

    def test_invalid_lists_and_partial_rows_never_grant_access(self):
        initial = source.configure(self.swarm)
        row = registry(self.swarm)[NAME]
        for invalid in (NAME, f"{NAME}@main", f"{NAME}@{BASE.upper()}", f"{NAME}@{BASE}0",
                        f"{NAME}@{BASE},{NAME.upper()}@{BASE}", f"../repo@{BASE}",
                        f"https://github.com/{NAME}@{BASE}", f"{NAME}.git@{BASE}",
                        f"{NAME}@{BASE},", f"example/repo?url=elsewhere@{BASE}"):
            with self.subTest(invalid=invalid), pins(invalid):
                self.assertFalse(source.configured())
                self.assertFalse(source.allowed(row))
                with self.assertRaises(eng.Refused):
                    source.configure(self.swarm)
        self.assertEqual(source.configure(self.swarm), initial)
        for field, value in (("path", "/tmp"), ("runner", "{}"), ("can_submit", 1),
                             ("registration", "b"*32), ("identity", "b"*64), ("target", "main")):
            with self.subTest(field=field), self.assertRaises(eng.Refused):
                with source.checkout({**dict(row), field: value}):
                    self.fail("Unapproved source")
        self.assertFalse(source.allowed(initial[0]))

    def assign(self, name=NAME):
        row = registry(self.swarm)[name]
        with org_store.database(self.swarm.db_path, write=True) as db:
            request = dict(repo=name, base=row["base"], approved=True, submit_pr=False, registration=row["registration"],
                           description="Check the example.", request_id="synthetic-"+name)
            return org_coding._start(db, 1800000000, org_store.settings(db), request, None, None)["job_id"]

    def test_changed_or_removed_pin_revokes_only_affected_leases(self):
        with pins(f"{NAME}@{BASE},other/repo@{BASE}"):
            source.configure(self.swarm)
        unchanged = self.assign("other/repo")
        for i, status in enumerate(org_coding.ACTIVE):
            with pins(f"{NAME}@{BASE},other/repo@{BASE}"):
                source.configure(self.swarm)
            row = registry(self.swarm)[NAME]
            job = self.assign()
            with org_store.database(self.swarm.db_path, write=True) as db:
                db.execute("UPDATE org_coding SET status=?,lease='old',deadline=42 WHERE id=?", (status,job))
            config = f"other/repo@{BASE}" + (f",{NAME}@{'b'*40}" if i%2 else "")
            with self.subTest(status=status), pins(config):
                source.configure(self.swarm)
                source.configure(self.swarm)
                with org_store.database(self.swarm.db_path) as db:
                    prior=db.execute("SELECT * FROM org_coding WHERE id=?", (job,)).fetchone()
                    self.assertEqual((prior["status"],prior["lease"],prior["deadline"]),("stale","",0))
                    self.assertEqual((prior["base"],prior["registration"]),(BASE,row["registration"]))
                    self.assertFalse(org_coding.applicable(db,prior))
                    self.assertEqual(db.execute("SELECT status FROM org_coding WHERE id=?", (unchanged,)).fetchone()[0],"queued")
                    self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title=? AND attention=1",
                        (f"Engineering job #{job} needs review",)).fetchone()[0],1)
                with self.assertRaises(eng.Refused), source.checkout(row):
                    self.fail("The old checkout is no longer allowed")

    def test_invalid_configuration_keeps_active_approval_intact(self):
        source.configure(self.swarm)
        row = registry(self.swarm)[NAME]
        self.assign()
        with pins(f"{NAME}@{'b'*40},invalid"), self.assertRaises(eng.Refused):
            source.configure(self.swarm)
        self.assertEqual(registry(self.swarm)[NAME],row)
        with org_store.database(self.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT status FROM org_coding").fetchone()[0],"queued")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires local test PostgreSQL")
    def test_postgres_restart_keeps_same_workspace_revision(self):
        from studio.pg_workspace import Workspace
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        first = SimpleNamespace(db_path=Workspace(pool, SOURCES))
        registration = source.configure(first)
        with pool.connection() as db:
            revision = db.execute("SELECT revision FROM studio_workspace").fetchone()
        second = SimpleNamespace(db_path=Workspace(pool, SOURCES))
        self.assertEqual(source.configure(second), registration)
        with pool.connection() as db:
            self.assertEqual(db.execute("SELECT revision FROM studio_workspace").fetchone(), revision)


@skipUnless(shutil.which("git", path=os.defpath), "Requires local Git")
class CloudCheckout(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.remote = self.root / "fixture"
        self.remote.mkdir()
        self.git("init", "-q", "--template=", "--object-format=sha1")
        (self.remote / "example.txt").write_text("Pinned revision\n")
        self.git("add", "example.txt")
        self.git("commit", "-qm", "Synthetic source")
        self.base = eng._head(self.remote)
        self.fetches = 0
        self.original = subprocess.Popen
        self.enterContext(patch.object(subprocess, "Popen", self.local_transport))
        self.enterContext(patch.dict(os.environ, {
            "CLOUD_REPOSITORIES": f"{NAME}@{self.base}", "GIT_DIR": "/nonexistent",
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_GLOBAL": "/nonexistent",
            "GITHUB_TOKEN": "synthetic", "HTTPS_PROXY": "synthetic", "OPENAI_API_KEY": "synthetic"}))

    def git(self, *args):
        return eng._git(self.remote, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args)

    def local_transport(self, cmd, **kwargs):
        # Check the real argv and isolated environment, then replace the only
        # permitted fetch transport before any subprocess can reach the network.
        env = kwargs["env"]
        if "fetch" in cmd:
            self.assertEqual(cmd[-2], "https://github.com/" + NAME + ".git")
            self.assertEqual(cmd[-1], source._registrations()[NAME]["base"])
            for arg in ("--depth=1", "--no-tags", "--no-recurse-submodules", "credential.helper=",
                        "core.hooksPath=" + os.devnull, "http.followRedirects=false", "fetch.fsckObjects=true"):
                self.assertIn(arg, cmd)
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(Path(env["HOME"]), kwargs["cwd"].parent)
            for variable in ("GIT_DIR", "GIT_CONFIG_COUNT", "GITHUB_TOKEN", "HTTPS_PROXY", "OPENAI_API_KEY"):
                self.assertNotIn(variable, env)
            cmd = [*cmd[:-2], self.remote.as_uri(), cmd[-1]]
            kwargs["env"] = {**env, "GIT_ALLOW_PROTOCOL": "file"}
            self.fetches += 1
        else:
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "")
        return self.original(cmd, **kwargs)

    def test_exact_historical_commit_yields_independent_patch_source_and_cleans_up(self):
        (self.remote / "example.txt").write_text("Newer revision\n")
        self.git("commit", "-qam", "Change remote head")
        repo = source._registrations()[NAME]
        work = self.root / "work"
        with source.checkout(repo) as path:
            self.assertEqual(source.verify(repo, path), repo["identity"])
            self.assertEqual([p.name for p in path.iterdir()], [".git"])
            self.assertEqual(eng._git(path, "remote"), b"")
            self.assertEqual(eng._git(path, "branch", "--show-current"), b"")
            org_patch.checkout(path, self.base, work)
            with pins(""), self.assertRaises(eng.Refused):
                source.verify(repo, path)
            with self.assertRaises(eng.Refused):
                source.verify(repo, self.remote)
        self.assertFalse(path.parent.exists())
        self.assertEqual(self.fetches, 1)
        self.assertEqual(eng._head(work), self.base)
        self.assertEqual((work / "example.txt").read_text(), "Pinned revision\n")

    def test_refuses_links_gitlinks_and_non_commit_objects(self):
        (self.remote / "link").symlink_to("example.txt")
        self.git("add", "link")
        self.git("commit", "-qm", "Link")
        link = eng._head(self.remote)
        self.git("update-index", "--force-remove", "link")
        self.git("update-index", "--add", "--cacheinfo", "160000," + self.base + ",module")
        self.git("commit", "-qm", "Gitlink")
        for obj in (link, eng._head(self.remote), self.git("rev-parse", "HEAD^{tree}").decode().strip()):
            with self.subTest(obj=obj), pins(f"{NAME}@{obj}"), self.assertRaises(eng.Refused):
                with source.checkout(source._registrations()[NAME]):
                    self.fail("Unexpected source")

    def test_resource_limits_and_cleanup_on_caller_failure(self):
        repo = source._registrations()[NAME]
        for name, amount in (("_SECONDS", 0), ("_MAX_DISK", 1), ("_MAX_LIST", 1)):
            with self.subTest(limit=name), patch.object(source, name, amount), self.assertRaises(eng.Refused):
                with source.checkout(repo):
                    self.fail("Unexpected source")
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with source.checkout(repo) as path:
                raise RuntimeError("cancel")
        self.assertFalse(path.parent.exists())
