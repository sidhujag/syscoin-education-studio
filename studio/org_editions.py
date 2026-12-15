"""A separate owner decision clears one accepted marketing revision for local drafting.

An approval pins the exact material shown to the owner. All later reads re-open
the accepted handoff so a source hold, including a related one, still applies.
The calendar is a list of reminders. There is no delivery or scheduling worker.
"""
import json
import re
import sqlite3
import time
from uuid import uuid4

from . import org_coordination, org_store, outreach_scope
from .editorial import pack, version_of

DDL = """
CREATE TABLE IF NOT EXISTS outreach_editions(
 id TEXT PRIMARY KEY, project_id INTEGER NOT NULL, revision INTEGER NOT NULL,
 run_id TEXT NOT NULL, digest TEXT NOT NULL, approved_at INTEGER NOT NULL,
 publish_after INTEGER NOT NULL, withdrawn_at INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS outreach_active_edition
 ON outreach_editions(project_id,revision) WHERE withdrawn_at IS NULL;
CREATE INDEX IF NOT EXISTS outreach_edition_history ON outreach_editions(project_id,revision);
CREATE INDEX IF NOT EXISTS outreach_edition_run ON outreach_editions(run_id) WHERE withdrawn_at IS NULL;
CREATE INDEX IF NOT EXISTS outreach_calendar ON outreach_editions(publish_after)
 WHERE withdrawn_at IS NULL AND publish_after>0;
"""
_SELECTOR = {"project_id", "revision"}
_CHANGED = "This edition changed or is unavailable. Review the accepted revision again."
_PRIVATE = re.compile(r"\b(?:work|brief|project|member|message|note|inbox|request)\s*(?:#|id[ :]+)\s*\d+\b", re.I)
_INVALID = (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError,
            sqlite3.Error, OSError)


def _text(value, limit):
    from . import org_source, outreach
    if outreach._copy(value, limit, "edition text") != value or _PRIVATE.search(outreach_scope._normalized(value)):
        raise ValueError("Keep internal details out of public copy.")
    org_source._public(value)
    return value


def _references(db, work, source):
    """Carry the actual links shown to the owner, including public document pins."""
    from . import org_source, outreach
    known = {(s["url"], s["title"]): s for s in source["sources"]}
    library, selected = None, []
    for item in work["sources"]:
        link = (outreach._url(item["url"]), item["title"])
        if link in known:
            selected.append(known[link])
            continue
        # A team can cite a separate library page for illustration. Its
        # public identity is verified here and adds no evidence IDs.
        if library is None:
            _, entries = org_source._studio(db)
            library = {(s["url"], s["title"]): s for s in entries.values()}
        if link not in library:
            raise ValueError("An attachment is outside the public library.")
        selected.append(library[link])
    references = {}
    for entry in [*selected, *source["sources"]]:
        references[entry["url"]] = entry["title"]
        if pin := entry.get("source_pin"):
            references[outreach._url(pin)] = entry["title"] + " · checked revision"
    return [{"url": url, "title": title} for url, title in references.items()]


def _projection(db, work, source):
    """Allowlist public fields. Exclude cast, private IDs, code, results and all review notes."""
    if work["kind"] not in ("brief", "proposal", "design", "storyboard"):
        raise ValueError("Choose a marketing draft.")
    story = None
    if work["kind"] == "storyboard":
        frames = work["story"]["frames"]
        if not isinstance(frames, list) or not 2 <= len(frames) <= 6:
            raise ValueError("Check the storyboard.")
        story = {"frames": []}
        for frame in frames:
            if frame["scene"] not in ("conversation", "workshop", "outdoors", "studio"):
                raise ValueError("Check the storyboard scene.")
            story["frames"].append({"scene": frame["scene"], "caption": _text(frame["caption"], 240)})
    version = org_store.integer(work["version"], 1, org_coordination.MAX_ID, "work version")
    result = {"kind": work["kind"], "title": _text(work["title"], 125),
              "body": _text(work["body"], 4500), "version": version,
              "story": story, "sources": _references(db, work, source)}
    refs = [entry["id"] for entry in source["evidence"]]
    slides = [{"title": "", "body": frame["caption"], "evidence_ids": refs}
              for frame in story["frames"]] if story else []
    outreach_scope.check(source, {"title": result["title"], "body": result["body"],
                                  "evidence_ids": refs, "slides": slides})
    if len(pack(result).encode()) > 24_576:
        raise ValueError("Review a shorter edition.")
    return result


def _candidate(db, now, project_id, revision):
    handoff = org_coordination.handoff(db, now, project_id, revision)
    work, source = handoff["work"].get("marketing"), handoff["investigation"]
    if not source or not work:
        raise ValueError("Choose an accepted marketing draft with a checked Studio investigation.")
    try:
        public = _projection(db, work, source)
    except _INVALID:
        raise ValueError("Review the marketing copy, captions and references for public use first.") from None
    candidate = {"project_id": project_id, "revision": revision, "run_id": source["id"],
                 "author": work["name"], "work": public}
    # A second project can use the same source and even the same wording.
    # Keep the lineage in this private digest, never in a public packet.
    digest = version_of([candidate, work["id"], source["version"], handoff["related_sources"]])
    return candidate, digest


def _latest(db, project_id, revision):
    return db.execute("""SELECT * FROM outreach_editions WHERE project_id=? AND revision=?
                         ORDER BY rowid DESC LIMIT 1""", (project_id, revision)).fetchone()


def _view(candidate, digest, row):
    active = row and row["withdrawn_at"] is None
    if active and (row["digest"] != digest or row["run_id"] != candidate["run_id"]):
        raise org_store.Conflict(_CHANGED)
    # A withdrawal changes the preview token even when the work is identical.
    version = version_of([digest, row["id"] if row else "", bool(active)])
    return {**candidate, "version": version, "edition_id": row["id"] if active else "",
            "approved_at": row["approved_at"] if active else 0,
            "publish_after": row["publish_after"] if active else 0}


def preview(swarm, query, *, now=None):
    if not isinstance(query, dict) or set(query) != _SELECTOR:
        raise ValueError("Choose an accepted project and revision.")
    ids = {}
    for key, value in query.items():
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
            value = int(value)
        ids[key] = org_store.integer(value, 1, org_coordination.MAX_ID, key)
    with org_store.database(swarm.db_path) as db:
        candidate, digest = _candidate(db, int(time.time() if now is None else now), **ids)
        return _view(candidate, digest, _latest(db, **ids))


def decide(swarm, data, *, now=None):
    fields = _SELECTOR | {"action", "version", "request_id"}
    if not isinstance(data, dict) or data.get("action") not in ("approve", "withdraw"):
        raise ValueError("Choose an edition decision.")
    approve = data["action"] == "approve"
    if set(data) != fields and not (approve and set(data) == fields | {"publish_after"}):
        raise ValueError("Use the exact edition preview and decision.")
    request, token = data["request_id"], data["version"]
    if (not isinstance(request, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", request)
            or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token)):
        raise ValueError("Use a stable request ID and preview version.")
    ids = {key: org_store.integer(data[key], 1, org_coordination.MAX_ID, key) for key in _SELECTOR}
    reminder = org_store.integer(data.get("publish_after", 0), 0, 4102444800, "reminder time")
    fingerprint = version_of(["edition", data])
    with org_store.database(swarm.db_path, write=True) as db:
        at = int(time.time() if now is None else now)
        prior = db.execute("SELECT digest,response FROM org_receipts WHERE request_id=?", (request,)).fetchone()
        if prior and prior["digest"] != fingerprint:
            raise org_store.Conflict("Use a new request ID for a different decision.")
        row = _latest(db, **ids)
        try:
            candidate, digest = _candidate(db, at, **ids)
            current = _view(candidate, digest, row)
        except _INVALID:
            if approve or not row:
                raise
            # An owner can revoke a grant even while its evidence is held.
            # The last approved fingerprint verifies their exact preview token.
            # Do not return any of the withheld material, including on replay.
            candidate = {**ids, "run_id": row["run_id"], "author": "", "work": None, "unavailable": True}
            digest = row["digest"]
            current = _view(candidate, digest, row)
        if prior:
            if row and row["id"] == json.loads(prior["response"])["id"] and bool(current["edition_id"]) == approve:
                return current
            raise org_store.Conflict(_CHANGED)
        if current["version"] != token or bool(current["edition_id"]) == approve:
            raise org_store.Conflict(_CHANGED)
        if approve:
            key = uuid4().hex
            db.execute("""INSERT INTO outreach_editions
                       (id,project_id,revision,run_id,digest,approved_at,publish_after)
                       VALUES(?,?,?,?,?,?,?)""",
                       (key, ids["project_id"], ids["revision"], candidate["run_id"], digest, at, reminder))
        else:
            key = current["edition_id"]
            db.execute("UPDATE outreach_editions SET withdrawn_at=? WHERE id=?", (at, key))
            # Clear outstanding assignments and reviews, retaining historical
            # approvals and any receipts still owed by in-flight workers.
            db.execute("""UPDATE outreach_campaigns SET status='cancelled',updated_at=?,
                       cancelled_token=(SELECT token FROM outreach_pending_usage
                         WHERE token=outreach_campaigns.token AND campaign_id=outreach_campaigns.id),
                       token=NULL,deadline=0 WHERE run_id=? AND json_extract(packet,'$.edition.id')=?
                       AND status IN ('queued','drafting','checking','review','failed')""", (at, candidate["run_id"], key))
        db.execute("INSERT INTO org_receipts VALUES(?,?,?,?)", (request, fingerprint, pack({"id": key}), at))
        return _view(candidate, digest, _latest(db, **ids))


def _released(db, row, now):
    try:
        candidate, digest = _candidate(db, now, row["project_id"], row["revision"])
        if digest == row["digest"] and candidate["run_id"] == row["run_id"]:
            return {"id": row["id"], "run_id": row["run_id"], "approved_at": row["approved_at"],
                    "publish_after": row["publish_after"], "work": candidate["work"]}
    except _INVALID:
        pass
    return None


def resolve(db, run_id, edition_id):
    row = db.execute("""SELECT * FROM outreach_editions WHERE id=? AND run_id=? AND withdrawn_at IS NULL""",
                     (edition_id, run_id)).fetchone()
    result = _released(db, row, int(time.time())) if row else None
    if not result:
        raise outreach_scope.EvidenceError(_CHANGED)
    return result


def calendar(db, run_id):
    """A selected source gets its approved previews. Other reminders only need a title."""
    now = int(time.time())
    rows = db.execute("""SELECT * FROM outreach_editions WHERE withdrawn_at IS NULL
                       AND (run_id=? OR publish_after>0) ORDER BY publish_after,approved_at DESC,rowid DESC""",
                      (run_id,))
    editions, upcoming = [], []
    for row in rows:
        if item := _released(db, row, now):
            if run_id == row["run_id"]:
                editions.append(item)
            if row["publish_after"]:
                upcoming.append({"id": item["id"], "run_id": item["run_id"], "title": item["work"]["title"],
                                 "work_version": item["work"]["version"], "publish_after": item["publish_after"]})
    return editions, upcoming
