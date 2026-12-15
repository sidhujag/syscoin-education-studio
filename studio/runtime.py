"""Local service health and debounced, owner-only operations notifications."""
from contextlib import closing
import json
import os
import time

from . import attention, documents, operations, outreach, research_feed
from .capabilities import connect


def init(path):
    operations.init(path)
    research_feed.init(path)
    outreach.init(path)
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS operations_incidents(
            check_id TEXT PRIMARY KEY, first_seen INTEGER NOT NULL, queued INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS operations_notification(
            id INTEGER PRIMARY KEY CHECK(id=1), event_key TEXT NOT NULL, members TEXT NOT NULL)""")


def readiness(app):
    return {"ready": app.started and not app.stop.is_set() and all(t.is_alive() for t in app.threads),
            "revision": os.environ.get("STUDIO_REVISION", "checkout"), "workers": app.workers}


def overview(app, db, hidden):
    desks, next_check = db.execute("""SELECT count(*), min(next_due) FROM personas
      WHERE enabled=1 AND mode='openai' AND standby_since IS NULL""").fetchone()
    active = db.execute("""SELECT count(*) FROM runs WHERE status IN ('running','queued')
                         AND id NOT IN (SELECT value FROM json_each(?))""", (json.dumps(list(hidden)),)).fetchone()[0]
    return {**readiness(app), "desks": desks, "active_runs": active, "next_check": next_check,
            "docs": {**documents.status(db, app.swarm.catalog), "enabled": app.sync_docs},
            "outreach": outreach.counts(db, hidden)}


def _since(check, statuses, end=None):
    # Polls may be faster than the operator's heartbeat. Rereading one
    # report is neither proof of an outage nor proof of recovery.
    operator = check["id"] in operations.OPERATOR
    last_at = last_observation = None
    distinct = 0
    history = check["history"][:end]
    if operations.signal_status(check["id"], check if end is None else history[-1]) not in statuses:
        return None
    for sample in reversed(history):
        if operations.signal_status(check["id"], sample) not in statuses:
            break
        if last_at is not None and not 0 < last_at - sample["at"] <= operations.STALE_AFTER:
            break
        last_at = sample["at"]
        observation = sample.get("observed_at") if operator else last_at
        if not observation or not 0 <= last_at - observation <= operations.REPORT_TTL:
            break
        if last_observation is not None and observation > last_observation:
            break
        if observation != last_observation:
            distinct += 1
            if distinct == 3:
                return observation
            last_observation = observation
    return None


def _recovery(check):
    # The poll commits before signal_changes runs. A restart can therefore
    # leave a complete recovery just behind the first new warning.
    for end in range(len(check["history"]), 2, -1):
        since = _since(check, {"healthy"}, end)
        if since:
            return since
    return None


def _mark_queued(db, members):
    db.executemany("UPDATE operations_incidents SET queued=1 WHERE check_id=? AND first_seen=?", members.items())


def _reconcile_notification(path, db):
    # The owner inbox is a separate database. Look up exactly the group
    # attempted before a crash, including receipts the owner already resolved.
    prior = db.execute("SELECT event_key, members FROM operations_notification WHERE id=1").fetchone()
    if prior is None:
        return
    with attention._private_reader(path) as inbox:
        if (inbox is not None and
                inbox.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_attention'").fetchone() and
                inbox.execute("""SELECT 1 FROM owner_attention WHERE event_key=? AND origin='system'
                                 AND speaker='Network monitor'""", (prior["event_key"],)).fetchone()):
            _mark_queued(db, json.loads(prior["members"]))
    db.execute("DELETE FROM operations_notification WHERE id=1")


def signal_changes(path, state):
    """Three recent observations to alert, three good ones to rearm. Never change an inbox item."""
    if not state["enabled"] or not state["checked_at"] or not 0 <= time.time() - state["checked_at"] <= operations.STALE_AFTER:
        return
    sustained = set()
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _reconcile_notification(path, db)
        for check in state["checks"]:
            key = operations.sample_id(check["id"])
            recovered = _recovery(check)
            if recovered:
                db.execute("DELETE FROM operations_incidents WHERE check_id=? AND first_seen<=?", (key, recovered))
            since = _since(check, {"warning"} if check["id"] in operations.OPERATOR else {"warning", "unavailable"})
            if since:
                sustained.add(key)
                db.execute("INSERT OR IGNORE INTO operations_incidents(check_id,first_seen) VALUES(?,?)", (key, since))
        # An inbox write may have failed last time. Retry only if the current
        # evidence still supports the warning, and retain the original key.
        pending = {key: first for key, first in db.execute(
            "SELECT check_id, first_seen FROM operations_incidents WHERE queued=0") if key in sustained}
        if not pending:
            return
        # Reserve the exact incident onsets before writing to the private
        # inbox. If no receipt survives, only sustained warnings can retry.
        reference = "network:" + str(min(pending.values())) + ":" + ",".join(sorted(pending))
        members = json.dumps(pending, sort_keys=True)
        db.execute("INSERT INTO operations_notification VALUES(1,?,?)", (reference, members))
    checks = [item for item in state["checks"] if operations.sample_id(item["id"]) in pending]
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(state["checked_at"]))
    body = "\n".join(f"{item['label']} — {item['detail']}" for item in checks)
    title = checks[0]["label"] if len(checks) == 1 else f"{len(checks)} network checks"
    with closing(connect(path)) as db, db:
        # Claim the reservation in the transaction that marks delivery. An
        # exception rolls this deletion back. A newer group wins any race.
        if not db.execute("DELETE FROM operations_notification WHERE event_key=? AND members=?",
                          (reference, members)).rowcount:
            return
        attention.enqueue(path, event_key=reference, title=f"Review {title}", origin="system",
                          speaker="Network monitor", mode="openai", require_owner=True,
                          body=f"{stamp}. Three distinct readings need a look.\n{body}\nSee Network & development for the latest readings.")
        _mark_queued(db, pending)


def monitor(swarm):
    if operations.poll(swarm):
        signal_changes(swarm.db_path, operations.state(swarm.db_path))
