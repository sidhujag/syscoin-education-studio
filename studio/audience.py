"""Local, account-level observations for completed seven-day windows."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

from . import credentials


PLATFORMS = {
    "x": "X", "reddit": "Reddit", "instagram": "Instagram", "bluesky": "Bluesky",
    "threads": "Threads", "linkedin": "LinkedIn", "youtube": "YouTube", "tiktok": "TikTok",
    "mastodon": "Mastodon", "facebook": "Facebook", "discord": "Discord", "telegram": "Telegram",
    "newsletter": "Newsletter", "website": "Website",
}
ALIASES = {"twitter": "x", "instagram-standalone": "instagram"}
CHANNEL_NAMES = {**PLATFORMS, "snapchat": "Snapchat", "whatsapp": "WhatsApp", "substack": "Substack",
                 "pinterest": "Pinterest", "twitch": "Twitch", "medium": "Medium", "github": "GitHub"}
READERS = ("unique_readers", "new_readers", "returning_readers", "readers")
METRICS = {key: key.replace("_", " ").capitalize() for key in (
    *READERS, "followers", "new_followers", "subscribers", "new_subscribers", "reach",
    "views", "impressions", "replies", "reposts", "likes", "comments", "clicks",
    "shares", "engagements", "saves",
)}
NOTE = ("Only reported reader counts measure readership. Views, reach and followers are separate. "
        "Changes in follower and subscriber totals are net changes. New followers and subscribers "
        "require separate counts. Missing measures are unavailable. Accounts can overlap. "
        "These figures cannot be attributed to individual authors.")
WEEKLY = """CREATE TABLE IF NOT EXISTS audience_weeks (
    source TEXT NOT NULL, platform TEXT NOT NULL, account INTEGER NOT NULL,
    ends_on TEXT NOT NULL, metrics TEXT NOT NULL,
    PRIMARY KEY(source,platform,account,ends_on))"""


def _week(start, end):
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (ValueError, TypeError):
        return False
    return (first.isoformat() == start and last.isoformat() == end
            and (last-first).days == 6 and last < datetime.now(timezone.utc).date())


def _count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def provider_metrics(items):
    """Ignore labels, rates, duplicate metrics and keys outside the count vocabulary."""
    values = {}
    for item in items:
        key = re.sub(r"([a-z])([A-Z])", r"\1_\2", item["metric"]).lower()
        if key not in METRICS:
            continue
        if key in values or not _count(item["total"]):
            values[key] = None
            continue
        values[key] = {"total": item["total"]}
        if _count(item.get("previousTotal")):
            values[key]["previous"] = item["previousTotal"]
    return {key: values[key] for key in METRICS if values.get(key)}


def provider_channels(summary):
    """Use the same identity and count checks for the report and planner."""
    channels = summary.get("channels", [])
    ids = Counter(item["id"] for item in channels)
    for item in sorted(channels, key=lambda c: c["id"]):
        name = item["platform"].lower()
        platform = ALIASES.get(name, name)
        if platform in PLATFORMS and ids[item["id"]] == 1:
            yield platform, item["id"], provider_metrics(item["kpis"])


def _store(db, source, platform, account, end, metrics):
    db.execute("""INSERT INTO audience_weeks VALUES (?,?,?,?,?)
        ON CONFLICT(source,platform,account,ends_on) DO UPDATE SET metrics=excluded.metrics""",
        (source, platform, account, end, json.dumps(metrics, sort_keys=True)))


def record_postmill(db, summary, channels):
    """Participate in the existing import transaction. Never request or combine audiences."""
    if not _week(summary["from"], summary["to"]):
        return
    db.execute(WEEKLY)
    db.execute("""CREATE TABLE IF NOT EXISTS audience_accounts (
        platform TEXT NOT NULL, fingerprint TEXT NOT NULL, account INTEGER NOT NULL,
        PRIMARY KEY(platform,fingerprint), UNIQUE(platform,account))""")
    for platform, integration, metrics in channels:
        identity = json.dumps([summary.get("service_key"), integration]).encode()
        fingerprint = hashlib.sha256(identity).hexdigest()
        db.execute("""INSERT OR IGNORE INTO audience_accounts
            SELECT ?,?,COALESCE(MAX(account),0)+1 FROM audience_accounts WHERE platform=?""",
            (platform, fingerprint, platform))
        account = db.execute("SELECT account FROM audience_accounts WHERE platform=? AND fingerprint=?",
                             (platform, fingerprint)).fetchone()[0]
        _store(db, "Postmill", platform, account, summary["to"], metrics)


def _channels(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audience_weeks'").fetchone():
        return []
    # For each source/account choose its latest window. Only an exact adjacent
    # window from that same account can substitute for a missing comparison.
    rows = db.execute("""WITH latest AS (
        SELECT source,platform,account,MAX(ends_on) AS ends_on FROM audience_weeks
        GROUP BY source,platform,account)
        SELECT w.*,p.metrics AS prior FROM latest JOIN audience_weeks w
            USING(source,platform,account,ends_on)
        LEFT JOIN audience_weeks p ON p.source=w.source AND p.platform=w.platform
            AND p.account=w.account AND p.ends_on=date(w.ends_on,'-7 days')
        ORDER BY w.ends_on DESC,w.platform,w.source,w.account""")
    channels = []
    for row in rows:
        latest = json.loads(row["metrics"])
        prior = json.loads(row["prior"] or "{}")
        metrics = []
        for key, label in METRICS.items():
            if key not in latest:
                continue
            total = latest[key]["total"]
            previous = latest[key].get("previous", prior.get(key, {}).get("total"))
            metrics.append({"key": key, "label": label, "total": total, "previous": previous,
                            "delta": total-previous if previous is not None else None})
        if metrics:
            first = date.fromisoformat(row["ends_on"]) - timedelta(days=6)
            channels.append({"platform": row["platform"], "label": PLATFORMS[row["platform"]],
                             "account": row["account"], "source": row["source"],
                             "from": first.isoformat(), "to": row["ends_on"], "metrics": metrics})
    return channels


def state(swarm):
    path = Path(swarm.db_path)
    if not path.is_file():
        return {"channels": [], "note": NOTE}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {"channels": _channels(db), "note": NOTE}


def _describe(metric):
    text = f"{metric['total']:,} {metric['label'].lower()}"
    if metric["delta"] is None:
        return text + " (prior week unavailable)"
    change = f"{metric['delta']:+,}" if metric["delta"] else "unchanged"
    if metric["key"] in ("followers", "subscribers"):
        change = "net " + change
    return text + f" ({change} from {metric['previous']:,})"


def answer(swarm, text):
    """Use only local channel totals. Never infer an author's reach from account activity."""
    words = set(re.findall(r"\b[a-z]+\b", text.lower()))
    aliases = {**ALIASES, "ig": "instagram", "yt": "youtube", "fb": "facebook", "bsky": "bluesky"}
    selected = {aliases.get(w, w) for w in words} & CHANNEL_NAMES.keys()
    if not selected and re.search(r"\b(?:on|via|across) (?!(?:all|any|our|every|social|platforms|channels|accounts)\b)\S+"
                                  r"|\bdid (?!we\b|you\b|i\b)\S+ have\b", text, re.I):
        return "No completed weekly measurements are available for that channel."
    channels = [c for c in state(swarm)["channels"] if not selected or c["platform"] in selected]
    missing = selected - {c["platform"] for c in channels}
    requested = []
    if words & {"readers", "reader", "readership"}:
        if "unique" in words:
            requested.append("unique_readers")
        if "new" in words:
            requested.append("new_readers")
        if words & {"returning", "repeat"}:
            requested.append("returning_readers")
    for name in ("followers", "subscribers"):
        if words & {name, name[:-1]}:
            if (f"new {name}" in text.lower()
                    or words & {"gain", "gained", "get", "got", "attract", "attracted", "acquired", "added"}):
                requested.append("new_" + name)
            requested.append(name)
    lines = []
    if missing or not channels:
        scope = ", ".join(label for key, label in CHANNEL_NAMES.items() if key in missing)
        lines.append("No completed weekly measurements are available" + (f" for {scope}." if scope else "."))
        if not channels:
            return lines[0]
    # Show at least one account from each requested platform before a second
    # account on the same platform takes space in the short manager answer.
    first = {}
    for c in channels:
        first.setdefault(c["platform"], c)
    channels.sort(key=lambda c: c is not first[c["platform"]])
    limit = max(5, len(selected))
    for c in channels[:limit]:
        by_key = {m["key"]: m for m in c["metrics"]}
        if requested:
            details = [_describe(by_key[k]) if k in by_key else METRICS[k].lower() + " unavailable"
                       for k in requested if k in by_key or "new_" + k not in requested]
        else:
            details = [_describe(by_key[k]) for k in READERS if k in by_key] or ["reader counts unavailable"]
            details.extend([_describe(m) for k, m in by_key.items() if k not in READERS][:2])
        lines.append(f"{c['label']} account {c['account']} ({c['source']}, {c['from']} to {c['to']}) — "
                     + ", ".join(details) + ".")
    if len(channels) > limit:
        lines.append("See Audience for the other accounts.")
    if words & {"visitor", "visitors"}:
        lines.append("Visitor counts are unavailable.")
    lines.append("No per-author breakdown is available.")
    return "\n".join(lines)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return result


def _validate(report):
    if (not isinstance(report, dict) or set(report) != {"from", "to", "channels"}
            or not _week(report["from"], report["to"])
            or not isinstance(report["channels"], list) or not 1 <= len(report["channels"]) <= 100):
        raise ValueError("Expected a completed seven-day report.")
    seen = set()
    for channel in report["channels"]:
        if not isinstance(channel, dict) or set(channel) != {"platform", "account", "metrics"}:
            raise ValueError("Invalid channel fields.")
        platform, account, metrics = channel["platform"], channel["account"], channel["metrics"]
        if (not isinstance(platform, str) or platform not in PLATFORMS
                or type(account) is not int or not 1 <= account <= 99 or (platform, account) in seen
                or not isinstance(metrics, dict) or not metrics or not metrics.keys() <= METRICS.keys()):
            raise ValueError("Invalid platform, account or metric.")
        seen.add((platform, account))
        for item in metrics.values():
            if (not isinstance(item, dict) or set(item) not in ({"total"}, {"total", "previous"})
                    or not all(_count(n) for n in item.values())):
                raise ValueError("Expected non-negative whole counts.")


def import_file(db_path, path):
    """Validate the entire owner report before touching an existing Studio database."""
    if not path.is_file():
        raise ValueError("Expected a regular file.")
    with path.open("rb") as stream:
        raw = stream.read(131073)
    if len(raw) > 131072:
        raise ValueError("Report exceeds 128 KiB.")
    report = json.loads(raw, object_pairs_hook=_unique)
    _validate(report)
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("SELECT 1 FROM learning_notes LIMIT 1")
        db.execute(WEEKLY)
        for c in report["channels"]:
            _store(db, "Owner import", c["platform"], c["account"], report["to"], c["metrics"])
    return len(report["channels"])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import a completed week of counts from your own channels.")
    parser.add_argument("command", choices=["import"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--data", type=Path, default=credentials.default_data())
    args = parser.parse_args(argv)
    try:
        count = import_file(args.data / "studio.sqlite", args.file)
    except (ValueError, RecursionError, OSError, sqlite3.Error):
        print("No report imported. Check the Studio data directory and the weekly JSON format.", file=sys.stderr)
        return 1
    print(f"Imported {count} weekly account {'report' if count == 1 else 'reports'} locally.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
