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

from . import attention, editorial, media, triage
from .community import INLINE_SECRET
from .swarm import SCROLL_STORY, STORY_EPISODE_SCHEMA, StepError, requested_presentation_format


ROOT = Path(__file__).resolve().parents[1]
PROFILE = "@realSidhuJag"
DECK = "/episodes/one-proof/"
PRESENTATION = "/episodes/proof-in-motion/"
STACK = "/episodes/syscoin-stack/"
STORY = "/episodes/syscoin-story/"
OVERVIEW_DECKS = (STACK, STORY)
STANDALONE_DECKS = (DECK, PRESENTATION, *OVERVIEW_DECKS)
REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
DECK_VIDEO = re.compile(r"[A-Za-z0-9_-]{1,64}\.mp4\Z")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_REVISION_BYTES = 64 * 1024
DDL = """CREATE TABLE IF NOT EXISTS preview_reviews (
 request_id TEXT PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, details TEXT NOT NULL, created_at INTEGER NOT NULL);"""
COMMISSION_DDL = """CREATE TABLE IF NOT EXISTS manager_preview_jobs (
 commission_id TEXT PRIMARY KEY, reference TEXT, attention_id INTEGER, presentation_format TEXT);"""
REVISION_DDL = """CREATE TABLE IF NOT EXISTS manager_preview_revisions (
 request_id TEXT PRIMARY KEY, preview_request_id TEXT NOT NULL, feedback TEXT NOT NULL,
 commission_id TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
 presentation_overview INTEGER NOT NULL DEFAULT 0, original_run_id TEXT, original_version TEXT);"""


def register_commission(db, commission_id, reference, presentation_format=None):
    if presentation_format not in (None,SCROLL_STORY):
        raise ValueError("Unsupported preview presentation format.")
    db.execute(COMMISSION_DDL)
    if not _format_column(db):
        db.execute("ALTER TABLE manager_preview_jobs ADD COLUMN presentation_format TEXT")
    db.execute("INSERT INTO manager_preview_jobs(commission_id,reference,presentation_format) VALUES(?,?,?)",
               (commission_id, reference, presentation_format))


def _format_column(db):
    return any(row["name"]=="presentation_format" for row in db.execute("PRAGMA table_info(manager_preview_jobs)"))


def commission_presentation_format(db, commission_id):
    if not _format_column(db):
        return None
    row = db.execute("SELECT presentation_format FROM manager_preview_jobs WHERE commission_id=?",(commission_id,)).fetchone()
    return SCROLL_STORY if row and row["presentation_format"]==SCROLL_STORY else None


def queue_revision(swarm, *, preview_request_id, feedback, request_id, reference=None):
    """Commission a new review draft with feedback tied to the selected preview."""
    from . import manager
    from .capabilities import connect

    request_id = manager._id(request_id)
    feedback = _text(feedback, 1400, "revision feedback")
    if not isinstance(preview_request_id, str) or not REQUEST_ID.fullmatch(preview_request_id):
        raise ValueError("Choose a presentation to revise.")
    path = swarm.db_path
    base = next(iter(history(path,request_id=preview_request_id)),None)
    if not base or (base["run_id"] and editorial._held(path, base["run_id"])):
        raise ValueError("The selected presentation is unavailable for revision.")
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(REVISION_DDL)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(manager_preview_revisions)")}
        if "presentation_overview" not in columns:
            db.execute("ALTER TABLE manager_preview_revisions ADD COLUMN presentation_overview INTEGER NOT NULL DEFAULT 0")
        if "original_run_id" not in columns:
            db.execute("ALTER TABLE manager_preview_revisions ADD COLUMN original_run_id TEXT")
        if "original_version" not in columns:
            db.execute("ALTER TABLE manager_preview_revisions ADD COLUMN original_version TEXT")
        existing = db.execute("SELECT * FROM manager_preview_revisions WHERE request_id=?", (request_id,)).fetchone()
        if existing:
            if (existing["preview_request_id"], existing["feedback"]) != (preview_request_id, feedback):
                raise ValueError("This request ID already belongs to different revision feedback.")
            return _revision_view(existing, "queued")
        if base["inbox_status"] not in ("pending", "open", "acknowledged"):
            raise ValueError("Choose an active presentation review to request changes.")
        desk = db.execute("""SELECT id FROM personas WHERE mode='openai' AND enabled=1
                            ORDER BY (id='core-watch') DESC,id LIMIT 1""").fetchone()
        if not desk:
            raise ValueError("Enable a live desk before requesting changes.")
        previous = db.execute("SELECT topic,owner_commission,editorial_parent,presentation_format FROM runs WHERE id=?",
                              (base["run_id"],)).fetchone() if base["run_id"] else None
        overview = base["preview_path"] in OVERVIEW_DECKS
        presentation = SCROLL_STORY if base["preview_path"]==STORY else requested_presentation_format(feedback)
        version = None
        if base["run_id"]:
            version, _ = _original_draft(db,path,base["run_id"])
        if previous:
            inherited = revision_context(db, previous["owner_commission"], previous["editorial_parent"])
            overview = bool(inherited.get("presentation_overview"))
            presentation = previous["presentation_format"] or presentation
        if overview:
            subject = "The Syscoin stack from wallet to settlement, including Core, NEVM, data availability, zkSYS and the PQ roadmap"
        elif previous:
            subject = previous["topic"]
        else:
            subject = "AuxPoW and Bitcoin active-chain inclusion"
        topic = ("Revise the Syscoin presentation for owner review. " + base["title"].removeprefix("Review ")
                 + ". Subject: " + subject)[:240]
        child_key = "revision-" + hashlib.sha256(request_id.encode()).hexdigest()
        count = 8 if overview else 4
        commission = manager._queue(db, path, desk_id=desk["id"], topic=topic, count=count, mode="openai",
                                    request_id=child_key, turn_request_id=request_id)
        register_commission(db, commission["id"], reference, presentation)
        fields = (request_id, preview_request_id, feedback, commission["id"], int(time.time()))
        db.execute("""INSERT INTO manager_preview_revisions
                      (request_id,preview_request_id,feedback,commission_id,created_at,presentation_overview,
                       original_run_id,original_version) VALUES(?,?,?,?,?,?,?,?)""",
                   (*fields, int(overview), base["run_id"], version))
    return _revision_view(dict(zip(("request_id","preview_request_id","feedback","commission_id","created_at"), fields)), "queued")


def _editable(value, schema):
    """Only the editable presentation fields, including interactive copy and visual labels."""
    if "anyOf" in schema:
        return None if value is None else _editable(value,schema["anyOf"][0])
    if schema["type"] == "object" and isinstance(value,dict):
        return {key:_editable(value[key],field) for key,field in schema["properties"].items() if key in value}
    if schema["type"] == "array" and isinstance(value,list):
        return [_editable(item,schema["items"]) for item in value]
    if schema["type"] == "string" and isinstance(value,str):
        return value
    raise ValueError("The original presentation contains an invalid editable field.")


def _original_draft(db, path, run_id):
    """Check release for each use. The revision stores a fingerprint, never a second copy."""
    row = db.execute("SELECT result FROM runs WHERE id=? AND mode='openai' AND status='done'",(run_id,)).fetchone()
    if not row or not row["result"] or not editorial.can_release(path,run_id):
        raise ValueError("The original presentation is unavailable for revision.")
    result = json.loads(row["result"])
    draft = _editable(result,STORY_EPISODE_SCHEMA)
    packed = json.dumps(draft,separators=(",",":"))
    if len(packed.encode("utf-8"))>MAX_REVISION_BYTES:
        raise ValueError("The original presentation is too long for a complete revision. Choose a shorter draft.")
    if triage.SECRET.search(packed) or INLINE_SECRET.search(packed):
        raise ValueError("The original presentation is unavailable for revision.")
    return editorial.version_of(result),draft


def revision_context(db, commission_id, parent_id, *, path=None, role=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manager_preview_revisions'").fetchone():
        return {}
    if commission_id is None and parent_id:
        parent = db.execute("SELECT owner_commission FROM runs WHERE id=?", (parent_id,)).fetchone()
        commission_id = parent["owner_commission"] if parent else None
    row = db.execute("SELECT * FROM manager_preview_revisions WHERE commission_id=?", (commission_id,)).fetchone()
    if not row:
        return {}
    context = {"owner_revision_feedback": row["feedback"]}
    if "presentation_overview" in row.keys() and row["presentation_overview"]:
        context["presentation_overview"] = True
    if path is not None and "original_run_id" in row.keys() and row["original_run_id"]:
        try:
            version,draft = _original_draft(db,path,row["original_run_id"])
            if version!=row["original_version"]:
                raise ValueError("The preview has changed since the revision request.")
        except (ValueError,OSError,sqlite3.Error):
            raise StepError("The original presentation is unavailable or has changed. Request a new review.",
                            fatal=True,unspent=True) from None
        if role in ("coordinator","synthesis","critic","revision"):
            context["original_presentation"] = draft
    return context


def _revision_view(row, status, replacement=None):
    return {key:row[key] for key in ("request_id", "preview_request_id", "feedback", "commission_id", "created_at")} | {
        "status": status, "replacement": replacement}


def revisions(path):
    from .capabilities import connect
    reviews = history(path, limit=50, include_pending=True)
    results = [_revision_view({
        "request_id": item["request_id"], "preview_request_id": item["replaces"], "feedback": None,
        "commission_id": None, "created_at": item["created_at"],
    }, "ready", item["request_id"]) for item in reviews
        if item.get("replaces") and item["attention_id"] and not item["request_id"].startswith("commission:")]
    by_id = {item["request_id"]: item for item in reviews if item["attention_id"]}
    with closing(connect(path)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='manager_preview_revisions'").fetchone():
            rows = db.execute("""SELECT v.*,c.status AS launch_status,j.attention_id,COALESCE(child.status,r.status) AS run_status,
                                 (SELECT status FROM media_jobs m WHERE m.run_id=COALESCE(child.id,r.id)) AS media_status,
                                 (SELECT decision FROM editorial_rounds e WHERE e.run_id=COALESCE(child.id,r.id)
                                  AND e.status='complete' ORDER BY e.created_at DESC LIMIT 1) AS editorial_status
                                 FROM manager_preview_revisions v JOIN manager_commissions c ON c.id=v.commission_id
                                 LEFT JOIN manager_preview_jobs j ON j.commission_id=v.commission_id
                                 LEFT JOIN runs r ON r.id=c.run_id LEFT JOIN runs child ON child.editorial_parent=r.id
                                 WHERE v.rowid IN (SELECT rowid FROM manager_preview_revisions ORDER BY created_at DESC,rowid DESC LIMIT 24)
                                    OR (j.attention_id IS NULL AND c.status!='failed'
                                        AND COALESCE(child.status,r.status,'queued') NOT IN ('closed','cancelled','failed'))
                                 ORDER BY v.created_at DESC,v.rowid DESC""").fetchall()
            for row in rows:
                replacement = "commission:" + row["commission_id"]
                if replacement in by_id or row["attention_id"]:
                    results.append(_revision_view(row, "ready", replacement))
                else:
                    blocked = (row["launch_status"] == "failed" or row["run_status"] in ("failed", "closed", "cancelled")
                               or row["media_status"] == "failed" or row["editorial_status"] in ("salvage", "discard"))
                    results.append(_revision_view(row, "failed" if blocked else "in_progress" if row["run_status"] else "queued"))
    return sorted(results, key=lambda item: (item["created_at"], item["request_id"]), reverse=True)


def process_pending(swarm):
    """Open review for a released scroll story or a finished legacy video."""
    from .capabilities import connect
    path = swarm.db_path
    with closing(connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manager_preview_jobs'").fetchone():
            return False
        rows = db.execute("""SELECT j.commission_id,r.id,r.result,r.presentation_format FROM manager_preview_jobs j
            JOIN manager_commissions c ON c.id=j.commission_id
            JOIN runs r ON r.id=c.run_id OR r.editorial_parent=c.run_id
            LEFT JOIN media_jobs m ON m.run_id=r.id
            WHERE j.attention_id IS NULL AND r.status='done' AND r.result IS NOT NULL
              AND (r.presentation_format=? OR m.status='ready')
            ORDER BY c.created_at,r.created_at DESC""",(SCROLL_STORY,)).fetchall()
    for row in rows:
        ident = row["id"]
        if not editorial.can_release(path, ident):
            continue
        result = json.loads(row["result"])
        story = row["presentation_format"]==SCROLL_STORY
        if story and result.get("presentation_format")!=SCROLL_STORY:
            continue
        with closing(connect(path)) as db:
            revision = db.execute("SELECT preview_request_id FROM manager_preview_revisions WHERE commission_id=?",
                                  (row["commission_id"],)).fetchone() if db.execute(
                                      "SELECT 1 FROM sqlite_master WHERE name='manager_preview_revisions'").fetchone() else None
        try:
            receipt = queue_preview(swarm, run_id=ident, preview_path=f"/runs/{ident}/episode/",
                video_path=None if story else f"/runs/{ident}/video.mp4",
                caption=None if story else (result.get("social") or {}).get("x") or None, profile=PROFILE,
                title=("Review " + result.get("title", "the Syscoin presentation"))[:160], request_id="commission:" + row["commission_id"],
                replaces=revision["preview_request_id"] if revision else None,presentation_format=SCROLL_STORY if story else None)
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


def _details(preview_path, caption, profile, video_path, run_id, title, replaces, presentation_format):
    if not isinstance(profile, str) or profile.strip().casefold() != PROFILE.casefold():
        raise ValueError("This preview review is for Jag's X profile.")
    if run_id is not None:
        if not isinstance(run_id, str) or not triage.RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid preview campaign ID.")
        if preview_path != f"/runs/{run_id}/episode/" or video_path not in (None, f"/runs/{run_id}/video.mp4"):
            raise ValueError("Choose only media belonging to the selected campaign.")
    else:
        directory = next((base for base in STANDALONE_DECKS if preview_path in (base, base + "index.html")), None)
        if directory is None or (video_path is not None and
            (not isinstance(video_path, str) or not video_path.startswith(directory) or
             not DECK_VIDEO.fullmatch(video_path.removeprefix(directory)))):
            raise ValueError("Choose the prepared standalone deck and its local video.")
        preview_path = directory
    details = {"title": _text(title, 180, "title"), "profile": PROFILE,
               "caption": _text(caption, 280, "caption", optional=True),
               "preview_path": preview_path, "video_path": video_path, "run_id": run_id}
    if presentation_format is not None:
        if presentation_format!=SCROLL_STORY or (not run_id and preview_path!=STORY):
            raise ValueError("Choose a trusted scroll story.")
        details["presentation_format"] = SCROLL_STORY
    if replaces is not None:
        if not isinstance(replaces, str) or not REQUEST_ID.fullmatch(replaces):
            raise ValueError("Invalid original preview ID.")
        details["replaces"] = replaces
    return details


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
            run = db.execute("""SELECT r.status,r.result,r.presentation_format,COALESCE(r.owner_commission,p.owner_commission) AS commission
                                  FROM runs r LEFT JOIN runs p ON p.id=r.editorial_parent WHERE r.id=?""", (run_id,)).fetchone()
        if not run or run["status"] != "done" or not run["result"] or not run["commission"] or editorial._held(swarm.db_path, run_id):
            raise ValueError("A generated preview must be a completed local owner commission.")
        if details.get("presentation_format")==SCROLL_STORY or run["presentation_format"]==SCROLL_STORY:
            if (run["presentation_format"]!=SCROLL_STORY or json.loads(run["result"]).get("presentation_format")!=SCROLL_STORY
                    or not editorial.can_release(swarm.db_path,run_id)):
                raise ValueError("The generated scroll story has not cleared review.")
        renders = Path(swarm.db_path).parent / "renders"
        if video and (not _file_inside(renders, run_id + ".mp4")
                      or not media.available(swarm.db_path, run_id, renders / (run_id + ".mp4"))):
            raise ValueError("The campaign video is not ready for local review.")
        return
    folder = ROOT / details["preview_path"].strip("/")
    if not _file_inside(folder, "index.html"):
        raise ValueError("The standalone deck is not ready for review.")
    if video and not _file_inside(folder, Path(video).name):
        raise ValueError("The standalone video is not ready for review.")


def _table_available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preview_reviews'").fetchone() is not None


_SELECT = """SELECT p.*,a.id AS attention_id,a.status AS inbox_status,a.unread
               FROM preview_reviews p LEFT JOIN owner_attention a ON a.event_key=p.event_key"""


def _view(row):
    return {**json.loads(row["details"]), "request_id": row["request_id"], "created_at": row["created_at"],
            "attention_id": row["attention_id"], "inbox_status": row["inbox_status"] or "pending", "unread": bool(row["unread"])}


def queue_preview(swarm, *, preview_path, profile, request_id, caption=None, video_path=None, run_id=None,
                  title="Review the prepared Syscoin preview", replaces=None, presentation_format=None):
    """Attach prepared output to one genuine owner inbox item. This records a request for review."""
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id) or triage.SECRET.search(request_id):
        raise ValueError("Invalid preview review request ID.")
    if replaces == request_id:
        raise ValueError("A replacement requires a new preview ID.")
    details = _details(preview_path, caption, profile, video_path, run_id, title, replaces,presentation_format)
    packed = json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path = swarm.db_path
    attention.init(path)
    event_key = "preview-review:" + hashlib.sha256(request_id.encode()).hexdigest()
    with triage._connection(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(DDL)
        if replaces and not db.execute("SELECT 1 FROM preview_reviews WHERE request_id=?", (replaces,)).fetchone():
            raise ValueError("The original presentation is unavailable.")
        row = db.execute(_SELECT + " WHERE p.request_id=?", (request_id,)).fetchone()
        if row and row["details"] != packed:
            raise ValueError("This review request ID belongs to a different preview.")
        if row and row["attention_id"]:
            return _view(row)
        _assert_prepared(swarm, details)
        if not row:
            db.execute("INSERT INTO preview_reviews VALUES(?,?,?,?)", (request_id, event_key, packed, int(time.time())))
    # The fixed event key lets a retry reuse a completed inbox intake.
    body = ("Review the scroll-driven website draft and leave any changes here. This request is for local review."
            if presentation_format==SCROLL_STORY else
            "Review the attached creative preview and leave editorial feedback. "
            "The proposed X profile is " + PROFILE + ". This request is for review.")
    attention.enqueue(path, event_key=event_key, title=details["title"],body=body,
                      origin="operator", speaker="Owner manager · AI", speaker_role="agent", category="release_authority",
                      mode="openai", require_owner=True)
    with triage._connection(path) as db:
        return _view(db.execute(_SELECT + " WHERE p.request_id=?", (request_id,)).fetchone())


def for_attention(db, attention_id):
    if not _table_available(db):
        return None
    row = db.execute(_SELECT + " WHERE a.id=?", (attention_id,)).fetchone()
    return _view(row) if row else None


def history(path, limit=12, *, include_pending=False, request_id=None):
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
        if request_id is not None:
            rows = db.execute(_SELECT + " WHERE p.request_id=?",(request_id,))
        elif include_pending:
            rows = db.execute(_SELECT + """ WHERE a.status IS NULL OR a.status IN ('pending','open','acknowledged')
                                  OR p.rowid IN (SELECT rowid FROM preview_reviews ORDER BY created_at DESC,rowid DESC LIMIT ?)
                                  ORDER BY p.created_at DESC,p.rowid DESC""",(limit,))
        else:
            rows = db.execute(_SELECT + " ORDER BY p.created_at DESC,p.rowid DESC LIMIT ?", (limit,))
        return [_view(row) for row in rows]
