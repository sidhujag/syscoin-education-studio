"""Owner-pinned public GitHub sources for the hosted coding worker."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import time

from . import cloud_snapshot, org_coding, org_engineering as eng, org_store
from .org_engineering import Refused


_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")

def _check_repo(repo):
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or repo.lower().endswith((".", ".git")):
        raise Refused("Use a GitHub owner/repository name.")


_PIN = re.compile(r"[0-9a-f]{40}")
_CONFIG = "Set CLOUD_REPOSITORIES to unique owner/repository names pinned to full GitHub commit IDs."
_STALE = "The approved GitHub source changed. Review the repository and commit again."
_FETCH = "Could not load the pinned public GitHub commit."
_SIZE = "Choose a smaller public source repository."
_SECONDS = 120
_MAX_DISK = eng._MAX_TREE + 32 * 1024 * 1024
_MAX_LIST = 16 * 1024 * 1024

# Apply the hard file limit in an isolated child, never with preexec_fn in a
# multithreaded worker. Git and its transport helpers inherit the same limit.
_LIMIT = """import os, resource, sys
limit = int(sys.argv[1])
hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
if hard != resource.RLIM_INFINITY:
    limit = min(limit, hard)
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
os.execvp("git", ["git", *sys.argv[2:]])
"""


def _url(name):
    return f"https://github.com/{name}.git"


def _registrations():
    from . import cloud_profiles
    value = os.environ.get("CLOUD_REPOSITORIES", "")
    if not value:
        cloud_profiles.configured(())
        return {}
    rows, seen = {}, set()
    for item in value.split(","):
        name, _, base = item.strip().partition("@")
        _check_repo(name)
        if not _PIN.fullmatch(base) or name.lower() in seen:
            raise Refused(_CONFIG)
        seen.add(name.lower())
        identity = sha256(_url(name.lower()).encode("ascii")).hexdigest()
        registration = sha256(f"cloud-v1:{identity}:{base}".encode("ascii")).hexdigest()[:32]
        # No remote branch or PR permission is implied by a commit pin.
        rows[name] = dict(name=name, path="cloud", identity=identity, base=base, target=base,
                          can_submit=0, registration=registration, runner="")
    for name, runner in cloud_profiles.configured(rows).items():
        row = rows[name]
        row.update(runner=runner,registration=sha256(
            f"cloud-native-v1:{row['identity']}:{row['base']}:{runner}".encode()).hexdigest()[:32])
    return rows


def configured():
    try:
        return bool(_registrations() or cloud_snapshot.available(os.getenv("VERCEL_DEPLOYMENT_ID")))
    except Refused:
        return False


def allowed(repo):
    """Require a full registry row and the current deployment's matching pin."""
    try:
        if repo["path"]=="deployment":
            return cloud_snapshot.allowed(repo)
        row = _registrations()[repo["name"]]
        return all(repo[key] == value for key, value in row.items())
    except (Refused, KeyError, IndexError, TypeError):
        return False


def _retire_assignments(db, changed):
    """Revoke the old leases without moving an approval onto a different commit."""
    from . import cloud_background, cloud_pull, org_initiative
    now = int(time.time())
    cloud_pull.retire(db,changed,now)
    org_initiative.retire(db,changed)
    for job in db.execute("""SELECT * FROM org_coding
            WHERE status IN ('queued','working','testing','submitting')""").fetchall():
        if job["repo"] not in changed:
            continue
        uncertain = org_coding.unconfirmed(job)
        status = "uncertain" if uncertain else "stale"
        detail = ("Repository registration changed. Verify the previous handoff before retrying."
                  if uncertain else "Repository registration changed. Review the original assignment before restarting.")
        db.execute("""UPDATE org_coding SET status=?,detail=?,updated_at=?,lease=?,deadline=? WHERE id=?""",
                   (status, detail, now, job["lease"] if uncertain else "",
                    job["deadline"] if uncertain else 0, job["id"]))
        # Leave paid turns and their response IDs available for late accounting.
        # The old lease can no longer start a request or apply its result.
        db.execute("""UPDATE org_turns SET status='interrupted',finished_at=?,result=?
                      WHERE id=? AND member_id=? AND status='preparing' AND charged=0""",
                   (now,detail,job["turn_id"],job["engineer_id"]))
        org_store.event(db, now, "studio", "case", f"Engineering job #{job['id']} needs review",
                        detail, peer=job["lead"], notify=True, attention=True)
    cloud_background.clear(db)


def configure(swarm, *, epoch=None):
    """Return None if a worker lost authority before its registry write."""
    from . import org_capacity, org_runtime
    with org_store.database(swarm.db_path, write=True) as db:
        current = {row["name"]: dict(row) for row in db.execute("SELECT * FROM org_repositories")}
        # Check the exact Start inside the writer lock. During a rolling deploy
        # either worker can still be alive, including after an owner Stop.
        if epoch is not None and epoch != org_store.settings(db)["epoch"]:
            return None
        pin = org_capacity._row(db)
        if epoch is not None or (pin and pin["deployment"]):
            # Only a never-started, empty registry can bootstrap before Start.
            if not org_runtime.api_authorized(db, swarm) and (current or org_runtime._api_pin(db)):
                return None
        desired = _registrations()
        # The owner imports a private deployment pin separately. Keep it
        # through rolling restarts so pending work cannot be silently retargeted.
        if (source:=current.get(cloud_snapshot.REPO)) and source["path"]=="deployment":
            desired[cloud_snapshot.REPO]=source
            current.pop(cloud_snapshot.REPO)
        if any(row["path"] != "cloud" for row in current.values()):
            raise Refused("Use a dedicated hosted workspace without local repository registrations.")
        if source and source["path"]=="deployment":
            current[cloud_snapshot.REPO]=source
        changed = {name for name in current.keys() | desired.keys() if current.get(name) != desired.get(name)}
        if changed:
            _retire_assignments(db, changed)
        for name in sorted(changed):
            if name in desired:
                db.execute("""INSERT OR REPLACE INTO org_repositories
                              (name,path,identity,base,target,can_submit,registration,runner)
                              VALUES(:name,:path,:identity,:base,:target,:can_submit,:registration,:runner)""",
                           desired[name])
            else:
                db.execute("DELETE FROM org_repositories WHERE name=?", (name,))
        return org_coding.repositories(db)


def verify(repo, source):
    """Recheck the pin locally and return the logical repository digest for a receipt."""
    if not allowed(repo):
        raise Refused(_STALE)
    eng._repository(source)
    if eng._head(source) != repo["base"]:
        raise Refused(_STALE)
    return repo["identity"]


def _disk_limit(root):
    total = 0
    for path in root.rglob("*"):
        try:
            total += path.lstat().st_size
        except FileNotFoundError:
            continue  # Git can rename a lock file while the fetch is running.
        if total > _MAX_DISK:
            raise Refused(_SIZE)


def _git(source, deadline, *args, capture=False):
    root = source.parent
    env = eng._environment()
    env.update(HOME=str(root), TMPDIR=str(root), XDG_CONFIG_HOME=str(root),
               GIT_ALLOW_PROTOCOL="https" if args[0] == "fetch" else "",
               GIT_CEILING_DIRECTORIES=str(root), GIT_ATTR_NOSYSTEM="1", GIT_PROTOCOL_FROM_USER="0")
    cmd = [sys.executable, "-I", "-B", "-S", "-c", _LIMIT, str(_MAX_LIST if capture else eng._MAX_TREE),
           "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
           "-c", "credential.helper=", "-c", "http.followRedirects=false", "-c", "http.proxy=",
           "-c", "submodule.recurse=false", "-c", "fetch.fsckObjects=true",
           "-c", "fetch.unpackLimit=1", "-c", "gc.auto=0", *args]
    with TemporaryFile(dir=root) as output, subprocess.Popen(
            cmd, cwd=source, env=env, stdin=subprocess.DEVNULL, start_new_session=True,
            stdout=output if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Refused(_FETCH)
                try:
                    status = proc.wait(timeout=min(remaining, 0.2))
                except subprocess.TimeoutExpired:
                    _disk_limit(root)
                    continue
                if status:
                    raise Refused(_FETCH)
                _disk_limit(root)
                break
        except BaseException:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            raise
        if capture:
            output.seek(0)
            return output.read()


def _prepare(source, name, base):
    deadline = time.monotonic() + _SECONDS
    _git(source, deadline, "init", "--quiet", "--template=", "--object-format=sha1")
    _git(source, deadline, "fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules",
         "--no-write-fetch-head", "--no-auto-maintenance", "--no-write-commit-graph", _url(name), base)
    if _git(source, deadline, "cat-file", "-t", base, capture=True).strip() != b"commit":
        raise Refused(_FETCH)
    # Inspect object metadata only. No checkout filters, project code or
    # submodules run here. org_patch materializes a separate verified tree.
    listing = _git(source, deadline, "ls-tree", "-rzl", base, capture=True)
    size = 0
    for index, record in enumerate(listing.rstrip(b"\0").split(b"\0")):
        meta, _, name = record.partition(b"\t")
        fields = meta.split()
        if (len(fields) != 4 or fields[0] not in (b"100644", b"100755") or fields[1] != b"blob"
                or not fields[3].isdigit() or any(p in (b"", b".", b"..", b".git") for p in name.lower().split(b"/"))):
            raise Refused("Use a regular Git tree without links or submodules.")
        size += int(fields[3])
        if index >= 50000 or size > eng._MAX_TREE:
            raise Refused(_SIZE)
    _git(source, deadline, "update-ref", "--no-deref", "HEAD", base)


@contextmanager
def checkout(repo, *, unpack=None):
    """Yield a temporary object source for org_patch.checkout, never a live working tree."""
    if not allowed(repo):
        raise Refused(_STALE)
    with TemporaryDirectory(prefix="studio-source-") as folder:
        source = Path(folder).resolve() / "source"
        try:
            source.mkdir(mode=0o700)
            if repo["path"]=="deployment":
                if not unpack:
                    raise Refused(_STALE)
                unpack(repo,source)
            else:
                _prepare(source, repo["name"], repo["base"])
            verify(repo, source)
        except (OSError, subprocess.SubprocessError):
            raise Refused(_FETCH) from None
        yield source
