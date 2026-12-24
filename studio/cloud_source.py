"""Verify historical repository pins without fetching or registering sources."""

from hashlib import sha256
import os
import re

from . import cloud_snapshot
from .org_engineering import Refused


_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")

def _check_repo(repo):
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or repo.lower().endswith((".", ".git")):
        raise Refused("Use a GitHub owner/repository name.")


_PIN = re.compile(r"[0-9a-f]{40}")
_CONFIG = "Set CLOUD_REPOSITORIES to unique owner/repository names pinned to full GitHub commit IDs."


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
