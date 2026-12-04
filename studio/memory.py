"""AiDA-inspired, local editorial memory. Episode originals remain inspectable."""

from . import keypool, triage
from contextlib import closing
import hashlib
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .swarm import model_provider

MODES = ("demo", "openai")
SCOPES = ("private", "project")
DAY = 86400
EMBED_CANDIDATES = 40
EMBED_DIMENSIONS = 256
EMBED_MIN_RELEVANCE = 0.34
EMBED_TIMEOUT = 15
STOP = {"the", "and", "for", "how", "what", "when", "why", "can", "does", "with", "from", "about", "which"}
DDL = """
CREATE TABLE IF NOT EXISTS desk_memories (
 id INTEGER PRIMARY KEY,
 persona_id TEXT NOT NULL,
 mode TEXT NOT NULL CHECK (mode IN ('demo','openai')),
 scope TEXT NOT NULL CHECK (scope IN ('private','project')),
 kind TEXT NOT NULL CHECK (kind IN ('episodic','core','reflection')),
 episode_kind TEXT NOT NULL,
 origin TEXT NOT NULL,
 context_id TEXT NOT NULL,
 topic TEXT NOT NULL,
 body TEXT NOT NULL,
 summary TEXT NOT NULL,
 importance REAL NOT NULL CHECK (importance BETWEEN 0 AND 1),
 provenance TEXT NOT NULL,
 parent_ids TEXT NOT NULL,
 created_at INTEGER NOT NULL,
 access_count INTEGER NOT NULL DEFAULT 0,
 last_access INTEGER,
 summary_count INTEGER NOT NULL DEFAULT 0,
 UNIQUE (persona_id, mode, scope, origin)
);
CREATE INDEX IF NOT EXISTS desk_memory_scope
 ON desk_memories(persona_id, mode, scope, kind, created_at);
CREATE TABLE IF NOT EXISTS desk_memory_vectors (
 persona_id TEXT NOT NULL,
 mode TEXT NOT NULL,
 scope TEXT NOT NULL,
 model TEXT NOT NULL,
 input_key TEXT NOT NULL,
 digest TEXT NOT NULL,
 vector TEXT NOT NULL,
 PRIMARY KEY (persona_id,mode,scope,model,input_key)
);
CREATE TABLE IF NOT EXISTS desk_memory_embedding_receipts (
 id INTEGER PRIMARY KEY,
 persona_id TEXT NOT NULL,
 mode TEXT NOT NULL,
 scope TEXT NOT NULL,
 model TEXT NOT NULL,
 status TEXT NOT NULL,
 input_count INTEGER NOT NULL,
 tokens INTEGER NOT NULL,
 created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS desk_embedding_scope
 ON desk_memory_embedding_receipts(persona_id,mode,scope,created_at);
"""


def _connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def init(path):
    with closing(_connect(path)) as db:
        db.executescript(DDL)


def _bound(persona_id, mode, scope):
    if not isinstance(persona_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", persona_id):
        raise ValueError("Invalid memory persona.")
    if mode not in MODES or scope not in SCOPES:
        raise ValueError("Invalid memory mode or scope.")
    return persona_id, mode, scope


def _words(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.casefold())) - STOP


def _sentence(text, limit):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    end = text.rfind(" ", 0, limit - 1)
    return text[:end if end > limit // 2 else limit - 1] + "…"


def _related(left, right):
    a, b = _words(left), _words(right)
    overlap = len(a & b)
    return overlap >= 2 and overlap / max(len(a), len(b)) >= 0.45 or bool(a and a == b)


def _source_identity(url):
    return url._replace(netloc=url.netloc.lower(), fragment="", query="").geturl().rstrip("/")


def _sources(entries):
    found = {}
    for item in entries if isinstance(entries, list) else ():
        if not isinstance(item, dict):
            continue
        raw = item.get("url")
        if not isinstance(raw, str) or len(raw) > 650:
            continue
        try:
            url = urlsplit(raw)
        except ValueError:
            continue
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            continue
        found.setdefault(_source_identity(url), {
            "id": _sentence(str(item.get("id", "")), 100),
            "title": _sentence(str(item.get("title", "")), 220),
            "url": raw,
            "status": _sentence(str(item.get("status", "")), 140),
        })
        if len(found) >= 10:
            break
    return list(found.values())


def _json(value, default):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _topic(body):
    return _sentence(body.split("\n", 1)[0], 220)


def _strength(kind, topic, beat, evidence):
    baseline = {"note": 0.47, "field_note": 0.53, "research": 0.48, "idle": 0.17, "reviewed_episode": 0.60}[kind]
    terms = _words(topic)
    relevance = len(terms & _words(beat)) / max(1, len(terms))
    return min(0.78, baseline + 0.10 * relevance + 0.06 * bool(evidence))


def _insert(db, location, *, kind, episode_kind, origin, context_id, topic, body,
            importance, provenance, created_at, parents=()):
    result = db.execute(
        """INSERT OR IGNORE INTO desk_memories
           (persona_id,mode,scope,kind,episode_kind,origin,context_id,topic,body,summary,
            importance,provenance,parent_ids,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (*location, kind, episode_kind, origin, context_id, _sentence(topic, 240),
         body[:2000], _sentence(body, 300), importance, json.dumps(provenance),
         json.dumps(list(parents)), created_at),
    )
    return result.lastrowid if result.rowcount else None


def _incident(provenance):
    return provenance.get("run_id") or provenance.get("origin")


def _urls(provenance):
    return {
        _source_identity(urlsplit(item["url"]))
        for item in provenance.get("sources", [])
    }


def _held_runs(path, db):
    held = set(triage.held_runs(path))
    if held and "editorial_parent" in _table(db, "runs"):
        held = {
            row["id"] for row in db.execute(
                """WITH RECURSIVE withheld(id) AS (
                     SELECT value FROM json_each(?) UNION
                     SELECT r.id FROM runs r JOIN withheld w ON r.editorial_parent=w.id
                   ) SELECT id FROM withheld""",
                (json.dumps(sorted(held)),),
            )
        }
    return held


def _held_decisions(db, location, held):
    if not held or not _table(db, "persona_decisions"):
        return set()
    return {
        f"decision:{row['id']}" for row in db.execute(
            """SELECT id FROM persona_decisions WHERE persona_id=? AND mode=?
               AND run_id IN (SELECT value FROM json_each(?))""",
            (*location[:2], _hidden_parameter(held)),
        )
    }


def _hidden_memory_ids(path, db, location, held=None):
    held = _held_runs(path, db) if held is None else held
    unapproved = _unapproved_episodes(db, location)
    if not held and not unapproved:
        return set()
    decisions = _held_decisions(db, location, held)
    rows = db.execute(
        """SELECT id,origin,context_id,provenance,parent_ids FROM desk_memories
           WHERE persona_id=? AND mode=? AND scope=?""", location,
    ).fetchall()
    dependents = {}
    blocked = set()
    for row in rows:
        provenance = _json(row["provenance"], {})
        run_id = provenance.get("run_id")
        from_campaign = run_id in held or row["context_id"] in held or row["origin"].removeprefix("run:") in held
        if row["origin"].startswith("run:") and row["origin"][4:] in unapproved:
            from_campaign = True
        from_decision = row["origin"].removeprefix("reflection:") in decisions
        if from_campaign or from_decision:
            blocked.add(row["id"])
        parents = _json(row["parent_ids"], [])
        if isinstance(provenance.get("original_episode_ids"), list):
            parents.extend(provenance["original_episode_ids"])
        for parent in parents:
            dependents.setdefault(parent, set()).add(row["id"])
    stack = list(blocked)
    while stack:
        children = dependents.get(stack.pop(), set()) - blocked
        blocked.update(children)
        stack.extend(children)
    return blocked


def _hidden_parameter(ids):
    return json.dumps(sorted(ids))


def _promote(path, db, location, inserted_ids, now, held):
    """Consolidate recurring topics using independent episodes and primary links."""
    if not inserted_ids:
        return
    hidden = _hidden_parameter(_hidden_memory_ids(path, db, location, held))
    candidates = db.execute(
        """SELECT * FROM desk_memories WHERE persona_id=? AND mode=? AND scope=?
           AND kind='episodic' AND episode_kind IN ('field_note','reviewed_episode')
           AND id NOT IN (SELECT value FROM json_each(?))
           ORDER BY created_at DESC,id DESC LIMIT 300""",
        (*location, hidden),
    ).fetchall()
    cores = db.execute(
        """SELECT * FROM desk_memories WHERE persona_id=? AND mode=? AND scope=? AND kind='core'
           AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY id DESC LIMIT 200""",
        (*location, hidden),
    ).fetchall()
    latest = [item for item in candidates if item["id"] in inserted_ids]
    candidate_data = [(row, _json(row["provenance"], {})) for row in candidates]
    for item in latest:
        proof = _json(item["provenance"], {})
        if not _urls(proof):
            continue
        corroborator = next(
            (
                (row, provenance)
                for row, provenance in candidate_data
                if item["id"] != row["id"]
                and _related(item["topic"], row["topic"])
                and _incident(proof) != _incident(provenance)
                and _urls(provenance)
                and not _urls(proof) & _urls(provenance)
            ), None,
        )
        if corroborator is None:
            continue
        other, other_proof = corroborator
        existing = next((core for core in cores if _related(core["topic"], item["topic"])), None)
        parent_ids = sorted((item["id"], other["id"]))
        provenance = {
            "method": "independent topic recurrence",
            "sources": _sources([*proof.get("sources", []), *other_proof.get("sources", [])]),
            "interpretation": "Recurring editorial subject. Inspect the source and episode behind each claim.",
        }
        if existing:
            parents = list(dict.fromkeys([*_json(existing["parent_ids"], []), *parent_ids]))[:8]
            if parents != _json(existing["parent_ids"], []):
                marks = ",".join("?" for _ in parents)
                ancestors = db.execute(
                    f"SELECT provenance FROM desk_memories WHERE id IN ({marks})", parents
                ).fetchall()
                provenance["sources"] = _sources([
                    source
                    for row in ancestors
                    for source in _json(row["provenance"], {}).get("sources", [])
                ])
                db.execute(
                    "UPDATE desk_memories SET parent_ids=?,provenance=? WHERE id=?",
                    (json.dumps(parents), json.dumps(provenance), existing["id"]),
                )
                cores[cores.index(existing)] = db.execute(
                    "SELECT * FROM desk_memories WHERE id=?", (existing["id"],)
                ).fetchone()
            continue
        first = min((item, other), key=lambda row: row["id"])
        body = f"The desk returned to this subject in episodes backed by independent references. {first['topic']}"
        core_id = _insert(
            db, location, kind="core", episode_kind="recurrence",
            origin=f"core:{parent_ids[0]}:{parent_ids[1]}",
            context_id="", topic=first["topic"], body=body, importance=0.88,
            provenance=provenance, parents=parent_ids, created_at=now,
        )
        if core_id:
            cores.append(db.execute("SELECT * FROM desk_memories WHERE id=?", (core_id,)).fetchone())


def _table(db, name):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({name})")}


def _unapproved_episodes(db, location):
    if not _table(db, "editorial_rounds"):
        return set()
    from .editorial import LATEST_REVIEW
    return {row["id"] for row in db.execute(
        f"""SELECT r.id FROM runs r WHERE r.mode=? AND json_extract(r.persona,'$.id')=?
            AND COALESCE(({LATEST_REVIEW}),'')!='release'""", (location[1], location[0]),
    )}


def sync(path, persona_id, mode):
    """Import trusted existing desk rows under their recorded persona and mode."""
    location = _bound(persona_id, mode, "private")
    init(path)
    inserted = set()
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        held = _held_runs(path, db)
        withheld = _hidden_parameter(held)
        profile = db.execute("SELECT beat FROM personas WHERE id=?", (persona_id,)).fetchone() if _table(db, "personas") else None
        beat = profile["beat"] if profile else ""
        columns = _table(db, "persona_notes")
        if columns and ("mode" in columns or mode == "demo"):
            # Mode-less historical rows belong to the demo partition only.
            scope = "AND COALESCE(n.mode,'demo')=?" if "mode" in columns else ""
            args = (persona_id, mode, *location) if scope else (persona_id, *location)
            notes = db.execute(
                f"""SELECT n.* FROM persona_notes n WHERE n.persona_id=? {scope}
                    AND NOT EXISTS (SELECT 1 FROM desk_memories m
                      WHERE m.persona_id=? AND m.mode=? AND m.scope=? AND m.origin='note:'||n.id)
                    ORDER BY n.id LIMIT 160""", args,
            ).fetchall()
            for note in notes:
                body = _sentence(note["body"], 1500)
                topic = _topic(note["body"])
                origin = f"note:{note['id']}"
                inserted.add(_insert(
                    db, location, kind="episodic", episode_kind="note", origin=origin,
                    context_id="", topic=topic, body=body,
                    importance=_strength("note", topic, beat, []), created_at=note["created_at"],
                    provenance={"origin": origin, "operator_authored": True, "sources": []},
                ))
        if _table(db, "persona_decisions"):
            decisions = db.execute(
                """SELECT d.* FROM persona_decisions d WHERE d.persona_id=? AND d.mode=?
                   AND d.action IN ('idle','field_note','research')
                   AND COALESCE(d.run_id,'') NOT IN (SELECT value FROM json_each(?))
                   AND NOT EXISTS (SELECT 1 FROM desk_memories m WHERE m.persona_id=?
                     AND m.mode=? AND m.scope=? AND m.origin='decision:'||d.id)
                   ORDER BY d.id LIMIT 160""",
                (persona_id, mode, withheld, *location),
            ).fetchall()
            for decision in decisions:
                topic = _topic(decision["subject"])
                kind = decision["action"]
                proof = _sources(_json(decision["evidence"], []))
                origin = f"decision:{decision['id']}"
                body = " ".join(part for part in (decision["note"], decision["reason"]) if part)
                inserted.add(_insert(
                    db, location, kind="episodic", episode_kind=kind, origin=origin,
                    context_id=decision["run_id"] or "", topic=topic, body=body,
                    importance=_strength(kind, topic, beat, proof), created_at=decision["created_at"],
                    provenance={"origin": origin, "run_id": decision["run_id"], "sources": proof,
                                "interpretation": "Recorded desk decision or field note."},
                ))
        if "persona" in _table(db, "runs"):
            unapproved = _unapproved_episodes(db, location)
            runs = db.execute(
                """SELECT r.id,r.topic,r.result,r.updated_at FROM runs r WHERE r.status='done'
                   AND r.mode=? AND json_extract(r.persona,'$.id')=?
                   AND r.id NOT IN (SELECT value FROM json_each(?))
                   AND NOT EXISTS (SELECT 1 FROM desk_memories m WHERE m.persona_id=?
                     AND m.mode=? AND m.scope=? AND m.origin='run:'||r.id)
                   ORDER BY r.updated_at LIMIT 160""",
                (mode, persona_id, _hidden_parameter(held | unapproved), *location),
            ).fetchall()
            for run in runs:
                result = _json(run["result"], {})
                if not isinstance(result, dict):
                    result = {}
                proof = _sources(result.get("sources", []))
                topic = _topic(run["topic"])
                body = f"This desk completed a reviewed draft titled {result.get('title') or topic}."
                question = result.get("next_question")
                if isinstance(question, str) and question.strip():
                    body += " The editor proposed a follow-up. " + _sentence(question, 240)
                origin = f"run:{run['id']}"
                inserted.add(_insert(
                    db, location, kind="episodic", episode_kind="reviewed_episode", origin=origin,
                    context_id=run["id"], topic=topic, body=body,
                    importance=_strength("reviewed_episode", topic, beat, proof), created_at=int(run["updated_at"]),
                    provenance={"origin": origin, "run_id": run["id"], "sources": proof,
                                "interpretation": "Studio-reviewed draft. Follow referenced evidence to verify technical claims."},
                ))
        inserted.discard(None)
        _promote(path, db, location, inserted, int(time.time()), held)
    return len(inserted)


def _view(row, *, recalled=False):
    output = dict(row)
    output["provenance"] = _json(output["provenance"], {})
    output["parent_ids"] = _json(output["parent_ids"], [])
    importance = output["importance"]
    output["importance_label"] = "high" if importance >= 0.82 else "medium" if importance >= 0.40 else "low"
    output["salience"] = output["importance_label"]
    if recalled and output["summary_count"]:
        output["body"] = output["summary"]
    return output


def archive(path, persona_id, mode, *, scope="private", limit=60):
    location = _bound(persona_id, mode, scope)
    init(path)
    with closing(_connect(path)) as db:
        hidden = _hidden_parameter(_hidden_memory_ids(path, db, location))
        return [
            _view(row) for row in db.execute(
                """SELECT * FROM desk_memories WHERE persona_id=? AND mode=? AND scope=?
                   AND id NOT IN (SELECT value FROM json_each(?))
                   ORDER BY created_at DESC,id DESC LIMIT ?""",
                (*location, hidden, max(1, min(120, int(limit)))),
            )
        ]


def _level(row, now):
    age = max(0, now - max(row["created_at"], row["last_access"] or 0)) / DAY
    interval = 7 + 32 * row["importance"] + (60 if row["kind"] == "core" else 0)
    return min(2, int(age / interval))


def _embedding_model():
    model = os.environ.get("STUDIO_EMBED_MODEL", "text-embedding-3-small")
    return model if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", model) else "text-embedding-3-small"


def _semantic_enabled(mode, scope):
    return (
        mode == "openai" and scope == "private"
        and os.environ.get("STUDIO_SEMANTIC_RECALL") == "1"
        and model_provider() == "api"
        and keypool.configured("general")
    )


def semantic_state(path, persona_id, mode, *, scope="private"):
    location = _bound(persona_id, mode, scope)
    init(path)
    with closing(_connect(path)) as db:
        rows = db.execute(
            """SELECT model,status,input_count,tokens,created_at
               FROM desk_memory_embedding_receipts WHERE persona_id=? AND mode=? AND scope=?
               ORDER BY id DESC LIMIT 12""", location,
        ).fetchall()
        counts = db.execute(
            """SELECT COUNT(*) AS calls, COALESCE(SUM(tokens),0) AS input_tokens
               FROM desk_memory_embedding_receipts WHERE persona_id=? AND mode=? AND scope=?""",
            location,
        ).fetchone()
    return {
        "enabled": _semantic_enabled(mode, scope),
        "model": _embedding_model(),
        **dict(counts),
        "receipts": [dict(row) for row in rows],
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request_embeddings(model, texts, api_key):
    payload = {"model": model, "input": texts, "encoding_format": "float"}
    if model.startswith("text-embedding-3-"):
        payload["dimensions"] = EMBED_DIMENSIONS
    request = urllib.request.Request(
        "https://api.openai.com/v1/embeddings",
        json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=EMBED_TIMEOUT) as reply:
            body = reply.read(1_250_001)
    except urllib.error.HTTPError:
        raise
    if len(body) > 1_250_000:
        raise ValueError("Embedding response exceeded local size limit.")
    response = json.loads(body)
    items = sorted(response["data"], key=lambda item: item["index"])
    if [item["index"] for item in items] != list(range(len(texts))):
        raise ValueError("Unexpected embedding batch indices.")
    vectors = [item["embedding"] for item in items]
    counts = response.get("usage") or {}
    tokens = counts.get("prompt_tokens", counts.get("total_tokens", 0))
    return vectors, max(0, int(tokens))


def _valid_vector(vector):
    return (
        isinstance(vector, list)
        and 1 <= len(vector) <= 4096
        and all(type(value) in (int, float) and math.isfinite(value) for value in vector)
    )


def _cosine(left, right):
    if len(left) != len(right):
        return None
    size = math.sqrt(sum(value * value for value in left) * sum(value * value for value in right))
    return sum(a * b for a, b in zip(left, right)) / size if size else None


def _semantic_scores(path, location, query, candidates, now):
    if not _semantic_enabled(location[1], location[2]) or not query.strip() or not candidates:
        return {}
    with closing(_connect(path)) as db:
        hidden = _hidden_memory_ids(path, db, location)
    candidates = [(row, rank) for row, rank in candidates if row["id"] not in hidden]
    if not candidates:
        return {}
    model = _embedding_model()
    recent = [row for row, _ in candidates[:30]]
    prioritized = sorted(candidates, key=lambda pair: (pair[1], pair[0]["importance"]), reverse=True)
    selected = {row["id"]: row for row in recent}
    for row, _ in prioritized:
        if len(selected) >= EMBED_CANDIDATES:
            break
        selected[row["id"]] = row
    inputs = {"query": _sentence(query, 900)}
    inputs.update(
        (str(row["id"]), _sentence(f"{row['topic']}\n{row['body']}", 900))
        for row in selected.values()
    )
    digests = {key: hashlib.sha256(text.encode()).hexdigest() for key, text in inputs.items()}
    marks = ",".join("?" for _ in inputs)
    cached = {}
    with closing(_connect(path)) as db:
        matches = db.execute(
            f"""SELECT input_key,digest,vector FROM desk_memory_vectors
                WHERE persona_id=? AND mode=? AND scope=? AND model=? AND input_key IN ({marks})""",
            (*location, model, *inputs),
        ).fetchall()
        for row in matches:
            if digests[row["input_key"]] == row["digest"]:
                value = _json(row["vector"], None)
                if _valid_vector(value):
                    cached[row["input_key"]] = value
    pending = [key for key in inputs if key not in cached]
    if pending:
        tokens = 0
        status = "error"
        updates = {}
        try:
            with keypool.lease("general") as slot:
                try:
                    vectors, tokens = _request_embeddings(model, [inputs[key] for key in pending], slot.key)
                except urllib.error.HTTPError as error:
                    if error.code == 429:
                        try:
                            reason=json.loads(error.read(8192)).get("error",{}).get("code")
                        except (OSError,ValueError,AttributeError):
                            reason=None
                        if reason in ("insufficient_quota","billing_hard_limit_reached"):
                            slot.block(group=True)
                        else:
                            slot.cooldown(keypool.retry_after(error.headers))
                    elif error.code in (401,403):
                        slot.block(group=False)
                    error.close()
                    raise RuntimeError("Embedding capacity unavailable.") from None
            if len(vectors) != len(pending) or not all(_valid_vector(value) for value in vectors):
                raise ValueError("Unexpected embedding vector shape.")
            if len({len(vector) for vector in [*cached.values(), *vectors]}) != 1:
                raise ValueError("Unexpected embedding dimensions.")
            updates = dict(zip(pending, vectors))
            status = "ok"
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            pass
        with closing(_connect(path)) as db, db:
            db.execute(
                """INSERT INTO desk_memory_embedding_receipts
                   (persona_id,mode,scope,model,status,input_count,tokens,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (*location, model, status, len(pending), tokens, now),
            )
            db.executemany(
                """INSERT OR REPLACE INTO desk_memory_vectors
                   (persona_id,mode,scope,model,input_key,digest,vector) VALUES (?,?,?,?,?,?,?)""",
                [(*location, model, key, digests[key], json.dumps(vector)) for key, vector in updates.items()],
            )
        cached.update(updates)
    query_vector = cached.get("query")
    if query_vector is None:
        return {}
    scores = {}
    for memory_id in selected:
        vector = cached.get(str(memory_id))
        if vector is not None:
            score = _cosine(query_vector, vector)
            if score is not None:
                scores[memory_id] = score
    return scores


def recall(path, persona_id, mode, query, *, scope="private", context_id=None, limit=8,
           mark_used=False, now=None):
    """Scoped lexical and optional vector relevance, re-ranked by context and salience."""
    location = _bound(persona_id, mode, scope)
    init(path)
    now = int(time.time()) if now is None else int(now)
    query = str(query or "")[:1200]
    query_words = _words(query)
    with closing(_connect(path)) as db:
        hidden = _hidden_parameter(_hidden_memory_ids(path, db, location))
        rows = db.execute(
            """SELECT * FROM desk_memories WHERE persona_id=? AND mode=? AND scope=?
               AND id NOT IN (SELECT value FROM json_each(?))
               ORDER BY (kind='core') DESC,created_at DESC,id DESC LIMIT 1000""", (*location, hidden),
        ).fetchall()
    candidates = []
    for row in rows:
        terms = _words(row["topic"] + " " + row["body"])
        candidates.append((row, len(query_words & terms) / max(1, len(query_words))))
    # Call outside of SQLite transactions. The persona check-in owns the usage lease.
    semantic = _semantic_scores(path, location, query, candidates, now) if mark_used else {}
    candidates = [
        (row, lexical) for row, lexical in candidates
        if not query_words or lexical or semantic.get(row["id"], -1) >= EMBED_MIN_RELEVANCE
    ]

    def evidence_relevance(row, lexical):
        similarity = semantic.get(row["id"])
        return lexical if similarity is None else 0.3 * lexical + 0.7 * max(0, similarity)

    candidates.sort(key=lambda pair: (evidence_relevance(*pair), pair[0]["importance"]), reverse=True)
    ranked = []
    for row, lexical in candidates[:80]:
        age = max(0, now - row["created_at"]) / DAY
        recency = 2 ** (-age / 30)
        strength = min(1.0, math.log1p(row["access_count"]) / 3)
        relevance = evidence_relevance(row, lexical)
        score = 0.64 * relevance + 0.22 * row["importance"] + 0.09 * recency + 0.05 * strength
        if context_id and row["context_id"] == context_id:
            score += 0.1
        if row["kind"] == "reflection":
            score -= 0.08
        ranked.append((score, row))
    ranked.sort(key=lambda pair: (pair[0], pair[1]["created_at"], pair[1]["id"]), reverse=True)
    recalled = []
    with closing(_connect(path)) as db, db:
        hidden_ids = _hidden_memory_ids(path, db, location)
        ranked = [(score, row) for score, row in ranked if row["id"] not in hidden_ids]
        for score, row in ranked[:max(1, min(24, int(limit)))]:
            compact = max(row["summary_count"], _level(row, now))
            record = dict(row)
            if compact > row["summary_count"]:
                record["summary_count"] = compact
                record["summary"] = _sentence(row["body"], 300 if compact == 1 else 145)
            if mark_used:
                record["access_count"] += 1
                record["last_access"] = now
                db.execute(
                    """UPDATE desk_memories SET last_access=MAX(?,COALESCE(last_access,0)),
                       access_count=access_count+1,
                       summary=CASE WHEN summary_count<=? THEN ? ELSE summary END,
                       summary_count=MAX(?,summary_count) WHERE id=?""",
                    (now, compact, record["summary"], compact, row["id"]),
                )
            similarity = semantic.get(row["id"])
            recalled.append({
                **_view(record, recalled=True),
                "score": round(score, 4),
                "ranking": "semantic+lexical" if similarity is not None else "lexical",
                "semantic_score": round(similarity, 4) if similarity is not None else None,
            })
    return recalled


def reflect(path, persona_id, mode, body, parent_ids, *, scope="private", topic="", origin=None):
    """Persist an explicitly attributed hypothesis from at least two visible cores."""
    location = _bound(persona_id, mode, scope)
    if not isinstance(body, str) or not 10 <= len(body.strip()) <= 1600:
        raise ValueError("Reflection needs 10–1600 characters.")
    if not isinstance(parent_ids, (list, tuple)) or not 2 <= len(parent_ids) <= 5:
        raise ValueError("Reflection needs two to five core memory IDs.")
    if any(type(key) is not int or key < 1 for key in parent_ids) or len(set(parent_ids)) != len(parent_ids):
        raise ValueError("Reflection needs distinct core memory IDs.")
    init(path)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        held = _held_runs(path, db)
        hidden = _hidden_memory_ids(path, db, location, held)
        if origin in _held_decisions(db, location, held):
            raise ValueError("The decision that produced this reflection is withheld.")
        records = []
        seen_episodes = set()
        for key in sorted(parent_ids):
            if key in hidden:
                raise ValueError("Reflection parents must be visible core memories from this desk and mode.")
            row = db.execute(
                """SELECT * FROM desk_memories WHERE id=? AND persona_id=? AND mode=?
                   AND scope=? AND kind='core'""", (key, *location),
            ).fetchone()
            if not row:
                raise ValueError("Reflection parents must be visible core memories from this desk and mode.")
            episodes = set(_json(row["parent_ids"], []))
            if len(episodes) < 2 or not episodes.difference(seen_episodes):
                raise ValueError("Reflection parents need independent original episodes.")
            seen_episodes.update(episodes)
            records.append(row)
        source_list = _sources([
            source for row in records for source in _json(row["provenance"], {}).get("sources", [])
        ])
        label = _topic(str(topic or records[0]["topic"]))
        receipt = origin if isinstance(origin, str) and 1 <= len(origin) <= 100 else ""
        if not receipt:
            receipt = hashlib.sha256(json.dumps([sorted(parent_ids), body.strip()]).encode()).hexdigest()[:24]
        origin_key = f"reflection:{receipt}"
        reflection_id = _insert(
            db, location, kind="reflection", episode_kind="model_reflection", origin=origin_key,
            context_id="", topic=label, body="Working hypothesis. " + body.strip(), importance=0.58,
            provenance={"method": "model reflection", "sources": source_list,
                        "original_episode_ids": sorted(seen_episodes),
                        "interpretation": "Derived hypothesis pending independent validation."},
            parents=sorted(parent_ids), created_at=int(time.time()),
        )
        if reflection_id is None:
            reflection_id = db.execute(
                "SELECT id FROM desk_memories WHERE persona_id=? AND mode=? AND scope=? AND origin=?",
                (*location, origin_key),
            ).fetchone()["id"]
        if reflection_id in hidden:
            raise ValueError("Reflection lineage is withheld from this desk.")
        return _view(db.execute("SELECT * FROM desk_memories WHERE id=?", (reflection_id,)).fetchone())
