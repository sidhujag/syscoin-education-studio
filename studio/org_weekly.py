"""A case-linked experiment and aggregate, read-only signals for the weekly review.

Only the two explicit owner actions below write. The caller owns the transaction
and request receipt. Never consult a private inbox, simulated panel, individual
author, reader identity or draft to measure an outcome.
"""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import re

from . import audience, org_briefs, org_store as store


WEEK = 7 * store.DAY
MAX_COUNT = 2**53 - 1
GOALS = ("returning_readers", "successful_quickstarts", "repeat_questions",
         "response_seconds", "unresolved_deliveries")
MAX_ACCOUNTS = 6
MAX_TOPICS = 5
_REPORT = """source IN ('Postmill','Owner import') AND platform IN (SELECT value FROM json_each(?))
        AND typeof(account)='integer' AND account BETWEEN 1 AND ?
        AND ends_on>=? AND ends_on<? AND date(ends_on,'+0 days')=ends_on"""
_TOPICS = {
    "quickstart": r"quick[ -]?starts?|getting started|sdk|setup|installation",
    "bridging": r"bridg(?:e|es|ing)|withdrawals?|deposits?",
    "Pali": r"pali",
    **org_briefs._TOPICS,
    "releases": r"releases?|upgrades?|deployment",
    "nodes": r"nodes?|sync(?:ing)?",
    "testnet": r"tanenbaum|sepolia|testnet",
}
_NOTE = ("Completed account weeks can overlap. Follower and subscriber changes are net. "
         "Counts cannot be attributed to an author or an experiment. "
         "The review covers all approved public cases. Repeat questions count additional linked question sources "
         "per case. Response time averages intake to owner verification for replies still marked answered. "
         "Delivery checks count uncertain replies and flagged media jobs. Quickstart counts are owner reports.")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_experiments (
 id INTEGER PRIMARY KEY,
 case_id INTEGER NOT NULL REFERENCES org_cases(id),
 goal TEXT NOT NULL CHECK(goal IN ('returning_readers','successful_quickstarts',
                                   'repeat_questions','response_seconds','unresolved_deliveries')),
 target INTEGER NOT NULL CHECK(target>=0),
 start INTEGER NOT NULL, end INTEGER NOT NULL CHECK(end=start+604800),
 decision TEXT CHECK(decision IN ('review','cancel')), decided_at INTEGER,
 successful_quickstarts INTEGER CHECK(successful_quickstarts>=0),
 repeat_questions INTEGER, responses INTEGER, response_seconds INTEGER,
 unresolved_deliveries INTEGER,
 CHECK((decided_at IS NULL)=(decision IS NULL)),
 CHECK(decision IS NOT 'review' OR decided_at>=end)
);
DROP INDEX IF EXISTS org_one_experiment;
CREATE UNIQUE INDEX IF NOT EXISTS org_open_experiment ON org_experiments(case_id,goal) WHERE decision IS NULL;
CREATE INDEX IF NOT EXISTS org_experiment_history ON org_experiments(case_id,id DESC);
CREATE TABLE IF NOT EXISTS org_experiment_readers (
 experiment_id INTEGER NOT NULL REFERENCES org_experiments(id),
 source TEXT NOT NULL CHECK(source IN ('Postmill','Owner import')),
 platform TEXT NOT NULL, account INTEGER NOT NULL,
 ends_on TEXT NOT NULL, returning_readers INTEGER NOT NULL,
 PRIMARY KEY(experiment_id,source,platform,account)
);
"""


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _counts(raw):
    if not isinstance(raw, str) or len(raw) > 4096:
        return {}
    try:
        entries = json.loads(raw, object_pairs_hook=audience._unique)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(entries, dict):
        return {}
    return {key: value for key, value in entries.items()
            if key in (*audience.READERS, "followers", "subscribers")
            and isinstance(value, dict) and set(value) in ({"total"}, {"total", "previous"})
            and all(audience._count(n) for n in value.values())}


def _accounts(db, now):
    """One completed weekly report per account. Missing comparisons remain unknown."""
    if not _table(db, "audience_weeks"):
        return [], False
    today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    # The two data sources have independent account number spaces. Do not
    # aggregate accounts, fill a missing week, or turn views into readers.
    rows = db.execute(f"""WITH latest AS (
        SELECT source,platform,account,max(ends_on) AS ends_on FROM audience_weeks
        WHERE {_REPORT}
        GROUP BY source,platform,account)
        SELECT w.source,w.platform,w.account,w.ends_on,substr(w.metrics,1,4097) AS metrics,
               substr(p.metrics,1,4097) AS prior
        FROM latest JOIN audience_weeks w USING(source,platform,account,ends_on)
        LEFT JOIN audience_weeks p ON p.source=w.source AND p.platform=w.platform
        AND p.account=w.account AND p.ends_on=date(w.ends_on,'-7 days')
        ORDER BY w.ends_on DESC,w.platform,w.source,w.account LIMIT ?""",
        (json.dumps(list(audience.PLATFORMS)), MAX_COUNT, "1970-01-07", today, MAX_ACCOUNTS + 1)).fetchall()
    result = []
    for row in rows[:MAX_ACCOUNTS]:
        metrics = {}
        prior = _counts(row["prior"])
        for key, value in _counts(row["metrics"]).items():
            previous = value.get("previous", prior.get(key, {}).get("total"))
            metrics[key] = {"total": value["total"],
                            "delta": value["total"] - previous if previous is not None else None}
        first = date.fromisoformat(row["ends_on"]) - timedelta(days=6)
        result.append({"platform": row["platform"], "account": row["account"], "source": row["source"],
                       "from": first.isoformat(), "to": row["ends_on"], "metrics": metrics})
    return result, len(rows) > MAX_ACCOUNTS


def _experiment(db, row, now):
    if not row:
        return None
    if (row["goal"] not in GOALS or row["decision"] not in (None, "review", "cancel")
            or any(not audience._count(row[k]) for k in ("id", "case_id", "target", "start", "end"))):
        return None
    status = {"cancel": "cancelled", "review": "reviewed"}.get(
        row["decision"], "due" if now >= row["end"] else "running")
    result = {k: row[k] for k in ("id", "case_id", "goal", "target", "start", "end")}
    result.update(status=status, successful_quickstarts=None)
    if status == "reviewed":
        # Counts are a snapshot of evidence available at review. A later import,
        # reopened case or new local render cannot silently rewrite it.
        for key in ("decided_at", "successful_quickstarts", "repeat_questions", "responses",
                    "response_seconds", "unresolved_deliveries"):
            result[key] = row[key] if audience._count(row[key]) else None
        rows = db.execute("""SELECT source,platform,account,ends_on,returning_readers,count(*) OVER () AS total
            FROM org_experiment_readers WHERE experiment_id=?
            AND source IN ('Postmill','Owner import') AND platform IN (SELECT value FROM json_each(?))
            AND typeof(account)='integer' AND account BETWEEN 1 AND ?
            AND typeof(returning_readers)='integer' AND returning_readers BETWEEN 0 AND ?
            AND date(ends_on,'+0 days')=ends_on ORDER BY ends_on DESC,platform,source,account LIMIT ?""",
            (row["id"], json.dumps(list(audience.PLATFORMS)), MAX_COUNT, MAX_COUNT, MAX_ACCOUNTS)).fetchall()
        result["account_count"] = rows[0]["total"] if rows else 0
        result["more_accounts"] = result["account_count"] > len(rows)
        result["accounts"] = [{k:r[k] for k in ("source","platform","account","ends_on","returning_readers")}
                              for r in rows]
    return result


def latest(db, now, case_id=None):
    """Use the current case's own history when opening a previous decision."""
    if not _table(db, "org_experiments"):
        return None
    if case_id is None:
        row = db.execute("SELECT * FROM org_experiments ORDER BY id DESC LIMIT 1").fetchone()
    else:
        row = db.execute("SELECT * FROM org_experiments WHERE case_id=? ORDER BY id DESC LIMIT 1",
                         (case_id,)).fetchone()
    return _experiment(db, row, now)


def _case(db, data):
    if not _table(db, "org_experiments") or not _table(db, "org_cases"):
        raise ValueError("Open the full Studio to assign a weekly experiment.")
    key = store.integer(data.get("case_id"), 1, MAX_COUNT, "case ID")
    row = db.execute("SELECT id,status,revision FROM org_cases WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Choose an existing case.")
    if "revision" in data and store.integer(data["revision"], 1, MAX_COUNT, "revision") != row["revision"]:
        raise store.Conflict("This case changed. Open it again before updating the experiment.")
    return row


def assign(db, now, data):
    """Attach one measurable goal to an existing case, preserving its assigned lead."""
    from . import org_cases

    case = _case(db, data)
    if case["status"] not in ("unanswered", "drafted", "waiting_release", "reopened", "uncertain"):
        raise store.Conflict("Choose an open case for the weekly experiment.")
    key = case["id"]
    if not db.execute(f"""SELECT 1 FROM org_members WHERE {org_cases.LEADS}
           AND id=(SELECT lead_id FROM org_cases WHERE id=?)""", (key,)).fetchone():
        raise store.Conflict("Reassign this case to an active lead before starting an experiment.")
    goal = data.get("goal")
    if goal not in GOALS:
        raise ValueError("Choose a weekly measure.")
    target = store.integer(data.get("target"), 0, MAX_COUNT, "target")
    # Existing hosted images may be opened without rerunning the bootstrap script.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_one_experiment'").fetchone():
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS org_open_experiment ON org_experiments(case_id,goal) WHERE decision IS NULL")
        db.execute("DROP INDEX org_one_experiment")
    if db.execute("SELECT 1 FROM org_experiments WHERE case_id=? AND goal=? AND decision IS NULL",
                  (key,goal)).fetchone():
        raise store.Conflict("Review or cancel this case's current experiment for that measure first.")
    ident = db.execute("""INSERT INTO org_experiments(case_id,goal,target,start,end)
        VALUES(?,?,?,?,?)""", (key, goal, target, now, now + WEEK)).lastrowid
    return {"case_id": key, "experiment_id": ident, "status": "running"}


def review(db, now, data):
    """An owner can record a measured quickstart count. Missing data stays null."""
    key = _case(db, data)["id"]
    ident = store.integer(data.get("experiment_id"), 1, MAX_COUNT, "experiment ID")
    decision = data.get("decision")
    if decision not in ("review", "cancel"):
        raise ValueError("Review or cancel the selected experiment.")
    count = data.get("successful_quickstarts")
    if count is not None:
        if decision == "cancel":
            raise ValueError("Cancel without recording a result.")
        store.integer(count, 0, MAX_COUNT, "observed successful quickstarts")
    saved = db.execute("""UPDATE org_experiments SET decision=?,decided_at=?,successful_quickstarts=?
        WHERE id=? AND case_id=? AND decision IS NULL AND start<=? AND (?='cancel' OR end<=?)""",
        (decision, now, count, ident, key, now, decision, now))
    if not saved.rowcount:
        raise store.Conflict("Check the current experiment, case and review date.")
    if decision == "review":
        _record_review(db, ident, now)
    return {"case_id": key, "experiment_id": ident, "status": "reviewed" if decision == "review" else "cancelled"}


def _support(db, start, end):
    """Use approved public threads only. A local draft is still unanswered."""
    counts = Counter()
    for title, count in db.execute("""SELECT substr(c.title,1,120),count(*)
            FROM org_case_threads t JOIN org_cases c ON c.id=t.case_id
            WHERE t.created_at BETWEEN 1 AND ? AND t.status IN ('unanswered','reopened','uncertain')
            GROUP BY c.id""", (end,)):
        topic = next((label for label, pattern in _TOPICS.items()
                      if re.search(r"\b(?:" + pattern + r")\b", title, re.I)), "other")
        counts[topic] += count
    topics = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:MAX_TOPICS]
    # Do not use a local draft, an uncertain outcome or a subsequently reopened
    # thread to infer an answer. Timings refer to local intake and verification.
    responses, mean = db.execute("""SELECT count(*),avg(t.answered_at-t.created_at)
        FROM org_case_threads t JOIN org_cases c ON c.id=t.case_id
        WHERE t.status='answered' AND t.reply_url!=''
        AND typeof(t.created_at)='integer' AND typeof(t.answered_at)='integer'
        AND t.created_at BETWEEN 1 AND t.answered_at AND t.answered_at>? AND t.answered_at<=?""",
        (start, end)).fetchone()
    repeats = None
    if _table(db, "org_case_sources"):
        # A second source can repeat a question originally raised before this week.
        repeats = db.execute("""SELECT coalesce(sum(added - (first>?)),0) FROM (
            SELECT min(s.created_at) AS first,count(*) FILTER (WHERE s.created_at>?) AS added
            FROM org_case_sources s JOIN org_case_threads t ON t.thread=s.thread
            JOIN org_cases c ON c.id=t.case_id
            WHERE s.kind='question' AND s.created_at BETWEEN 1 AND ? GROUP BY c.id)""",
            (start, start, end)).fetchone()[0]
    return {"topics": [{"topic": name, "count": count} for name, count in topics],
            "unanswered": sum(counts.values()), "responses": responses,
            "response_seconds": round(mean) if mean is not None else None, "repeat_questions": repeats}


def _record_review(db, ident, now):
    start, end = db.execute("SELECT start,end FROM org_experiments WHERE id=?", (ident,)).fetchone()
    metrics = _support(db, start, end)
    # This backlog describes the review date, even if the owner reviewed late.
    unresolved = _deliveries(db, now, None)["unresolved_deliveries"]
    db.execute("""UPDATE org_experiments SET repeat_questions=?,responses=?,response_seconds=?,
                  unresolved_deliveries=? WHERE id=?""",
               (metrics["repeat_questions"], metrics["responses"], metrics["response_seconds"], unresolved, ident))
    if not _table(db, "audience_weeks"):
        return
    # The six rows in the overview are a display limit only. Stream all
    # completed reports ending in the experiment's UTC window. An overlapping
    # follower-only report cannot displace an actual returning-reader count.
    first_day = datetime.fromtimestamp(start, timezone.utc).date().isoformat()
    last_day = datetime.fromtimestamp(end, timezone.utc).date().isoformat()
    reports = db.execute(f"""SELECT source,platform,account,ends_on,substr(metrics,1,4097) AS metrics
        FROM audience_weeks WHERE {_REPORT}""",
        (json.dumps(list(audience.PLATFORMS)), MAX_COUNT, first_day, last_day))
    for row in reports:
        readers = _counts(row["metrics"]).get("returning_readers")
        if readers:
            db.execute("""INSERT INTO org_experiment_readers VALUES(?,?,?,?,?,?)
                ON CONFLICT(experiment_id,source,platform,account) DO UPDATE SET
                  ends_on=excluded.ends_on,returning_readers=excluded.returning_readers
                WHERE excluded.ends_on>org_experiment_readers.ends_on""",
                (ident, row["source"], row["platform"], row["account"], row["ends_on"], readers["total"]))


def _deliveries(db, now, media_attention):
    uncertain = None
    if _table(db, "org_cases") and _table(db, "org_case_threads"):
        uncertain = db.execute("""SELECT count(*) FROM org_case_threads t JOIN org_cases c ON c.id=t.case_id
            WHERE t.status='uncertain' AND t.created_at BETWEEN 1 AND ?""", (now,)).fetchone()[0]
    unresolved = [n for n in (uncertain, media_attention) if n is not None]
    return {"unresolved_deliveries": sum(unresolved) if unresolved else None,
            "uncertain_replies": uncertain, "flagged_media": media_attention}


def snapshot(db, now, media_attention=None):
    """An owner and leadership share the same small, anonymous report."""
    supported = _table(db, "org_cases") and _table(db, "org_case_threads")
    if not supported and not _table(db, "audience_weeks") and not _table(db, "org_experiments"):
        return None
    accounts, more = _accounts(db, now)
    support = _support(db, now-WEEK, now) if supported else {
        "topics": None, "unanswered": None, "responses": None, "response_seconds": None,
        "repeat_questions": None}
    experiment = latest(db, now)
    note = _NOTE
    if experiment and experiment.get("more_accounts"):
        note += (f" The saved review shows {len(experiment['accounts'])} of {experiment['account_count']} "
                 "accounts that reported returning readers.")
    return {"from_at": now-WEEK, "to_at": now, "accounts": accounts, "more_accounts": more,
            **support, **_deliveries(db, now, media_attention),
            "experiment": experiment, "note": note}
