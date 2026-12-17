"""Read the same public evidence and aggregate outcomes across teams."""
import json
import re
import sqlite3
from . import operations, org_observations, research_feed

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



def snapshot(db, now, *, audience="owner"):
    if audience not in ("owner", "coordinator", "engineering", "marketing"):
        return {}
    result = {}
    if audience != "engineering":
        from . import org_weekly
        weekly = _read(org_weekly.snapshot, db, now, None)
        if weekly is not None:
            from . import org_adoption
            adoption = _read(org_adoption.snapshot, db, now)
            if adoption is not None:
                weekly["adoption"] = adoption
            result["weekly"] = weekly
    if audience != "marketing":
        result["research"] = _read(_research, db, now)
        result["testnet"] = _read(_testnet, db, None, now) or {
            "status": "unavailable", "summary": "", "observed_at": None}
    return result
