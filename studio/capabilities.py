"""Tools available to the planner and durable editorial feedback shared across runs."""
import base64
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
import time
import subprocess
from . import local_tools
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


def planning_context(db_path, mode, topic):
    init(db_path)
    state = learning_state(db_path)
    words = _words(topic)
    from .editorial import _held_ids, reusable
    with closing(connect(db_path)) as db:
        held = set(_held_ids(db_path, db))
        modes = dict(db.execute("SELECT id,mode FROM runs"))
        notes = [note for note in state["notes"]
                 if not note["run_id"] or (note["run_id"] not in held and modes.get(note["run_id"]) == mode)]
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
    return {"reusable_fragments": fragments[:4], "tools": manifest(), "feedback": [{"topic": n["topic"], "note": n["body"][:600], "kind": n["kind"]} for n in ranked[:6]],
            "past_reviews": [{"topic": row["topic"], "feedback": json.loads(row["result"]).get("feedback", [])[:2]} for row in relevant],
            "editorial_outcomes": [{"topic": row["topic"], "decision": row["decision"], "reason": (row["reason"] or "")[:550]}
                for row in sorted((r for r in board if r["id"] not in held), key=lambda r: -len(words & _words(r["topic"])))[:4]],
            "scouted_tools": [card["repo"] for row in state["discoveries"][:3] for card in row["results"][:2]]}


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
    summary=analytics()
    lines=[f"Postmill from {summary['from']} to {summary['to']}."]
    for item in summary.get("kpis",[])[:5]:
        lines.append(f"{item.get('label') or item.get('metric')}: {item.get('total')} (previous {item.get('previousTotal','unknown')}).")
    add_note(path,"analytics","Audience observations"," ".join(lines)[:590])
    return True
