"""Private human review requests for prepared Studio media."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

from . import attention, editorial, triage
from .community import INLINE_SECRET


ROOT = Path(__file__).resolve().parents[1]
PROFILE = "@realSidhuJag"
DECK = "/episodes/one-proof/"
REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
DECK_VIDEO = re.compile(r"/episodes/one-proof/([A-Za-z0-9_-]{1,64}\.mp4)\Z")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DDL = """CREATE TABLE IF NOT EXISTS preview_reviews (
 request_id TEXT PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, details TEXT NOT NULL, created_at INTEGER NOT NULL);"""
COMMISSION_DDL = """CREATE TABLE IF NOT EXISTS manager_preview_jobs (
 commission_id TEXT PRIMARY KEY, reference TEXT, attention_id INTEGER);"""


def register_commission(db, commission_id, reference):
    db.execute(COMMISSION_DDL)
    db.execute("INSERT INTO manager_preview_jobs(commission_id,reference) VALUES(?,?)", (commission_id, reference))


def process_pending(swarm):
    """Open owner review when an explicitly commissioned social draft has rendered."""
    from .capabilities import connect
    path = swarm.db_path
    with closing(connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manager_preview_jobs'").fetchone():
            return False
        rows = db.execute("""SELECT j.commission_id,r.id,r.result FROM manager_preview_jobs j
            JOIN manager_commissions c ON c.id=j.commission_id
            JOIN runs r ON r.id=c.run_id OR r.editorial_parent=c.run_id
            JOIN media_jobs m ON m.run_id=r.id
            WHERE j.attention_id IS NULL AND m.status='ready' AND r.status='done' AND r.result IS NOT NULL
            ORDER BY c.created_at,r.created_at DESC""").fetchall()
    for row in rows:
        ident = row["id"]
        if not editorial.can_release(path, ident):
            continue
        result = json.loads(row["result"])
        try:
            receipt = queue_preview(swarm, run_id=ident, preview_path=f"/runs/{ident}/episode/", video_path=f"/runs/{ident}/video.mp4",
                caption=(result.get("social") or {}).get("x") or None, profile=PROFILE,
                title=("Review " + result.get("title", "the Syscoin presentation"))[:160], request_id="commission:" + row["commission_id"])
        except ValueError:
            # Readiness or a hold can change between selection and validation.
            continue
        with closing(connect(path)) as db, db:
            db.execute("UPDATE manager_preview_jobs SET attention_id=? WHERE commission_id=? AND attention_id IS NULL",
                       (receipt["attention_id"], row["commission_id"]))
        return True
    return False


def _text(value, limit, label, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Invalid preview {label}.")
    text = value.strip()
    if not text or len(text) > limit or CONTROL.search(text) or triage.SECRET.search(text) or INLINE_SECRET.search(text):
        raise ValueError(f"Invalid or sensitive preview {label}.")
    return text


def _details(preview_path, caption, profile, video_path, run_id, title):
    if not isinstance(profile, str) or profile.strip().casefold() != PROFILE.casefold():
        raise ValueError("This preview review is for Jag's X profile.")
    if run_id is not None:
        if not isinstance(run_id, str) or not triage.RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid preview campaign ID.")
        if preview_path != f"/runs/{run_id}/episode/" or video_path not in (None, f"/runs/{run_id}/video.mp4"):
            raise ValueError("Choose only media belonging to the selected campaign.")
    elif preview_path not in (DECK, DECK + "index.html") or (
        video_path is not None and (not isinstance(video_path, str) or not DECK_VIDEO.fullmatch(video_path))
    ):
        raise ValueError("Choose the prepared standalone deck and its local video.")
    return {"title": _text(title, 180, "title"), "profile": PROFILE,
            "caption": _text(caption, 280, "caption", optional=True),
            "preview_path": preview_path if run_id else DECK, "video_path": video_path, "run_id": run_id}


def _file_inside(folder, name):
    if folder.is_symlink():
        return False
    directory = folder.resolve()
    file = directory.joinpath(name).resolve()
    return file.is_relative_to(directory) and file.is_file() and file.stat().st_size > 0


def _assert_prepared(swarm, details):
    run_id = details["run_id"]
    video = details["video_path"]
    if run_id:
        with swarm._connection() as db:
            run = db.execute("""SELECT r.status,r.result,COALESCE(r.owner_commission,p.owner_commission) AS commission
                                  FROM runs r LEFT JOIN runs p ON p.id=r.editorial_parent WHERE r.id=?""", (run_id,)).fetchone()
        if not run or run["status"] != "done" or not run["result"] or not run["commission"] or editorial._held(swarm.db_path, run_id):
            raise ValueError("A generated preview must be a completed local owner commission.")
        if video and (not editorial.can_release(swarm.db_path, run_id)
                      or not _file_inside(Path(swarm.db_path).parent / "renders", run_id + ".mp4")):
            raise ValueError("The campaign video is not ready for local review.")
        return
    folder = ROOT / "episodes" / "one-proof"
    if not _file_inside(folder, "index.html"):
        raise ValueError("The standalone deck is not ready for review.")
    if video and not _file_inside(folder, DECK_VIDEO.fullmatch(video)[1]):
        raise ValueError("The standalone video is not ready for review.")


def _table_available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preview_reviews'").fetchone() is not None


_SELECT = """SELECT p.*,a.id AS attention_id,a.status AS inbox_status,a.unread
               FROM preview_reviews p LEFT JOIN owner_attention a ON a.event_key=p.event_key"""


def _view(row):
    return {**json.loads(row["details"]), "request_id": row["request_id"], "created_at": row["created_at"],
            "attention_id": row["attention_id"], "inbox_status": row["inbox_status"] or "pending", "unread": bool(row["unread"])}


def queue_preview(swarm, *, preview_path, profile, request_id, caption=None, video_path=None, run_id=None,
                  title="Review the prepared Syscoin preview"):
    """Attach prepared output to one genuine owner inbox item. This records a request for review."""
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id) or triage.SECRET.search(request_id):
        raise ValueError("Invalid preview review request ID.")
    details = _details(preview_path, caption, profile, video_path, run_id, title)
    packed = json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path = swarm.db_path
    attention.init(path)
    event_key = "preview-review:" + hashlib.sha256(request_id.encode()).hexdigest()
    with triage._connection(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(DDL)
        row = db.execute(_SELECT + " WHERE p.request_id=?", (request_id,)).fetchone()
        if row and row["details"] != packed:
            raise ValueError("This review request ID belongs to a different preview.")
        if row and row["attention_id"]:
            return _view(row)
        _assert_prepared(swarm, details)
        if not row:
            db.execute("INSERT INTO preview_reviews VALUES(?,?,?,?)", (request_id, event_key, packed, int(time.time())))
    # The fixed event key lets a retry reuse a completed inbox intake.
    attention.enqueue(path, event_key=event_key, title=details["title"],
                      body="Review the attached creative preview and leave editorial feedback. "
                           "The proposed X profile is " + PROFILE + ". This request is for review.",
                      origin="operator", speaker="Owner manager · AI", speaker_role="agent", category="release_authority",
                      mode="openai", require_owner=True)
    with triage._connection(path) as db:
        return _view(db.execute(_SELECT + " WHERE p.request_id=?", (request_id,)).fetchone())


def for_attention(db, attention_id):
    if not _table_available(db):
        return None
    row = db.execute(_SELECT + " WHERE a.id=?", (attention_id,)).fetchone()
    return _view(row) if row else None


def history(path, limit=12):
    """Manager-only history. Reading it leaves the inbox untouched."""
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Choose 1–50 preview review records.")
    private = triage._file(path)
    try:
        info = private.lstat()
    except FileNotFoundError:
        return []
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The preview review database must be a local owner-only file.")
    with closing(sqlite3.connect(private.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        if not _table_available(db):
            return []
        rows = db.execute(_SELECT + " ORDER BY p.created_at DESC,p.rowid DESC LIMIT ?", (limit,))
        return [_view(row) for row in rows]
