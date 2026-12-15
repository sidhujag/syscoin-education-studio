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


def _since(check, statuses):
    # Polls may be faster than the operator's heartbeat. Rereading one
    # report is neither proof of an outage nor proof of recovery.
    operator = check["id"] in operations.OPERATOR
    last_at = last_observation = None
    distinct = 0
    if operations.signal_status(check["id"], check) not in statuses:
        return None
    for sample in reversed(check["history"]):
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


def signal_changes(path, state):
    """Three recent observations to alert, three good ones to rearm. Never change an inbox item."""
    if not state["enabled"] or not state["checked_at"] or not 0 <= time.time() - state["checked_at"] <= operations.STALE_AFTER:
        return
    sustained = set()
    with closing(connect(path)) as db, db:
        for check in state["checks"]:
            key = check["id"]
            if _since(check, {"healthy"}):
                db.execute("DELETE FROM operations_incidents WHERE check_id=?", (key,))
                continue
            since = _since(check, {"warning"} if key in operations.OPERATOR else {"warning", "unavailable"})
            if since:
                sustained.add(key)
                db.execute("INSERT OR IGNORE INTO operations_incidents(check_id,first_seen) VALUES(?,?)", (key, since))
        # An inbox write may have failed last time. Retry only if the current
        # evidence still supports the warning, and retain the original key.
        pending = {key: first for key, first in db.execute(
            "SELECT check_id, first_seen FROM operations_incidents WHERE queued=0") if key in sustained}
    if not pending:
        return
    checks = [item for item in state["checks"] if item["id"] in pending]
    if not checks:
        return
    # A single observation cycle can affect more than one dependent service.
    reference = "network:" + str(min(pending.values())) + ":" + ",".join(sorted(pending))
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(state["checked_at"]))
    body = "\n".join(f"{item['label']} — {item['detail']}" for item in checks)
    title = checks[0]["label"] if len(checks) == 1 else f"{len(checks)} network checks"
    attention.enqueue(path, event_key=reference, title=f"Review {title}", origin="system",
                      speaker="Network monitor", mode="openai", require_owner=True,
                      body=f"{stamp}. Three distinct readings need a look.\n{body}\nSee Network & development for the latest readings.")
    with closing(connect(path)) as db, db:
        db.executemany("UPDATE operations_incidents SET queued=1 WHERE check_id=? AND first_seen=?", pending.items())


def monitor(swarm):
    if operations.poll(swarm):
        signal_changes(swarm.db_path, operations.state(swarm.db_path))
