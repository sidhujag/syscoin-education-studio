"""Hourly voice counts for Studio diagnostics. No individual event or free text is stored."""

import math
import os
import re


OUTCOMES = ("queued", "clarified", "direct_listen", "listening", "superseded", "expired",
            "unavailable", "lookup_failed", "unsuitable", "repeat", "interrupted",
            "allowance", "guest_unavailable", "delivery_failed")
FEEDBACK = ("delay", "missed_reply", "misunderstanding", "lost_context", "incorrect_result",
            "voice_quality", "recovered")
_BUCKETS = ("under_5s", "under_15s", "under_30s", "over_30s", "unknown")
_HOUR = 3600
_WEEK = 7 * 24

# The strings interpolated here are closed, module-level vocabularies. No caller
# values enter the schema. Pending counts allow a new sample in the same hour
# as a previous assignment without ever replaying the evidence for that job.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS org_voice_outcomes(
 hour INTEGER NOT NULL CHECK(hour>=0),
 revision TEXT NOT NULL CHECK(length(revision) IN (0,40,64) AND revision NOT GLOB '*[^0-9a-f]*'),
 outcome TEXT NOT NULL CHECK(outcome IN {OUTCOMES}),
 elapsed TEXT NOT NULL CHECK(elapsed IN {_BUCKETS}),
 feedback TEXT NOT NULL CHECK(feedback IN {("", *FEEDBACK)}),
 samples INTEGER NOT NULL CHECK(samples>0),
 pending INTEGER NOT NULL CHECK(pending BETWEEN 0 AND samples),
 PRIMARY KEY(hour,revision,outcome,elapsed,feedback)
) WITHOUT ROWID;
"""


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_voice_outcomes'").fetchone())


def _revision():
    # Match the running service's health revision. A configured checkout or
    # approved PR is not evidence of which Studio build handled the input.
    value = os.getenv("VERCEL_GIT_COMMIT_SHA","") if os.getenv("VERCEL_ENV")=="production" else os.getenv("STUDIO_REVISION", "")
    return value if re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", value) else ""


def _elapsed(seconds):
    if type(seconds) not in (float, int) or not 0 <= seconds < math.inf:
        return "unknown"
    return _BUCKETS[sum(seconds >= limit for limit in (5, 15, 30))]


def record(db, now, outcome, seconds=None, *, feedback=""):
    """One invocation per terminal input in the caller's transaction. Ignore transitional statuses."""
    if type(outcome) is not str or outcome not in OUTCOMES or not installed(db):
        return
    if type(feedback) is not str or feedback not in FEEDBACK:
        feedback = ""
    hour = int(now) // _HOUR
    db.execute("DELETE FROM org_voice_outcomes WHERE hour<=?", (hour - _WEEK,))
    db.execute("""INSERT INTO org_voice_outcomes(hour,revision,outcome,elapsed,feedback,samples,pending)
               VALUES(?,?,?,?,?,1,1) ON CONFLICT(hour,revision,outcome,elapsed,feedback) DO UPDATE SET
               samples=samples+1,pending=pending+1""", (hour, _revision(), outcome, _elapsed(seconds), feedback))


def assigned(db, now, key):
    """Consume only the observations behind this fix. Keep unrelated signals and all trends."""
    end = int(now) // _HOUR
    build = _revision()
    rows = db.execute("""SELECT hour,revision,outcome,elapsed,feedback FROM org_voice_outcomes
                         WHERE hour>? AND hour<=? AND revision=? AND pending>0""",
                      (end - _WEEK, end, build)).fetchall()
    db.executemany("""UPDATE org_voice_outcomes SET pending=0
                      WHERE hour=? AND revision=? AND outcome=? AND elapsed=? AND feedback=?""",
                   (tuple(row) for row in rows if _signal(*tuple(row)[2:]) == key))


def _window():
    return dict(total=0, counts=dict.fromkeys(OUTCOMES, 0), handoff=dict.fromkeys(_BUCKETS, 0),
                feedback=dict.fromkeys(FEEDBACK, 0))


def _add(window, outcome, elapsed, feedback, samples):
    window["total"] += samples
    window["counts"][outcome] += samples
    if outcome in ("queued", "clarified"):
        window["handoff"][elapsed] += samples
    if feedback:
        window["feedback"][feedback] += samples


_FAILURES = {
    "delivery_failed": ("Repeated audio delivery failures", "Simulate failed audio handoffs. Prevent lost status or duplicate delivery."),
    "unavailable": ("Repeated unavailable voice replies", "Simulate an unavailable reply. Preserve limits and avoid duplicate requests."),
    "lookup_failed": ("Repeated spoken lookup failures", "Test a simulated lookup failure. Keep consent and freshness checks intact."),
}
_HINTS = {
    "delay": "slow replies", "missed_reply": "missed replies", "misunderstanding": "misunderstandings",
    "lost_context": "lost context", "incorrect_result": "incorrect answers", "voice_quality": "audio quality issues",
}
_SIGNALS = {
    **_FAILURES,
    "slow": ("Repeated slow audio handoffs", "Reproduce handoffs of 15 seconds or more. Keep freshness and interruption checks."),
    "direct_listen": ("Possible missed direct questions", "Reproduce missed direct questions. Preserve deliberate listening and turn-taking."),
    **{key: ("Possible " + label + " in speech", "Inferred feedback only. Reproduce with synthetic input before proposing a correction.")
       for key, label in _HINTS.items()},
}


def _signal(outcome, elapsed, feedback):
    # One terminal input is evidence for at most one fix.
    if outcome in _FAILURES:
        return outcome
    if feedback in _HINTS:
        return feedback
    if outcome in ("queued", "clarified") and elapsed in ("under_30s", "over_30s"):
        return "slow"
    if outcome == "direct_listen":
        return outcome


def summarize(db, now, *, since=None, generation=None):
    """Read 168 UTC hour buckets. A window includes the current partial hour."""
    if not installed(db):
        return None, []
    end = int(now) // _HOUR
    windows = {key: _window() for key in ("recent", "previous", "week")}
    revision = _revision()
    builds = {revision: dict(revision=revision, **_window())}
    last_seen = {}
    candidates = {}
    timed = 0
    for hour, build, outcome, elapsed, feedback, samples, pending in db.execute("""
            SELECT hour,revision,outcome,elapsed,feedback,samples,pending FROM org_voice_outcomes
            WHERE hour>? AND hour<=? ORDER BY hour""", (end - _WEEK, end)):
        if (outcome not in OUTCOMES or elapsed not in _BUCKETS or (feedback and feedback not in FEEDBACK)
                or type(samples) is not int or not 0 <= pending <= samples):
            continue
        age = end - hour
        _add(windows["week"], outcome, elapsed, feedback, samples)
        if age < 48:
            _add(windows["recent" if age < 24 else "previous"], outcome, elapsed, feedback, samples)
        if build and build != revision and re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", build):
            last_seen[build] = hour
            if build not in builds:
                builds[build] = dict(revision=build, **_window())
        if build in builds:
            _add(builds[build], outcome, elapsed, feedback, samples)
        if since is None or not pending or hour < since // _HOUR or build != revision:
            continue
        # A single input can count toward only one potential fix. A measured
        # failure takes precedence over an inferred concern.
        handoff = outcome in ("queued", "clarified")
        if handoff and elapsed != "unknown":
            timed += pending
        key = _signal(outcome, elapsed, feedback)
        if not key:
            continue
        count, earliest, _ = candidates.get(key, (0, hour, hour))
        candidates[key] = count + pending, earliest, hour

    # Tied last observations give no reliable previous-build order.
    latest_other = max(last_seen.values(), default=None)
    others = [key for key in last_seen if last_seen[key] == latest_other]
    previous = builds[others[0]] if revision and len(others) == 1 else None
    windows["builds"] = dict(current=builds[revision], previous=previous)
    issues = []
    for key, (count, earliest, latest) in candidates.items():
        if count < 3:
            continue
        if key == "slow" and count * 2 < timed:
            continue
        if key == "direct_listen" and (count < 4 or (earliest == latest and count < 6)):
            continue
        title, criteria = _SIGNALS[key]
        suffix = since if generation is None else generation
        issues.append(dict(id=f"voice-{key}-{suffix}", signal="voice:"+key, title=title, criteria=criteria,
                           count=count, latest_at=latest * _HOUR))
    return windows, sorted(issues, key=lambda issue: (-issue["latest_at"], issue["id"]))
