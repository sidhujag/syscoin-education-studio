"""Bounded, read-only views of Studio for the owner and the three organization leads."""

import json
from pathlib import Path
import re
import sqlite3

from . import attention, editorial, media, operations, org_observations, org_standalone, research_feed


# No dashboard or scheduler entry points here. Some of those bootstrap tables,
# queue reviews or update a desk's memory as part of assembling their response.
_STUDIO = ("personas", "runs", "research_activity", "operations_samples", "org_cases", "audience_weeks")
_PUBLIC_STATUS = {
    "Network monitoring is off": "off",
    "Waiting for the first network check": "pending",
    "Network readings are stale": "stale",
    "Check Genesis block progress": "check_progress",
    "Check testnet RPC and explorer agreement": "check_services",
    "Review testnet bridge pause settings": "check_routes",
    "Testnet engineering snapshot": "observed",
}


def _read(reader, *args):
    """Leave a missing, outdated or damaged section unknown. Never return raw errors."""
    try:
        return reader(*args)
    except (sqlite3.Error, OSError, ValueError, OverflowError, TypeError, KeyError, IndexError, RecursionError):
        return None


def _desks(db):
    # A desk formed in a demonstration is confined to demo, even if an old
    # settings row was later given a live cadence.
    desks = "personas"
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='persona_formations'").fetchone():
        desks = """(SELECT CASE WHEN f.mode='demo' THEN 'demo' ELSE p.mode END AS mode,
                           p.enabled,p.standby_since FROM personas p
                    LEFT JOIN persona_formations f ON f.persona_id=p.id)"""
    return dict(db.execute(f"""SELECT
        count(*) FILTER (WHERE mode='openai' AND enabled=1 AND standby_since IS NULL) AS enabled,
        count(*) FILTER (WHERE mode='openai' AND enabled=0) AS paused,
        count(*) FILTER (WHERE mode='openai' AND enabled=1 AND standby_since IS NOT NULL) AS standby,
        count(*) FILTER (WHERE mode='demo') AS demo
        FROM {desks}""").fetchone())


def _commissions(db):
    # A run can exist before dispatch has recorded its receipt on the commission.
    return db.execute("""SELECT count(*) FROM manager_commissions c
        WHERE mode='openai' AND status IN ('queued','launching') AND run_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.owner_commission=c.id)""").fetchone()[0]


def _editorial(db):
    return db.execute("""SELECT count(*) FROM editorial_rounds e JOIN runs r ON r.id=e.run_id
        WHERE r.mode='openai' AND e.mode='openai' AND e.status='pending'""").fetchone()[0]


def _jobs(db):
    jobs = dict(db.execute("""SELECT
        count(*) FILTER (WHERE mode='openai' AND status='queued') AS queued,
        count(*) FILTER (WHERE mode='openai' AND status='running') AS running,
        count(*) FILTER (WHERE mode='openai' AND presentation_format='investigation') AS investigations,
        count(*) FILTER (WHERE mode='demo') AS demo
        FROM runs WHERE status IN ('queued','running')""").fetchone())
    jobs["commissions"] = _read(_commissions, db)
    jobs["editorial"] = _read(_editorial, db)
    return jobs


def _outreach(db):
    # Count sets in each local workflow state. Review includes pieces needing
    # edits. A recorded approval says nothing about current export eligibility.
    return dict(db.execute("""SELECT
        count(*) FILTER (WHERE c.status IN ('queued','drafting','checking')) AS active,
        count(*) FILTER (WHERE c.status='review') AS review,
        count(*) FILTER (WHERE c.status='approved') AS approved,
        count(*) FILTER (WHERE c.status='failed') AS failed
        FROM outreach_campaigns c JOIN runs r ON r.id=c.run_id WHERE r.mode='openai'""").fetchone())


def _media(db):
    # Old render receipts have a text marker instead of structured flags.
    columns = {row[1] for row in db.execute("PRAGMA table_info(media_jobs)")}
    flags = "m.delivery_issues" if "delivery_issues" in columns else "NULL"
    counts = {"active": 0, "failed": 0, "delivery_attention": 0}
    for row in db.execute(f"""SELECT m.status, {flags} AS delivery_issues, m.detail
            FROM media_jobs m JOIN runs r ON r.id=m.run_id WHERE r.mode='openai'
            AND (m.status IN ('rendering','waiting','failed') OR {flags} IS NOT '[]')"""):
        counts["active"] += row["status"] in ("rendering", "waiting")
        counts["failed"] += row["status"] == "failed"
        counts["delivery_attention"] += bool(media.delivery_issues(row))
    return counts


def _research(db, now):
    # Mirror research_feed.state's two-interval window without its _rows()
    # initialization or reading cached titles. Retired routes do not count.
    total = len(research_feed.PROJECTS) * len(research_feed.ROUTES)
    fresh, stale = 0, False
    for row in db.execute("""SELECT last_success, (problem IS NOT '' OR failures IS NOT 0) AS failed
            FROM research_activity
            WHERE repo IN (SELECT value FROM json_each(?)) AND route IN (SELECT value FROM json_each(?))""",
            (json.dumps(list(research_feed.PROJECTS)), json.dumps(list(research_feed.ROUTES)))):
        at = row["last_success"]
        if row["failed"] or type(at) is not int or at < 0:
            stale = True
        elif at:
            if 0 <= now - at < 2 * research_feed.INTERVAL:
                fresh += 1
            else:
                stale = True
    status = "ready" if fresh == total else "partial" if fresh else "stale" if stale else "pending"
    return {"status": status, "fresh": fresh, "total": total}


def _testnet(db, path, now):
    # Only the engineering reader's regenerated public facts can cross this
    # boundary. Neither a private heartbeat nor a mainnet check dates them.
    report = org_observations.engineering(path, now, include_operator=False, db=db)
    status = _PUBLIC_STATUS.get(report["title"], "unavailable")
    if status in ("off", "pending", "stale", "unavailable"):
        return {"status": status, "summary": "", "observed_at": None}
    keys = [operations.sample_id(key) for key in org_observations.TESTNET_CHECKS]
    at = db.execute("""SELECT max(at) FROM operations_samples
        WHERE check_id IN (SELECT value FROM json_each(?))""", (json.dumps(keys),)).fetchone()[0]
    body = report["body"]
    if (type(at) is not int or not 0 < at <= now or now - at > operations.STALE_AFTER
            or not isinstance(body, str) or len(body) > 2200
            or not body.startswith(f"Testnet readings at {org_observations._stamp(at)}. ")):
        return None
    return {"status": status, "summary": body, "observed_at": at}


def same_public_reading(db, now, observed, subject):
    """Compare public conditions, including the moving head only when relevant."""
    current = _read(_testnet,db,None,now)
    if current is None:
        return observed["status"] == "unavailable"
    asks_height = re.search(r"\b(blocks?|head|height|tip|genesis|sequenc\w*|stall\w*|idle|"
                            r"progress|zksys|sync\w*|producing|altura|bloque\w*|avance|sincron\w*)\b", subject, re.I)
    def meaning(report):
        body = report["summary"]
        if report["observed_at"]:
            body = body.removeprefix(f"Testnet readings at {org_observations._stamp(report['observed_at'])}. ")
            if not asks_height and body.startswith("zkSYS Genesis — "):
                # A new healthy tip is normal during a conversation. The
                # aggregate status, both route readings and warnings remain.
                body = body.partition("\n")[2]
        return report["status"], body
    return meaning(current) == meaning(observed)


def _operator(db, now):
    """Count coverage, including expired reports. Never share a service's private state."""
    if not operations._enabled():
        return None
    times = dict.fromkeys(operations.OPERATOR)
    reported = old = 0
    unknown = []
    for key in times:
        row = db.execute("""SELECT at,observed_at,status,detail FROM operations_samples
            WHERE check_id=? ORDER BY at DESC LIMIT 1""", (operations.sample_id(key),)).fetchone()
        if not row:
            continue
        at, observed = row["at"], row["observed_at"]
        if type(at) is not int or type(observed) is not int or not 0 < observed <= at <= now:
            continue
        uncertain = row["status"] == "unavailable" and row["detail"] == "Operator reports unknown."
        if row["status"] == "stale":
            if now - observed <= operations.REPORT_TTL:
                continue
        elif not uncertain and org_observations._operator(dict(row, id=key), observed) == "unknown":
            continue
        times[key] = observed
        if now - observed > operations.REPORT_TTL or now - at > operations.STALE_AFTER:
            old += 1
        elif uncertain:
            unknown.append(key)
        else:
            reported += 1
    return {"reported": reported, "old": old, "unknown": unknown,
            "missing": len(times) - old - reported - len(unknown), "observed_at": times}


def _holds(db, path):
    """Count live jobs and sets affected by a direct or inherited review hold."""
    direct = attention.held_runs(path)
    if not direct:
        return {"runs": 0, "outreach": 0}
    return dict(db.execute(f"""WITH RECURSIVE links(child,parent) AS ({editorial._lineage(db)}),
        held(id) AS (SELECT value FROM json_each(?) UNION SELECT l.child FROM links l JOIN held h ON l.parent=h.id),
        live(id) AS (SELECT r.id FROM runs r JOIN held h ON r.id=h.id WHERE r.mode='openai')
        SELECT (SELECT count(*) FROM live) AS runs,
               (SELECT count(*) FROM outreach_campaigns c JOIN live l ON l.id=c.run_id
                WHERE c.status!='cancelled') AS outreach""", (json.dumps(list(direct)),)).fetchone())


def _inbox(path):
    totals = attention.inbox_overview(path)
    keys = ("open", "unread", "activity")
    if all(type(totals[key]) is int and totals[key] >= 0 for key in keys):
        return {key: totals[key] for key in keys}


def snapshot(db, now, *, audience="owner"):
    """Read Studio in the caller's transaction. Standalone has no Studio signals.

    Counts describe persisted work, never permission to run, publish or retry.
    Private counts and demo work stay in the owner view.
    """
    if audience not in ("owner", "coordinator", "engineering", "marketing"):
        return {}
    if (db.execute("PRAGMA application_id").fetchone()[0] == org_standalone.APPLICATION_ID
            or not db.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
                AND name IN (SELECT value FROM json_each(?)) LIMIT 1""", (json.dumps(_STUDIO),)).fetchone()):
        return {}
    filename = db.execute("PRAGMA database_list").fetchone()["file"]
    path = Path(filename) if filename else None
    desks = _read(_desks, db)
    jobs = _read(_jobs, db)
    demo = {"desks": desks.pop("demo") if desks else None, "jobs": jobs.pop("demo") if jobs else None}
    result = {"desks": desks, "jobs": jobs}
    if audience != "engineering":
        from . import org_weekly
        result["outreach"] = _read(_outreach, db)
        result["media"] = _read(_media, db)
        flagged = (result["media"] or {}).get("delivery_attention")
        weekly = _read(org_weekly.snapshot, db, now, flagged)
        if weekly is not None:
            from . import org_adoption
            adoption = _read(org_adoption.snapshot, db, now)
            if adoption is not None:
                weekly["adoption"] = adoption
            result["weekly"] = weekly
    if audience != "marketing":
        result["research"] = _read(_research, db, now)
        result["testnet"] = _read(_testnet, db, path, now) or {
            "status": "unavailable", "summary": "", "observed_at": None}
    if audience == "owner":
        result["demo"] = demo
        result["operator"] = _read(_operator, db, now)
        result["inbox"] = _read(_inbox, path) if path else None
        result["holds"] = _read(_holds, db, path) if path else None
    return result
