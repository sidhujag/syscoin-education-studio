"""Owner-only preflight and optional fast-forward of a reviewed, merged Studio fix.

Run python3 -B -m scripts.promote_studio --case N --head FULL_TESTED_SHA.
Add --apply to update the checkout and reload the installed private service.
This never merges a PR, pushes a branch, or changes repository registration.
"""
import argparse
from contextlib import closing
import fcntl
from hashlib import sha1
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import sys
import time
from types import SimpleNamespace
from typing import NamedTuple

from scripts import install_login_service as install
from studio import org_coding, org_engineering as eng, org_meet_console, org_pull, owner
from studio.org_engineering import Refused


REPO = "sidhujag/syscoin-education-studio"
TARGET = "codex/studio-direction"
API = "repos/" + REPO
ROOT = install.ROOT


class Approval(NamedTuple):
    case: int
    head: str
    base: str
    branch: str
    url: str
    receipt: int
    registration: str


def _service(support):
    path = Path.home()/"Library/LaunchAgents"/(install.LABEL+".plist")
    spec = plistlib.loads(path.read_bytes())
    args = spec["ProgramArguments"]
    revision = spec["EnvironmentVariables"]["STUDIO_REVISION"]
    port, data = int(args[4]), Path(args[6])
    if (path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022
            or spec["Label"] != install.LABEL or args[1:4] != ["-m", "studio", "--port"]
            or args[5] != "--data" or not data.is_absolute() or data.resolve() != data
            or not Path(spec["WorkingDirectory"]).resolve().is_relative_to((support/"versions").resolve())
            or not org_pull._SHA.fullmatch(revision) or not 1 <= port <= 65535
            or not install._registered(f"gui/{os.getuid()}/{install.LABEL}")
            or not install._ready(port, revision)):
        raise Refused("Confirm the installed private Studio is running its registered revision.")
    return data, port, revision


def _room(data, port):
    # Bound loopback only, after checking the running service and its installed revision.
    key = data/"owner.token"
    if key.is_symlink() or not key.is_file() or key.stat().st_uid != os.getuid() or key.stat().st_mode & 0o077:
        raise Refused("Check the installed owner's local access file.")
    with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as conn:
        conn.request("GET", "/api/private/organization/room", headers={"Authorization":"Bearer "+owner.token(data)})
        reply = conn.getresponse()
        if reply.status != 200:
            raise Refused("Cannot confirm the installed room is idle.")
        state = json.loads(reply.read(2_000_000))["connector"]
    if (state["active"] is not False or state["state"] not in ("idle", "ended") or state["enabled"] is not False
            or state.get("detail", "").startswith("Checking local voice")
            or state["ready"] is not False or state["rejoin_until"] != 0 or type(state["configured"]) is not bool):
        raise Refused("Stop the organization, close Meet and clear any pending admission or rejoin.")
    if state["configured"] or (data/"meet-connector.json").exists():
        controller = org_meet_console.Controller(SimpleNamespace(db_path=data/"studio.sqlite"))
        controller._clear(controller._api())


def _approval(db, case, head):
    job = org_coding._latest(db, case)
    repo = db.execute("SELECT * FROM org_repositories WHERE name=?", (REPO,)).fetchone()
    if (not job or not repo or job["status"] != "accepted" or job["head"] != head
            or job["repo"] != REPO or job["target"] != TARGET or repo["target"] != TARGET
            or repo["path"] != str(ROOT) or repo["identity"] != eng._repository(ROOT)
            or not org_pull._SHA.fullmatch(job["base"]) or job["base"] == head
            or not org_pull._BRANCH.fullmatch(job["branch"]) or job["branch"] == TARGET
            or not db.execute("SELECT 1 FROM org_code_reviews WHERE job_id=? AND head=? AND decision='accept'",
                              (job["id"], head)).fetchone()):
        raise Refused("Select the exact owner-accepted commit on the registered Studio checkout.")
    # Reuse the existing open-PR receipt check, including the pinned registration,
    # latest case revision, automated test results and hash of the GitHub receipt.
    org_coding.marketing_payload(db, job)
    receipt = eng.summary(db, case)
    if receipt["patch_review"] != "approved" or receipt["ci"] == "failed" or receipt["review"] in (
            "changes_requested", "dismissed"):
        raise Refused("Confirm the latest review and checks are green.")
    return Approval(case, head, job["base"], job["branch"], job["pr_url"], job["receipt_id"], repo["registration"])


def _local(data, case, head):
    with eng._transaction(data/"studio.sqlite") as db:
        if (db.execute("SELECT enabled FROM org_control WHERE id=1").fetchone()[0] != 0
                or db.execute("""SELECT 1 WHERE
                    EXISTS (SELECT 1 FROM org_turns WHERE status IN ('preparing','working')) OR
                    EXISTS (SELECT 1 FROM org_coding WHERE status IN ('queued','working','testing','submitting')) OR
                    EXISTS (SELECT 1 FROM org_questions WHERE status='pending') OR
                    EXISTS (SELECT 1 FROM org_huddles WHERE closed_at IS NULL) OR
                    EXISTS (SELECT 1 FROM org_voice_presence WHERE source='participant' AND state!='ended' AND at>?) OR
                    EXISTS (SELECT 1 FROM runs WHERE status IN ('queued','running')) OR
                    EXISTS (SELECT 1 FROM tasks WHERE status IN ('queued','running')) OR
                    EXISTS (SELECT 1 FROM manager_commissions WHERE status IN ('queued','launching')) OR
                    EXISTS (SELECT 1 FROM outreach_campaigns WHERE status IN ('queued','drafting','checking'))""",
                           (time.time()-30,)).fetchone()):
            raise Refused("Finish active work and stop the organization and meetings before reloading.")
        return _approval(db, case, head)


def _target(merge):
    ref = org_pull._api(ROOT, API+"/git/ref/heads/"+TARGET)
    if (ref["ref"] != "refs/heads/"+TARGET or ref["object"]["type"] != "commit"
            or ref["object"]["sha"] != merge):
        raise Refused("The remote target no longer points to this exact merge.")


def _merged(job):
    number = int(job.url.rsplit("/", 1)[1])
    pr = org_pull._api(ROOT, f"{API}/pulls/{number}")
    merge = pr["merge_commit_sha"]
    if (pr["merged"] is not True or pr["state"] != "closed" or pr["draft"] is not False
            or not org_pull._SHA.fullmatch(merge) or pr["html_url"] != job.url or pr["number"] != number
            or not org_pull._same_repo(pr["head"]["repo"], REPO) or pr["head"]["ref"] != job.branch
            or pr["head"]["sha"] != job.head or not org_pull._same_repo(pr["base"]["repo"], REPO)
            or pr["base"]["ref"] != TARGET or pr["base"]["sha"] != job.base):
        raise Refused("GitHub did not confirm this exact merged Studio pull request.")
    tested = org_pull._api(ROOT, API+"/git/commits/"+job.head)
    landed = org_pull._api(ROOT, API+"/git/commits/"+merge)
    tree = tested["tree"]["sha"]
    if (tested["sha"] != job.head or landed["sha"] != merge or not org_pull._SHA.fullmatch(tree)
            or landed["tree"]["sha"] != tree or [p["sha"] for p in tested["parents"]] != [job.base]
            or [p["sha"] for p in landed["parents"]] not in ([job.base], [job.base, job.head])):
        raise Refused("The merge does not preserve the tested tree and registered base.")
    _target(merge)
    return merge, tree


def _clean():
    org_pull.verify_origin(ROOT, REPO)
    if (eng._git(ROOT, "symbolic-ref", "HEAD").strip() != ("refs/heads/"+TARGET).encode()
            or eng._git(ROOT, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")):
        raise Refused("Use a clean Studio checkout on the registered target branch.")
    return eng._head(ROOT)


def _files(folder, revision):
    """The installer copies directories, so also detect ignored or transformed files."""
    expected = {}
    for record in eng._git(ROOT, "ls-tree", "-rz", revision, "--", *install.FOLDERS).split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            mode, kind, oid = meta.split()
            if kind != b"blob" or mode not in (b"100644", b"100755"):
                raise Refused("Install only ordinary tracked files.")
            expected[os.fsdecode(name)] = (mode == b"100755", oid.decode())
    for name in install.FOLDERS:
        root = folder/name
        if root.is_symlink() or not root.is_dir():
            raise Refused("The Studio runtime folder is incomplete.")
        for path in root.rglob("*"):
            if path.is_symlink():
                raise Refused("Remove links from the Studio runtime folders.")
            if path.is_dir() or (folder == ROOT and ("__pycache__" in path.parts or path.suffix == ".pyc")):
                continue
            key = path.relative_to(folder).as_posix()
            if key not in expected or not path.is_file():
                raise Refused("Unexpected file in a Studio runtime folder.")
            raw = path.read_bytes()
            if expected.pop(key) != (bool(path.stat().st_mode & 0o100), sha1(b"blob %d\0"%len(raw)+raw).hexdigest()):
                raise Refused("A Studio runtime file differs from the approved commit.")
    if expected:
        raise Refused("A tracked Studio runtime file is missing.")


def _fetch(merge):
    # A literal GitHub URL and object ID. No branch update, checkout or push.
    org_pull._run(ROOT, ["git", "-c", "core.hooksPath="+os.devnull, "-c", "http.followRedirects=false",
                         "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                         "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                         "https://github.com/"+REPO+".git", merge])


def promote(case, head, *, apply=False):
    if (type(case) is not int or not 0 < case < 2**63 or not isinstance(head, str)
            or not org_pull._SHA.fullmatch(head) or type(apply) is not bool):
        raise Refused("Supply a case ID and the full tested commit SHA.")
    support = Path.home()/"Library/Application Support/Syscoin Education Studio"
    service = _service(support)
    data, port, base = service
    job = _local(data, case, head)
    if job.base != base:
        raise Refused("The running Studio must match the registered pre-update pin.")
    with install._idle(data):
        _room(data, port)
    merge, tree = _merged(job)
    current = _clean()
    # An installer rollback leaves the clean checkout at the merge. Permit a
    # retry only for that same merge while the previous service remains active.
    if current not in (base, merge):
        raise Refused("The checkout has moved away from the approved base.")
    _files(ROOT, current)
    if not apply:
        return merge

    def guard():
        if _service(support) != service or _local(data, case, head) != job:
            raise Refused("The installed service or approval changed.")
        _room(data, port)

    def before_stop(installed_data, staged):
        _target(merge)
        gate = staged/install.INSTALL_GATE
        if (installed_data != data or _clean() != merge or staged.is_symlink()
                or staged.parent.resolve() != (support/"versions").resolve() or
                set(p.name for p in staged.iterdir()) != {*install.FOLDERS, install.INSTALL_GATE}
                or gate.is_symlink() or not gate.is_file() or gate.read_bytes() != b""):
            raise Refused("The staged Studio or its destination changed.")
        _files(staged, merge)
        guard()

    with (support/"install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if current != merge:
            _fetch(merge)
        if eng._git(ROOT, "rev-parse", "--verify", merge+"^{tree}").strip().decode() != tree:
            raise Refused("The fetched merge has a different tree.")
        eng._git(ROOT, "merge-base", "--is-ancestor", base, merge)
        _target(merge)
        with install._idle(data):
            guard()
            if _clean() != current:
                raise Refused("The checkout changed during verification.")
            if current != merge:
                eng._git(ROOT, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", merge)
            if _clean() != merge:
                raise Refused("The checkout did not fast-forward to the confirmed merge.")
            _files(ROOT, merge)
        install._install(SimpleNamespace(port=None, provider=None), support, before_stop=before_stop)
    return merge


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--case", type=int, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--apply", action="store_true", help="Fast-forward and reload after verification")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        parser.error("Use the Mac running the private Studio login service.")
    try:
        merge = promote(args.case, args.head, apply=args.apply)
    except (Refused, RuntimeError, org_meet_console.SetupError) as error:
        parser.error(str(error))
    except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError, sqlite3.Error):
        parser.error("Could not verify a required Studio, Meet, GitHub or installer record. No retry was attempted.")
    print(("Reloaded" if args.apply else "Verified for reload") + " Studio at " + merge)


if __name__ == "__main__":
    main()
