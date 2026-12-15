"""A scripted GitHub service and throwaway local Git objects. No account or network."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

from studio import org_engineering as eng, org_patch, org_pull as pull


REPO = "example/fixture"
REMOTE = f"https://github.com/{REPO}.git"
BRANCH = "codex/studio-case-7"
TITLE = "Correct the example"
BODY = "The focused example now passes.\n\nTests ran locally."
OTHER = "b" * 40


class GitHubTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root), "GH_TOKEN": "dummy",
                                                   "GITHUB_TOKEN": "dummy", "STUDIO_MODEL_PROVIDER": "test"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.work = self.root / "worker checkout"
        self.work.mkdir()
        self.git(self.work, "init", "--quiet", "-b", "main")
        self.earlier = self.commit("earlier")
        self.base = self.commit("base")
        self.head = self.commit("tested")
        self.repo = REPO
        self.target = self.base
        self.ref = None
        self.prs = []
        self.events = []
        self.uncertain = set()
        self.after_push = None
        self.server = None
        self.original_run = pull._run
        self.enterContext(patch.object(pull, "_run", side_effect=self.transport))

    def git(self, cwd, *args):
        # No SSH/HTTP transports are available, even on an accidental real command.
        return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                               "-c", "core.hooksPath=" + os.devnull, *args], cwd=cwd,
                              env={**eng._environment(), "GIT_ALLOW_PROTOCOL": "file"},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout.decode().strip()

    def commit(self, name):
        (self.work / "sample.txt").write_text(name)
        self.git(self.work, "add", "sample.txt")
        self.git(self.work, "commit", "--quiet", "-m", name)
        return self.git(self.work, "rev-parse", "HEAD")

    def submit(self, **kwargs):
        opts = dict(repo=REPO, branch=BRANCH, target="main", base=self.base, head=self.head,
                    title=TITLE, body=BODY, guard=lambda: self.events.append("guard"))
        return pull.submit(self.work, **{**opts, **kwargs})

    def pr(self):
        data = {"full_name": REPO}
        return {"number": 42, "html_url": f"https://github.com/{REPO}/pull/42",
                "head": dict(repo=data, ref=BRANCH, sha=self.head), "base": dict(repo=data, ref="main", sha=self.base),
                "state": "open", "draft": False}

    def write(self, kind):
        self.assertEqual(self.events[-1], "guard")
        self.events.append(kind)

    def transport(self, root, args, data=None):
        if args == ["git", "init", "--bare", "--quiet", "--template="]:
            return self.original_run(root, args)
        if args[0] == "git":
            self.assertIn(REMOTE, args)
            self.assertIn("http.followRedirects=false", args)
            self.assertIn("credential.helper=!gh auth git-credential", args)
            self.assertFalse(any(x.startswith(("--force", "+")) for x in args))
            if "push" in args:
                self.assertEqual(args[-2:], [REMOTE, f"{self.head}:refs/heads/{BRANCH}"])
                self.write("push")
                if self.after_push:
                    self.after_push()
                self.ref = self.head
            else:
                self.assertIn("ls-remote", args)
                self.events.append("refs")
            if self.server:
                # Substitute a file-only server before invoking either Git command.
                argv = [self.server.as_uri() if s == REMOTE else s for s in args]
                argv[argv.index("credential.helper=!gh auth git-credential")] = "credential.helper="
                result = subprocess.run(argv, cwd=root, env={**eng._environment(), "GIT_ALLOW_PROTOCOL": "file"},
                                        capture_output=True)
                if result.returncode:
                    raise pull._Unavailable("local Git handoff declined")
                return result.stdout
            if "push" in args:
                if "push" in self.uncertain:
                    raise pull._Unavailable("lost push acknowledgment")
                return b""
            result = f"{self.target}\trefs/heads/main\n"
            if self.ref:
                result += f"{self.ref}\trefs/heads/{BRANCH}\n"
            return result.encode()
        self.assertEqual(args[:5], ["gh", "api", "--hostname", "github.com", "--method"])
        method, endpoint = args[5:7]
        if method == "POST":
            self.assertEqual(args[6:], ["repos/" + REPO + "/pulls", "--input", "-"])
            self.assertEqual(json.loads(data), dict(title=TITLE, body=BODY, head=BRANCH, base="main", draft=False))
            self.write("post")
            self.prs.append(self.pr())
            if "post" in self.uncertain:
                raise pull._Unavailable("lost PR acknowledgment")
            return json.dumps(self.prs[0]).encode()
        self.assertEqual(method, "GET")
        self.events.append("read")
        if endpoint == "repos/" + REPO:
            return json.dumps({"full_name": self.repo}).encode()
        path, query = endpoint.split("?")
        self.assertEqual(path, "repos/" + REPO + "/pulls")
        self.assertEqual(parse_qs(query), {"state": ["all"], "head": ["example:" + BRANCH], "per_page": ["2"]})
        return json.dumps(self.prs).encode()

    def test_lost_push_and_pr_receipts_reconcile_once_across_replays(self):
        self.uncertain = {"push", "post"}
        expected = dict(url=self.pr()["html_url"], number=42, head=self.head)
        self.assertEqual(self.submit(), expected)
        self.assertEqual(self.submit(), expected)
        self.assertEqual((self.events.count("push"), self.events.count("post")), (1, 1))

    def test_guard_halts_each_write_and_retry_resumes_at_confirmed_ref(self):
        def stop():
            if "read" in self.events:
                raise RuntimeError("Stopped")
        with self.assertRaisesRegex(RuntimeError, "Stopped"):
            self.submit(guard=stop)
        self.assertNotIn("push", self.events)

        def after_branch():
            if self.ref:
                raise RuntimeError("Stopped")
            self.events.append("guard")
        with self.assertRaisesRegex(RuntimeError, "Stopped"):
            self.submit(guard=after_branch)
        self.assertNotIn("post", self.events)
        self.assertEqual(self.submit()["number"], 42)
        self.assertEqual((self.events.count("push"), self.events.count("post")), (1, 1))

    def test_stale_target_or_conflicting_ref_never_gets_updated(self):
        for repo, target, ref in (("other/fixture", self.base, None), (REPO, OTHER, None),
                                  (REPO, self.base, self.base), (REPO, self.base, OTHER)):
            self.repo, self.target, self.ref = repo, target, ref
            with self.subTest(repo=repo, target=target, ref=ref), self.assertRaises(eng.Refused):
                self.submit()
        self.assertNotIn("push", self.events)
        self.assertNotIn("post", self.events)

    def test_base_moves_during_push(self):
        self.after_push = lambda: setattr(self, "target", OTHER)
        with self.assertRaises(eng.Refused):
            self.submit()
        self.assertNotIn("post", self.events)

    def test_inconsistent_or_historical_pr_never_creates_another(self):
        pr = self.pr()
        for change in ({"state": "closed"}, {"draft": True}, {"number": True},
                       {"html_url": "https://example.invalid/not-github"},
                       {"head": {**pr["head"], "repo": {"full_name": "other/fixture"}}},
                       {"head": {**pr["head"], "sha": OTHER}}, {"base": {**pr["base"], "ref": "other"}},
                       {"base": {**pr["base"], "sha": OTHER}}):
            self.prs = [{**pr, **change}]
            with self.subTest(change=change), self.assertRaises(eng.Refused):
                self.submit()
        self.prs = [pr, pr]
        with self.assertRaises(eng.Refused):
            self.submit()
        self.assertNotIn("push", self.events)
        self.assertNotIn("post", self.events)

    def test_repo_branch_and_single_parent_are_checked_before_contact(self):
        for overrides in (dict(repo="https://github.com/example/fixture"), dict(repo="a/b/c"),
                          dict(branch="main"), dict(branch="codex/studio-x:main"), dict(target="--all"),
                          dict(target=BRANCH), dict(base=self.earlier), dict(head=OTHER)):
            with self.subTest(overrides=overrides), self.assertRaises(eng.Refused):
                self.submit(**overrides)
        self.assertFalse(self.events)

    def test_origin_fetch_and_push_must_both_match(self):
        self.git(self.work, "remote", "add", "origin", "git@github.com:Example/fixture.git")
        pull.verify_origin(self.work, REPO)
        self.git(self.work, "remote", "set-url", "--push", "origin", REMOTE)
        pull.verify_origin(self.work, REPO)
        for url in ("https://github.com.example.invalid/example/fixture", "https://github.com/other/fixture",
                    "https://dummy@github.com/example/fixture"):
            self.git(self.work, "remote", "set-url", "--push", "origin", url)
            with self.assertRaises(eng.Refused):
                pull.verify_origin(self.work, REPO)
        self.git(self.work, "remote", "set-url", "--push", "origin", REMOTE)
        self.git(self.work, "remote", "set-url", "--add", "--push", "origin", REMOTE)
        with self.assertRaises(eng.Refused):
            pull.verify_origin(self.work, REPO)

    def test_client_does_not_inherit_studio_or_token_overrides(self):
        with patch("subprocess.run", side_effect=subprocess.CalledProcessError(
                1, ["private"], stderr=b"dummy")) as run, self.assertRaises(eng.Refused) as failure:
            self.original_run(self.root, ["gh", "api", "mock"])
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "STUDIO_MODEL_PROVIDER"} & run.call_args.kwargs["env"].keys())
        self.assertNotIn("dummy", str(failure.exception))

    def shallow_worker(self):
        self.server = self.root / "service.git"
        self.git(self.work, "branch", "approved", self.base)
        self.git(self.root, "init", "--bare", "-q", "-b", "main", str(self.server))
        self.git(self.server, "fetch", "-q", self.work.as_uri(), "refs/heads/approved:refs/heads/main")
        original = self.work
        self.work = self.root / "shallow worker"
        org_patch.checkout(original, self.base, self.work)
        changes = [{"path": "sample.txt", "before": "base", "content": "new tested change"}]
        self.head = org_patch.commit(self.work, self.base, changes, subject=TITLE)

    def test_shallow_worker_submits_only_tested_head_to_file_only_server(self):
        self.shallow_worker()
        self.assertEqual(self.git(self.work, "rev-list", "--count", "HEAD"), "2")
        self.assertEqual(self.submit()["head"], self.head)
        self.assertEqual(self.git(self.server, "rev-list", BRANCH).splitlines(), [self.head, self.base, self.earlier])
        self.assertEqual(self.git(self.server, "rev-parse", "main"), self.base)
        self.assertEqual(self.git(self.server, "rev-parse", "--is-shallow-repository"), "false")
        self.assertEqual(self.git(self.work, "remote"), "")

    def test_branch_created_just_before_push_is_never_fast_forwarded(self):
        self.shallow_worker()
        self.after_push = lambda: self.git(self.server, "update-ref", "refs/heads/" + BRANCH, self.base)
        with self.assertRaisesRegex(eng.Refused, "different commit"):
            self.submit()
        self.assertEqual(self.git(self.server, "rev-parse", BRANCH), self.base)
        self.assertNotIn("post", self.events)
