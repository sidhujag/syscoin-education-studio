"""Tools available to the planner and durable editorial feedback shared across runs."""
import base64
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
import time
import subprocess
from . import audience, local_tools
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = {
    "source_lookup": "Search the assigned frozen primary source for matching passages, offline.",
    "github_file": "Inspect the current official GitHub document and record its blob identity to detect drift.",
    "tool_scout": "Search public GitHub repositories for an open-source capability relevant to the assignment.",
}
SEEDS = ["postmill-ai/postmill-app", "heygen-com/hyperframes", "elizaOS/eliza", "openclaw/openclaw", "pendpost/pendpost"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_notes (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, topic TEXT NOT NULL,
 body TEXT NOT NULL, created_at INTEGER NOT NULL, run_id TEXT);
CREATE TABLE IF NOT EXISTS audience_snapshots (
 starts_on TEXT NOT NULL, ends_on TEXT NOT NULL, note_id INTEGER NOT NULL UNIQUE,
 channels TEXT NOT NULL, PRIMARY KEY(starts_on,ends_on));
CREATE TABLE IF NOT EXISTS tool_runs (
 id INTEGER PRIMARY KEY, query TEXT NOT NULL, results TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS learning_schedule (
 id INTEGER PRIMARY KEY CHECK (id=1), enabled INTEGER NOT NULL DEFAULT 0,
 hours INTEGER NOT NULL DEFAULT 24, last_launch INTEGER NOT NULL DEFAULT 0,
 last_topic TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'openai', error TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO learning_schedule (id) VALUES (1);
"""


def connect(db_path):
    db = sqlite3.connect(db_path, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def init(db_path):
    with closing(connect(db_path)) as db, db:
        db.executescript(SCHEMA)


def _words(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.lower())) - {"the", "how", "what", "does", "can", "syscoin", "why", "and", "with", "you"}


def _best_lines(source, query):
    words = _words(query)
    lines = [line.strip() for line in source.splitlines() if len(line.strip()) >= 25]
    ordered = sorted(lines, key=lambda line: -len(words & _words(line)))
    return [line[:550] for line in ordered[:3]]


def _public_json(path):
    req = Request("https://api.github.com/" + path, headers={"User-Agent": "syscoin-education-studio", "Accept": "application/vnd.github+json"})
    with urlopen(req, timeout=8) as response:
        raw = response.read(900_001)
    if len(raw) > 900_000:
        raise ValueError("GitHub response exceeded the local limit.")
    return json.loads(raw)


def _card(repo):
    return {"repo": repo["full_name"], "description": (repo.get("description") or "")[:420],
            "url": "https://github.com/" + repo["full_name"], "license": (repo.get("license") or {}).get("spdx_id"),
            "pushed_at": repo.get("pushed_at"), "archived": bool(repo.get("archived"))}


@lru_cache(maxsize=64)
def _search(query, hour):
    result = _public_json("search/repositories?" + urlencode({"q": query + " archived:false", "per_page": 6, "sort": "stars"}))
    return [_card(item) for item in result["items"] if (item.get("license") or {}).get("spdx_id") not in (None, "NOASSERTION")]


def discover(query):
    clean = " ".join(re.findall(r"[\w./-]{2,45}", query)[:7])
    if not clean:
        raise ValueError("Enter a repository or capability to find.")
    if re.fullmatch(r"[\w.-]+/[\w.-]+", clean):
        return [_card(_public_json("repos/" + clean))]
    return _search(clean, int(time.time() // 3600))


@lru_cache(maxsize=32)
def _file(path, hour):
    item = _public_json("repos/syscoin/sys-docs/contents/" + path)
    return {"blob_sha": item["sha"], "url": item["html_url"],
            "text": base64.b64decode(item["content"]).decode(errors="replace")[:24_000]}


def manifest():
    return {**MANIFEST, **{name: item['description'] for name, item in local_tools.installed().items() if name not in MANIFEST}}


def invoke(tool, topic, question, sources):
    source = sources[0]
    receipt = {"tool": tool, "source_id": source["id"], "observed_at": datetime.now(timezone.utc).isoformat()}
    extensions = local_tools.installed()
    if tool not in MANIFEST and tool not in extensions:
        raise ValueError("Unknown research capability.")
    try:
        if tool not in MANIFEST:
            return {**local_tools.call(extensions[tool], topic, question, sources), **receipt}
        if tool == "github_file":
            catalog = json.loads((ROOT / "sources/catalog.json").read_text())
            entry = next((item for item in catalog if item["id"] == source["id"]), {})
            if entry.get("github_path"):
                observed = _file(entry["github_path"], int(time.time() // 3600))
                return {**receipt, "status": "ok", "url": observed["url"], "blob_sha": observed["blob_sha"],
                        "passages": _best_lines(observed["text"], question)}
            return {**receipt, "status": "unavailable", "detail": "No live documentation mapping for this source."}
        if tool == "tool_scout":
            combined = (topic + " " + question).lower()
            search = next((query for word, query in [
                ("postmill", "postmill-ai/postmill-app"), ("caption", "video captions"), ("present", "html presentation"),
                ("video", "video rendering"), ("agent", "multi agent orchestration")
            ] if word in combined), "research workflow")
            return {**receipt, "status": "ok", "query": search, "candidates": discover(search)}
        return {**receipt, "status": "ok", "url": source["url"], "passages": _best_lines(source.get("excerpt", ""), question)}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        return {**receipt, "status": "unavailable", "detail": type(exc).__name__, "fallback": "frozen source"}


def _store_note(db, kind, topic, body, run_id=None):
    if kind not in {"operator", "analytics"} or not isinstance(body, str) or not 5 <= len(body.strip()) <= 1800:
        raise ValueError("A learning note must contain 5–1800 characters.")
    if run_id is not None and (not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id)):
        raise ValueError("Invalid campaign ID.")
    if run_id:
        row = db.execute("SELECT topic FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown campaign.")
        topic = row["topic"]
    return db.execute("INSERT INTO learning_notes(kind,topic,body,created_at,run_id) VALUES(?,?,?,?,?)",
                      (kind, str(topic or "")[:350], body.strip(), int(time.time()), run_id)).lastrowid


def add_note(db_path, kind, topic, body, run_id=None):
    with closing(connect(db_path)) as db, db:
        _store_note(db, kind, topic, body, run_id)


def record_scout(db_path, query):
    cards = discover(query)
    with closing(connect(db_path)) as db, db:
        db.execute("INSERT INTO tool_runs(query,results,created_at) VALUES(?,?,?)", (query[:160], json.dumps(cards), int(time.time())))
    return cards


def learning_state(db_path):
    with closing(connect(db_path)) as db:
        return {
            "notes": [dict(row) for row in db.execute("SELECT * FROM learning_notes ORDER BY id DESC LIMIT 50")],
            "discoveries": [{**dict(row), "results": json.loads(row["results"])} for row in db.execute("SELECT * FROM tool_runs ORDER BY id DESC LIMIT 12")],
            "schedule": dict(db.execute("SELECT * FROM learning_schedule WHERE id=1").fetchone()),
            "tools": manifest(), "seeds": SEEDS,
        }


def _audience_accounts(data, persona_id):
    # Reading audience data must never require a delivery route. Existing
    # desks can keep their previous scopes until the owner supplies this file.
    from .media import _routes, _destination
    from .postmill import _valid_id
    file = data / "audience-routes.json"
    try:
        file.lstat()
    except FileNotFoundError:
        routes = _routes(data / "draft-routes.json", persona_id)
        accounts = {key: _destination(value)[0] for key, value in routes.items()}
    else:
        accounts = _routes(file, persona_id)
    if any(key not in audience.PLATFORMS or not _valid_id(value) for key, value in accounts.items()):
        return set()
    return set(accounts.items())


def _audience_feedback(db, db_path, persona_id):
    row = db.execute("""SELECT n.topic,n.body,s.starts_on,s.ends_on,s.channels FROM learning_notes n
        LEFT JOIN audience_snapshots s ON s.note_id=n.id
        WHERE n.kind='analytics' AND n.run_id IS NULL ORDER BY s.ends_on DESC,n.id DESC LIMIT 1""").fetchone()
    if not row:
        return []
    if persona_id is None:
        # Unassigned research can use the workspace overview, including
        # legacy snapshots from before channel attribution was available.
        body = row["body"]
    else:
        if not row["channels"]:
            return []
        try:
            owned = _audience_accounts(Path(db_path).parent, persona_id)
        except (OSError, ValueError, RecursionError):
            return []
        channels = [c for c in json.loads(row["channels"]) if (c["platform"], c["id"]) in owned]
        if not channels:
            return []
        body = _audience_report(row["starts_on"], row["ends_on"], channels)
    return [{"topic": row["topic"], "note": body[:600], "kind": "analytics"}]


def planning_context(db_path, mode, topic, *, persona_id=None):
    init(db_path)
    words = _words(topic)
    from .editorial import _held_ids, reusable
    with closing(connect(db_path)) as db:
        held = set(_held_ids(db_path, db))
        # Select the eligible window first. Other modes, held work and
        # automatic metric refreshes cannot evict an operator's question.
        notes = db.execute("""SELECT n.topic,n.kind,n.body FROM learning_notes n LEFT JOIN runs r ON r.id=n.run_id
            WHERE (n.kind='operator' OR n.run_id IS NOT NULL) AND (n.run_id IS NULL OR r.mode=?)
            AND COALESCE(n.run_id,'') NOT IN (SELECT value FROM json_each(?))
            ORDER BY n.id DESC LIMIT 50""", (mode,json.dumps(sorted(held)))).fetchall()
        audience = _audience_feedback(db, db_path, persona_id) if mode == "openai" else []
        discoveries = db.execute("SELECT results FROM tool_runs ORDER BY id DESC LIMIT 3").fetchall()
        reviews = db.execute("""SELECT r.id,r.topic,t.result FROM tasks t JOIN runs r ON t.run_id=r.id
            WHERE t.role='critic' AND t.status='done' AND r.mode=? AND r.status='done'
            ORDER BY t.updated_at DESC LIMIT 16""", (mode,)).fetchall()
        board = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='editorial_rounds'").fetchone():
            board = db.execute("""SELECT r.id,r.topic,e.decision,e.reason FROM runs r
                JOIN editorial_rounds e ON e.run_id=r.id WHERE r.mode=? AND e.status='complete'
                ORDER BY e.created_at DESC LIMIT 32""", (mode,)).fetchall()
    ranked = sorted(notes, key=lambda n: -len(words & _words(n["topic"] + " " + n["body"])))
    reviews=[r for r in reviews if r["id"] not in held]
    relevant = sorted(reviews, key=lambda row: -len(words & _words(row["topic"])))[:4]
    fragments = reusable(db_path, mode, topic)
    feedback = [{"topic": n["topic"], "note": n["body"][:600], "kind": n["kind"]} for n in ranked[:6-len(audience)]]
    return {"reusable_fragments": fragments[:4], "tools": manifest(), "feedback": feedback + audience,
            "past_reviews": [{"topic": row["topic"], "feedback": json.loads(row["result"]).get("feedback", [])[:2]} for row in relevant],
            "editorial_outcomes": [{"topic": row["topic"], "decision": row["decision"], "reason": (row["reason"] or "")[:550]}
                for row in sorted((r for r in board if r["id"] not in held), key=lambda r: -len(words & _words(r["topic"])))[:4]],
            "scouted_tools": [card["repo"] for row in discoveries for card in json.loads(row["results"])[:2]]}


def _metric_text(items):
    # Prioritize named readership measures before applying the planning
    # budget, regardless of the order in the provider's response.
    metrics = []
    for key, item in items.items():
        previous = f" (previous {item['previous']})" if "previous" in item else ""
        metrics.append(f"{audience.METRICS[key]}: {item['total']}{previous}.")
    return metrics


def _audience_report(start, end, channels, overall=()):
    # Give each account its first observation before adding detail. Keep
    # whole values, even when several profiles share a channel.
    header = f"Postmill from {start} to {end}."
    if not channels and not overall:
        return header + " No supported counts were reported."
    groups = [("All channels", overall)] if overall else []
    counts = Counter(c["platform"] for c in channels)
    positions = Counter()
    for channel in channels:
        platform = channel["platform"]
        positions[platform] += 1
        label = platform.capitalize()
        if counts[platform] > 1:
            label += f" account {positions[platform]}"
        groups.append((label, channel["metrics"]))
    lines = [""] * len(groups)
    remaining = 600 - len(header)
    for i in range(max((len(values) for _, values in groups), default=0)):
        for j, (label, metrics) in enumerate(groups):
            if i < len(metrics):
                text = (" " if lines[j] else f" {label} · ") + metrics[i]
                if len(text) <= remaining:
                    lines[j] += text
                    remaining -= len(text)
    return header + "".join(lines)


def sync_audience(path, *, automatic=False):
    from .postmill import analytics, configured
    if automatic:
        if not configured():
            return False
        with closing(connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS audience_refresh (id INTEGER PRIMARY KEY, attempted_at INTEGER)")
            row=db.execute("SELECT attempted_at FROM audience_refresh WHERE id=1").fetchone()
            now=int(time.time())
            if row and now-row[0]<86400:
                return False
            db.execute("INSERT OR REPLACE INTO audience_refresh VALUES(1,?)",(now,))
    summary = analytics(days=7, completed=True)
    start, end = summary["from"], summary["to"]
    observations = list(audience.provider_channels(summary))
    channels = [{"platform": platform, "id": ident, "metrics": _metric_text(metrics)}
                for platform, ident, metrics in observations if metrics]
    channels.sort(key=lambda c: (c["platform"],c["id"]))
    body = _audience_report(start, end, channels, _metric_text(audience.provider_metrics(summary.get("kpis", []))))
    encoded = json.dumps(channels, sort_keys=True)
    # A refreshed reporting period replaces its own observation. Keep the
    # account mapping local, separate from the public Learning page.
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        audience.record_postmill(db, summary, observations)
        old = db.execute("""SELECT s.note_id,s.channels,n.body FROM audience_snapshots s
            JOIN learning_notes n ON n.id=s.note_id WHERE starts_on=? AND ends_on=?""",(start,end)).fetchone()
        if old is None:
            note = _store_note(db, "analytics", "Audience observations", body)
            db.execute("INSERT INTO audience_snapshots(starts_on,ends_on,note_id,channels) VALUES(?,?,?,?)",
                       (start,end,note,encoded))
        elif old["channels"] != encoded or old["body"] != body:
            db.execute("UPDATE learning_notes SET body=?,created_at=? WHERE id=?", (body,int(time.time()),old["note_id"]))
            db.execute("UPDATE audience_snapshots SET channels=? WHERE note_id=?", (encoded,old["note_id"]))
    return True
