"""Create one reviewed GitHub branch and a ready-for-review PR for a tested Studio commit."""

import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Callable
from urllib.parse import urlencode

from .org_engineering import Refused, _environment, _git, _head, _repository


_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
_BRANCH = re.compile(r"codex/studio-[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
_TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,159}")
_SHA = re.compile(r"[0-9a-f]{40}")


def _check_repo(repo):
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or repo.lower().endswith((".", ".git")):
        raise Refused("Use a GitHub owner/repository name.")


def verify_origin(repo_path: Path, repo: str) -> None:
    """Check both effective addresses of the trusted checkout, including any push override."""
    _check_repo(repo)
    _repository(repo_path)
    allowed = {(prefix + repo + suffix).lower().encode("ascii")
               for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
               for suffix in ("", ".git", "/", ".git/")}
    for options in ((), ("--push",)):
        urls = _git(repo_path, "remote", "get-url", *options, "--all", "origin").splitlines()
        if len(urls) != 1 or urls[0].lower() not in allowed:
            raise Refused("Check the approved checkout's GitHub origin and push destination.")


def _pin(work, base, head):
    if _head(work) != head:
        raise Refused("The tested checkout changed before submission.")
    header = _git(work, "cat-file", "commit", head).split(b"\n\n", 1)[0]
    parents = [line for line in header.splitlines() if line.startswith(b"parent ")]
    if parents != [b"parent " + base.encode("ascii")]:
        raise Refused("Submit a single tested commit directly on the approved base.")


class _Unavailable(Refused):
    """Only a transport failure can trigger a read-only reconciliation."""


def _run(root, args, data=None):
    # Never copy Studio credentials or Git overrides into the client environment.
    env = {**_environment(), "PATH": os.defpath + ":/opt/homebrew/bin:/usr/local/bin",
           "HOME": str(Path.home()), "GIT_ALLOW_PROTOCOL": "https", "GH_HOST": "github.com",
           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_PAGER": "cat"}
    if os.getenv("GH_CONFIG_DIR"):
        env["GH_CONFIG_DIR"] = os.environ["GH_CONFIG_DIR"]
    try:
        return subprocess.run(args, cwd=root, env=env, input=data or b"", stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        raise _Unavailable("GitHub operation unconfirmed. Check the branch and PR before retrying.") from None


def _api(root, endpoint, payload=None):
    args = ["gh", "api", "--hostname", "github.com", "--method", "GET" if payload is None else "POST", endpoint]
    data = None
    if payload is not None:
        args.extend(["--input", "-"])
        data = json.dumps(payload).encode()
    try:
        return json.loads(_run(root, args, data))
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        raise _Unavailable("GitHub returned an unreadable receipt. Recheck before retrying.") from None


def _transport(work, root, branch, base, head):
    # Only share objects. In particular, no remote aliases, URL rewrites, hooks,
    # credential helpers or push settings are imported from the tested checkout.
    objects = _git(work, "rev-parse", "--git-path", "objects").removesuffix(b"\n")
    objects = os.fsencode((work / os.fsdecode(objects)).resolve(strict=True))
    if b"\n" in objects or b"\r" in objects:
        raise Refused("Use an ordinary Git object directory.")
    _run(root, ["git", "init", "--bare", "--quiet", "--template="])
    (root / "objects/info/alternates").write_bytes(objects + b"\n")
    # A worker can have just the tested commit and its base. Do not walk
    # beyond the base, which must already be the remote target tip.
    if _git(work, "rev-parse", "--is-shallow-repository").strip() == b"true":
        (root / "shallow").write_text(base + "\n", encoding="ascii")
    # A plain non-force push could fast-forward a branch that appeared after
    # ls-remote. Require creation in the actual push advertisement as well.
    hooks = root / "guards"
    hooks.mkdir()
    hook = hooks / "pre-push"
    hook.write_text(f"""#!/bin/sh
read -r source sha ref old || exit 1
[ "$sha" = '{head}' ] && [ "$ref" = 'refs/heads/{branch}' ] && [ "$old" = '{"0"*40}' ] || exit 1
! read -r extra
""")
    hook.chmod(0o700)
    return ["git", "-c", f"core.hooksPath={hooks}", "-c", "http.followRedirects=false",
            "-c", "credential.helper=!gh auth git-credential"]


def _same_repo(data, repo):
    name = data.get("full_name") if isinstance(data, dict) else None
    return isinstance(name, str) and name.lower() == repo.lower()


def _receipt(pr, repo, branch, target, base, head):
    def matches(side, ref, sha):
        return (isinstance(side, dict) and _same_repo(side.get("repo"), repo)
                and side.get("ref") == ref and side.get("sha") == sha)

    number = pr.get("number") if isinstance(pr, dict) else None
    url = f"https://github.com/{repo}/pull/{number}"
    if (type(number) is not int or number < 1 or not isinstance(pr.get("html_url"), str)
            or pr["html_url"].lower() != url.lower() or pr.get("state") != "open" or pr.get("draft") is not False
            or not matches(pr.get("head"), branch, head) or not matches(pr.get("base"), target, base)):
        raise Refused("The GitHub PR is closed, a draft or does not match the tested revision.")
    return {"url": url, "number": number, "head": head}


def submit(work: Path, *, repo: str, branch: str, target: str, base: str, head: str,
           title: str, body: str, guard: Callable[[], None]) -> dict:
    """Resume from the remote ref and PR. Never update a branch, reopen a PR or merge."""
    _check_repo(repo)
    if (not all(isinstance(x, str) for x in (branch, target, base, head, title, body))
            or not _SHA.fullmatch(base) or not _SHA.fullmatch(head) or base == head
            or not _BRANCH.fullmatch(branch) or not _TARGET.fullmatch(target) or target == branch
            or any(".." in ref or any(not part or part.startswith(".") or part.endswith((".", ".lock"))
                                      for part in ref.split("/")) for ref in (target, branch))
            or not title.strip() or len(title) > 256 or not title.isprintable()
            or not body.strip() or len(body) > 65536 or "\0" in body or not callable(guard)):
        raise Refused("Check the GitHub branch, target, tested commit and PR text.")
    _repository(work)
    _pin(work, base, head)
    remote = f"https://github.com/{repo}.git"
    source, dest = "refs/heads/" + branch, "refs/heads/" + target
    endpoint = f"repos/{repo}"
    pulls = endpoint + "/pulls"
    query = urlencode({"state": "all", "head": repo.split("/")[0] + ":" + branch, "per_page": 2})
    with TemporaryDirectory(prefix="studio-pr-") as folder:
        root = Path(folder).resolve()
        git = _transport(work, root, branch, base, head)

        def pushed():
            rows = _run(root, [*git, "ls-remote", "--refs", remote, dest, source]).splitlines()
            if rows == [f"{base}\t{dest}".encode()]:
                return False
            if sorted(rows) == sorted([f"{base}\t{dest}".encode(), f"{head}\t{source}".encode()]):
                return True
            raise Refused("The GitHub target moved or the Studio branch has a different commit.")

        def existing():
            rows = _api(root, pulls + "?" + query)
            if not isinstance(rows, list) or len(rows) > 1:
                raise Refused("The GitHub PR history is ambiguous. Review the Studio branch.")
            return _receipt(rows[0], repo, branch, target, base, head) if rows else None

        guard()
        if not _same_repo(_api(root, endpoint), repo):
            raise Refused("The GitHub repository has moved or changed.")
        prior = existing()
        present = pushed()
        if prior and not present:
            raise Refused("The open PR no longer has its tested branch.")
        if not present:
            _pin(work, base, head)
            guard()
            try:
                _run(root, [*git, "push", "--porcelain", remote, f"{head}:{source}"])
            except _Unavailable:
                pass  # A lost push acknowledgement is resolved by the actual remote ref.
            if not pushed():
                raise _Unavailable("GitHub did not confirm the tested branch.")
            prior = existing()
        if prior:
            return prior
        _pin(work, base, head)
        if not pushed():
            raise Refused("The tested branch no longer exists.")
        guard()
        try:
            pr = _api(root, pulls, dict(title=title, body=body, head=branch, base=target, draft=False))
            receipt = _receipt(pr, repo, branch, target, base, head)
        except _Unavailable:
            receipt = existing()  # Never replay the POST on an uncertain response.
        if not receipt or not pushed():
            raise _Unavailable("GitHub did not confirm a matching ready-for-review PR.")
        return receipt
