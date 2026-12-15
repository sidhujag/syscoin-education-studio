"""Offline, digest-bound archival of untouched legacy GitHub review requests."""

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
from hmac import compare_digest
from itertools import groupby, islice
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

from . import attention, preview_review, triage


MAX_BATCH = 500
_NOTIFICATION = """CREATE TABLE private_notification (
    slot INTEGER PRIMARY KEY, revision INTEGER NOT NULL, attempted_at INTEGER NOT NULL)"""


class Refused(Exception):
    """Only static, content-free messages may be returned to the operator."""


def _identity(path, *, write=False):
    if not path.is_absolute() or not path.name.endswith(".triage.sqlite3") or path.resolve(strict=True) != path:
        raise Refused("Supply the absolute path of a local private Inbox database.")
    folder, info = path.parent.stat(), path.lstat()
    if (folder.st_uid != os.getuid() or folder.st_mode & 0o022
            or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or not info.st_mode & 0o400 or write and not info.st_mode & 0o200):
        raise Refused("Check the private file and directory ownership and permissions.")
    return info.st_dev, info.st_ino


def _closed(path):
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm")):
        raise Refused("Use a closed, checkpointed database without SQLite sidecars.")
    # Reject WAL before a writable connection can create shared memory.
    with path.open("rb") as f:
        header = f.read(20)
    if header[:16] != b"SQLite format 3\0" or header[18:] != b"\x01\x01":
        raise Refused("A closed SQLite database in rollback journal mode is required.")


def _schema(db):
    return {(kind, name, table, " ".join((sql or "").split())) for kind, name, table, sql in
            db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master")}


def _validate(db):
    # Compare against the application's own definitions. Never replay input
    # DDL or initialize, migrate or mirror the supplied store.
    with closing(sqlite3.connect(":memory:")) as expected:
        expected.executescript(triage.SCHEMA + attention.DDL)
        required = {obj for obj in _schema(expected) if obj[1] != "owner_actions_item"}
        expected.executescript(preview_review.DDL + _NOTIFICATION)
        actual = _schema(db)
        if (not required <= actual <= _schema(expected)
                or db.execute("PRAGMA application_id").fetchone()[0] != 0
                or db.execute("PRAGMA user_version").fetchone()[0] != 0):
            raise Refused("Unsupported private schema.")
    if (db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise Refused("The private database failed an integrity check.")
    # The older enrichment worker retained code_deadline on completion.
    # Preserve that historical deadline and its completed metadata. A
    # dormant private report has no claim and remains in its own queue.
    if (db.execute("""SELECT 1 FROM owner_attention WHERE status IN ('pending','processing')
            OR code_state!='complete' OR token IS NOT NULL OR code_token IS NOT NULL
            OR deadline!=0 OR code_deadline>? LIMIT 1""", (int(time.time()),)).fetchone()
            or db.execute("""SELECT 1 FROM private_triage WHERE status='reviewing'
                OR nonce IS NOT NULL OR lease_until!=0 LIMIT 1""").fetchone()):
        raise Refused("The private database has pending work or a lease.")
    return any(obj[1] == "preview_reviews" for obj in actual)


@contextmanager
def _transaction(path, identity, *, write=False):
    _closed(path)
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA foreign_keys=ON")
        if not write:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if _identity(path, write=write) != identity:
            raise Refused("The database was replaced.")
        previews = _validate(db)
        attention._register_review(db)
        yield db, previews
        if _identity(path, write=write) != identity:
            raise Refused("The database was replaced.")


def _completed(row):
    try:
        receipt = json.loads(row["receipt"])
        metadata = json.loads(row["code_refs"]) if row["code_refs"] is not None else {}
    except (ValueError, TypeError, RecursionError):
        return False
    return (isinstance(receipt, dict) and receipt.get("method") in ("local", "openai", "codex")
            and receipt.keys() <= {"method", "provider", "model", "input_tokens", "output_tokens"}
            and all(type(receipt.get(k)) is int and receipt[k] >= 0 for k in ("input_tokens", "output_tokens"))
            and isinstance(metadata, dict)
            and metadata.keys() <= {"observed_at", "status", "candidates", "unresolved"})


def _rows(db, previews, *, archived=False):
    # Include the original notification cursor and (for undo) the exact
    # archive stamp in the digest. Neither is ever amended.
    extra = ("AND NOT EXISTS (SELECT 1 FROM preview_reviews WHERE event_key=owner_attention.event_key)"
             if previews else "")
    rows = db.execute(f"""SELECT owner_attention.*, c.id AS change_id, c.created_at AS change_time,
            a.id AS audit_id, a.created_at AS archive_at, a.action, a.note
        FROM owner_attention JOIN (
            SELECT item_id, min(id) AS id, min(created_at) AS created_at
            FROM attention_changes GROUP BY item_id HAVING count(*)=1
        ) c ON c.item_id=owner_attention.id
        LEFT JOIN owner_actions a ON a.item_id=owner_attention.id
        WHERE status=? AND mode='openai' AND category='owner_question'
          AND reason!='' AND code_state='complete' AND code_deadline>=0
          AND c.created_at=owner_attention.updated_at
          AND NOT EXISTS (SELECT 1 FROM owner_voice_examples WHERE item_id=owner_attention.id)
          AND NOT EXISTS (SELECT 1 FROM private_triage WHERE origin=owner_attention.event_key)
          {extra} AND ({attention._REVIEW_REQUEST}) IS NOT NULL
        ORDER BY a.created_at,owner_attention.id""", ("resolved" if archived else "open",))
    return (row for row in rows if _completed(row))


def _digest(path, identity, rows, purpose):
    hasher = sha256(json.dumps(["studio-review-v1", str(path), identity, purpose]).encode())
    for row in rows:
        fields = dict(row)
        if purpose == "apply" and fields["action"] == "archive_review":
            # Recover a lost apply response only by reproducing the exact
            # prior plan. These are the only fields the command changed.
            fields.update(status="open", unread=1, audit_id=None, archive_at=None, action=None, note=None)
        hasher.update(json.dumps(fields, sort_keys=True).encode())
    return hasher.hexdigest()


def _archives(db, previews):
    # One batch per timestamp. An owner decision can remove individual
    # records from Activity. Never treat the remaining subset as a batch.
    for stamp, group in groupby(_rows(db, previews, archived=True), key=lambda r: r["archive_at"]):
        rows = list(islice(group, MAX_BATCH + 1))
        count = db.execute("""SELECT count(*) FROM owner_actions
            WHERE action='archive_review' AND created_at=?""", (stamp,)).fetchone()[0]
        if len(rows) == count <= MAX_BATCH:
            yield rows


def _receipt(path, identity, rows):
    return {"archived": len(rows), "restore_digest": _digest(path, identity, rows, "restore")}


def _match(db, previews, path, identity, *, apply, restore):
    """Return locked mutation candidates or a read-only plan / prior receipt."""
    if apply is not None or restore is not None:
        for batch in _archives(db, previews):
            if restore and compare_digest(_digest(path, identity, batch, "restore"), restore):
                return batch, None
            if apply and compare_digest(_digest(path, identity, batch, "apply"), apply):
                return None, _receipt(path, identity, batch)
    if restore is None:
        rows = list(islice(_rows(db, previews), MAX_BATCH + 1))
        if len(rows) > MAX_BATCH:
            raise Refused("The eligible batch exceeds the archive limit.")
        digest = _digest(path, identity, rows, "apply") if rows else None
        if apply is None:
            return None, {"eligible": len(rows), "apply_digest": digest}
        if digest and compare_digest(digest, apply):
            return rows, None
    raise Refused("The digest does not match an unchanged batch.")


def run(path, *, apply=None, restore=None):
    if (apply is not None and restore is not None
            or any(not re.fullmatch("[0-9a-f]{64}", x) for x in (apply, restore) if x is not None)):
        raise Refused("Supply one valid digest.")
    path = Path(path)
    identity = _identity(path, write=apply is not None or restore is not None)
    # Do the full check read-only first, including for a requested mutation.
    with _transaction(path, identity) as (db, previews):
        _, result = _match(db, previews, path, identity, apply=apply, restore=restore)
        if result is not None:
            return result

    with _transaction(path, identity, write=True) as (db, previews):
        rows, result = _match(db, previews, path, identity, apply=apply, restore=restore)
        if result is not None:
            return result
        now = int(time.time())
        if apply and db.execute("SELECT 1 FROM owner_actions WHERE action='archive_review' AND created_at=?",
                                (now,)).fetchone():
            raise Refused("Another batch used this second. Retry later.")
        ids = [r["id"] for r in rows]
        status, unread, action = ("resolved", 0, "archive_review") if apply else ("open", 1, "reopen")
        db.executemany("UPDATE owner_attention SET status=?,unread=? WHERE id=?",
                       ((status, unread, ident) for ident in ids))
        db.executemany("INSERT INTO owner_actions(item_id,action,note,created_at) VALUES(?,?,'',?)",
                       ((ident, action, now) for ident in ids))
        if restore:
            return {"restored": len(ids)}
        archived = [r for r in _rows(db, previews, archived=True) if r["archive_at"] == now]
        if [r["id"] for r in archived] != ids:
            raise Refused("Archive verification failed.")
        return _receipt(path, identity, archived)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("Invalid arguments. Use --help for the command format.")


def main(argv=None):
    parser = _Parser(prog="python3 -m studio.review_archive", description=__doc__, allow_abbrev=False)
    parser.add_argument("--db", required=True, help="Absolute path to the closed owner-only .triage.sqlite3 file")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--apply", metavar="DIGEST", help="Apply a matching dry-run plan")
    modes.add_argument("--restore", metavar="DIGEST", help="Reopen an unchanged batch using its apply receipt")
    try:
        args = parser.parse_args(argv)
        print(json.dumps(run(args.db, apply=args.apply, restore=args.restore)), flush=True)
        return 0
    except Refused as error:
        print(str(error), file=sys.stderr)
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        print("The private database could not be processed safely.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
