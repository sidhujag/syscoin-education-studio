"""Owner-requested, read-only replays of tested engineering work."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading

from . import operations, org_store as store, org_work as work


# The HTTP server uses threads. Do not queue calculations or launch a child per request.
_SLOT = threading.BoundedSemaphore(1)


def _instrument(db, key):
    row = db.execute("""SELECT m.id, m.rank, m.parent_id, w.root, w.version, w.kind, w.reader,
            w.source_code, EXISTS(SELECT 1 FROM org_work v
              WHERE v.root=w.root AND v.version>w.version) AS superseded
          FROM org_work w JOIN org_members m ON m.id=w.member_id JOIN org_minds b ON b.id=m.id
          WHERE w.id=? AND w.ok=1 AND w.kind IN ('program','chart')
            AND w.reader IN ('rpc','activity') AND length(w.source_code) BETWEEN 1 AND 9000
            AND m.active=1 AND m.sector='engineering'""", (key,)).fetchone()
    if not row:
        raise ValueError("Choose an active engineer’s tested program or chart using public checks or team activity.")
    if row["superseded"]:
        raise store.Conflict("This work has been revised. Open the latest version.")
    return dict(row)


def _stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _reading(reader, observation, now):
    """Return the oldest included check time, a coverage note and any reason to skip the lab."""
    items = observation["items"]
    if reader == "activity":
        if not items:
            return None, "", "No current team activity is available."
        scope = "Author only" if len(items) == 1 else "Author and active direct reports"
        turns = sum(row["turns"] for row in items)
        unread = sum(row["pending"] for row in items)
        return now, f"{scope} · completed turns {turns:,} · unread items {unread:,}", ""

    # Each public check can have its own time. A fresh operator heartbeat, an older
    # point in history or the time of this button click cannot date a public sample.
    stamps, unavailable, invalid = [], 0, False
    for item in items:
        at = item["observed_at"]
        if at is None and not item["history"]:
            continue
        if (type(at) is not int or not item["history"]
                or not 0 < at <= item["history"][-1]["at"] <= now):
            invalid = True
            continue
        stamps.append(at)
        unavailable += item["status"] in ("unavailable", "stale")
    if not stamps:
        return None, "", "No dated public checks are available for this calculation."
    first, last = min(stamps), max(stamps)
    span = f"at {_stamp(first)}" if first == last else f"from {_stamp(first)} to {_stamp(last)}"
    note = f"The monitor checked {len(stamps)} of {len(items)} public signals {span}."
    if unavailable:
        note += f" Stale or unavailable readings account for {unavailable} of these checks."
    if invalid:
        return first, note, "A public check has no valid time. Wait for the next monitor cycle."
    if now - first > operations.STALE_AFTER:
        return first, note, "Some public checks are out of date. Wait for a new reading."
    return first, note, ""


def _version(db):
    return db.execute("PRAGMA data_version").fetchone()[0]


def _snapshot(db, swarm, key, now):
    before = _version(db)
    saved = _instrument(db, key)
    observation = work.observe(swarm, saved, saved["reader"], "", now)
    # The public summary and the individual samples use separate reads. Never
    # combine two different monitor cycles in the same calculation.
    if _version(db) != before:
        raise store.Conflict("Stored readings changed. Try the calculation again.")
    return before, saved, observation


def _replay(db, swarm, key, now):
    before, saved, observation = _snapshot(db, swarm, key, now)
    at, note, reason = _reading(saved["reader"], observation, now)
    result = {"work_id": key, "version": saved["version"], "observed_at": now, "reading_at": at,
              "title": observation["title"], "body": "\n".join(filter(None, [note, observation["body"]])),
              "sources": work.sources(observation), "ok": False, "output": reason, "chart": None}
    if reason:
        return result

    # Match the member's normal observation envelope. Never use a stored fixture,
    # claim, output or source link as input to a new calculation.
    spec = {"kind": saved["kind"], "code": saved["source_code"], "fixture": "", "revision_of": 0,
            "title": "Engineering replay", "body": "Calculation on stored observations."}
    tested = work.prepare(spec, {**observation, "observed_at": now})
    # No transaction is held during the lab. If another connection wrote anything,
    # reject changed work, authors or readings but tolerate unrelated updates.
    if _version(db) != before and _snapshot(db, swarm, key, now)[1:] != (saved, observation):
        raise store.Conflict("The program or its inputs changed. Reopen the latest version.")
    result.update(ok=tested["ok"], output=tested["output"], chart=tested["chart"] if tested["ok"] else None)
    return result


def replay(swarm, work_id: int, now: int):
    """Run a saved calculation once without opening a turn or saving a new version."""
    store.integer(work_id, 1, 2**63-1, "work ID")
    store.integer(now, 1, 253402300799, "replay time")
    if not _SLOT.acquire(blocking=False):
        raise store.Conflict("A calculation is running. Try again shortly.")
    try:
        uri = Path(swarm.db_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            return _replay(db, swarm, work_id, now)
    except (sqlite3.Error, OSError, OverflowError):
        raise ValueError("Stored work or readings are unavailable. Try again shortly.") from None
    finally:
        _SLOT.release()
