"""An isolated, local workspace for the organization without the other Studio desks."""

from contextlib import closing
from dataclasses import replace
import os
from pathlib import Path
import shlex
import sqlite3
import stat
from types import SimpleNamespace

from . import local_session, org_growth
from .swarm import DEFAULT_MODELS, _load_catalog


PORT = 8766
DATABASE = "organization.sqlite"
OWNER_SCOPE = replace(local_session.OWNER_SCOPE, label="Organization")
APPLICATION_ID = 0x534F5247  # SORG
_FILES = {DATABASE, DATABASE+"-wal", DATABASE+"-shm", DATABASE+"-journal", "owner.token"}
_INVALID = "Choose an empty folder or an existing standalone Organization workspace for --data."


def default_data():
    return Path.home() / "Library/Application Support/Syscoin Education Studio/Organization"


def workspace(data, sources):
    """Open only a dedicated store. Never bootstrap a normal Studio database here."""
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    if data.is_symlink() or data.stat().st_uid != os.getuid() or data.stat().st_mode & 0o022:
        raise ValueError(_INVALID)
    files = {p.name:p for p in data.iterdir() if p.name != ".DS_Store"}
    if files.keys() - _FILES or (files and DATABASE not in files):
        raise ValueError(_INVALID)
    for entry in files.values():
        info = entry.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o077):
            raise ValueError(_INVALID)
    path = data / DATABASE
    if files:
        try:
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
                if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                    raise ValueError(_INVALID)
        except sqlite3.Error as error:
            raise ValueError(_INVALID) from error
    else:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(path)) as db:
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            db.execute("PRAGMA journal_mode=WAL")
    # The organization runner uses only this small interface. Constructing a
    # full Swarm would initialize campaigns and select the global API provider.
    return SimpleNamespace(db_path=path, catalog=_load_catalog(sources), model_provider="codex",
                           organization_only=True,
                           models=dict.fromkeys(DEFAULT_MODELS,org_growth.MODEL))


def cookie_scope(port):
    # Browsers share cookie names across ports, even for two loopback servers.
    return replace(OWNER_SCOPE, session_cookie=f"syscoin_org_session_{port}",
                   pairing_cookie=f"syscoin_org_pairing_{port}")


def approval_command(code, port, data):
    if data.is_relative_to(Path.home()):
        folder = '"$HOME"/' + shlex.quote(str(data.relative_to(Path.home())))
    else:
        folder = shlex.quote(str(data))
    return f"python3 -m studio.local_session approve {code} --owner --port {port} --data {folder}"


def page(web):
    """Use the shared organization view, replacing links to unrelated desks."""
    template = (web / "organization.html").read_text(encoding="utf-8")
    template = "".join(line for line in template.splitlines(keepends=True) if "data-full-studio" not in line)
    head, _, tail = template.partition("<!-- Studio links -->")
    _, boundary, rest = tail.partition("<!-- /Studio links -->")
    if not boundary:
        raise ValueError("Missing organization navigation.")
    return head + '<span id="organization-only" class="eyebrow">Separate team</span>' + rest
