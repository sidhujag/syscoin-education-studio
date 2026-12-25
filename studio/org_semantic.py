"""Local meaning search over notes, working styles, public roles and shared references.

The worker reads short batches, embeds outside the database and rechecks the
revision before storing it. Queries never get indexed. Every read joins back
to an authorized source record before ranking, including during reindexing.
"""

import heapq
import logging
import math
import operator
import sqlite3

from . import org_knowledge as knowledge

LOG = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_outlooks (
 id INTEGER PRIMARY KEY REFERENCES org_turns(id),
 member_id TEXT NOT NULL REFERENCES org_members(id), body TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_outlook_owner ON org_outlooks(member_id,id DESC);
CREATE TABLE IF NOT EXISTS org_vector_format (
 id INTEGER PRIMARY KEY CHECK(id=1), tag TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS org_vectors (
 family TEXT NOT NULL, ref NOT NULL, part TEXT NOT NULL,
 model TEXT NOT NULL, vector BLOB NOT NULL,
 PRIMARY KEY(family,ref,part)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS org_vector_note_changed
 AFTER UPDATE OF withdrawn_at,superseded_by,title,body ON org_notes BEGIN
   DELETE FROM org_vectors WHERE family='note' AND ref=NEW.id;
 END;
CREATE TRIGGER IF NOT EXISTS org_vector_profile_changed
 AFTER UPDATE OF role,personality,interests,active ON org_members BEGIN
   DELETE FROM org_vectors WHERE family='person' AND ref=NEW.id;
 END;
"""

# Profile search includes only the public role and self-description. Never
# put a person's private history, journal, mail or project activity here.
_DOCUMENTS = {
    "note": ("org_notes", "withdrawn_at IS NULL AND superseded_by IS NULL", "title,body"),
    "outlook": ("org_outlooks", "1", "body"),
    "trait": ("org_traits", "ended_by IS NULL", "text"),
    "person": ("org_members", "active=1", "role,personality,interests"),
}

# The hosted workspace adds two explicitly public sources to its existing
# batch. Neither author identity nor a private or team guide is embedded.
_PUBLIC = {
    "guide": ("org_guide_catalog", "1", "title,summary,example,url,version,checked", "position"),
    "lesson": ("org_field_reports", "withdrawn IS NULL", "topic,title,body,created", "id"),
}


def _source(family):
    return _PUBLIC[family] if family in _PUBLIC else (*_DOCUMENTS[family], "id")


def _installed(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def _watch(db, family):
    # Install only while publishing the first batch. Older images have no
    # field-report table, and even a current workspace may never create one.
    table, _, _, key = _PUBLIC[family]
    for action in ("delete", "update"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_vector_{family}_{action}
            AFTER {action} ON {table} BEGIN
              DELETE FROM org_vectors WHERE family='{family}'
                AND ref IN (OLD.{key}, CAST(OLD.{key} AS TEXT));
            END""")


def _parts(family, row):
    if family == "trait":
        return [("text",row["text"])]
    if family == "person":
        return [(k,row[k]) for k in ("role","personality","interests") if row[k].strip()]
    if family == "guide":
        return [(k,row[k]) for k in ("title","summary","example") if row[k]]
    # Short overlapping windows keep an example near the end of a long note findable.
    text = row["body"]
    parts = [("title",row["title"])] if family == "note" else []
    if family == "lesson":
        parts.append(("title", " ".join(dict.fromkeys((row["topic"], row["title"])))))
    start = 0
    while start < len(text):
        end = min(len(text), start+360)
        if end < len(text):
            end = text.rfind(" ", start+240, end) if " " in text[start+240:end] else end
        parts.append((str(start), text[start:end]))
        if end == len(text):
            break
        start = end-50
    return parts


def _pending(db, family, limit, after):
    table, where, fields, key = _source(family)
    if family in _PUBLIC and not _installed(db, table):
        return []
    first = -1 if family=="guide" else 0  # Catalog positions begin at zero.
    # ref is untyped (integer document IDs and text member IDs). Equality
    # with a typed integer column can scan the whole family for every row.
    # Probe the (family, ref) key for the native ID and its decimal text,
    # here and in status, without casting the indexed column.
    def batch(low):
        return list(db.execute(f"""SELECT s.rowid AS position,s.{key} AS id,{fields} FROM {table} s
              WHERE s.rowid>? AND {where} AND NOT EXISTS (
              SELECT 1 FROM org_vectors v WHERE v.family=? AND v.ref IN (s.{key}, CAST(s.{key} AS TEXT)))
              ORDER BY s.rowid LIMIT ?""",(low,family,limit)))
    if after is None:
        after = first
    return batch(after) or (batch(first) if after!=first else [])


class Index:
    def __init__(self, encoder, *, public=False):
        self.encoder = encoder
        self.families = (*_DOCUMENTS, *_PUBLIC) if public else tuple(_DOCUMENTS)
        self.ready = False
        self.prepared = False
        self._format_tag = None
        self.after = {}

    def update(self, path, limit=6):
        from .org_store import database
        if not self.prepared:
            # Probe both language models on systems that can upgrade them
            # independently. A stable tag is sufficient for a pinned model.
            tag = getattr(self.encoder,"tag",None)
            if not tag:
                probe = self.encoder.encode(["A book in the library.", "¿Dónde está la brújula?"],query=True)
                tag = "|".join(item[0] for item in probe if item)
                if not tag:
                    return 0
            tag += ":windows-v1"
            with database(path,write=True) as db:
                native = getattr(db, "vectors", None)
                if native:
                    from .pg_vectors import FORMAT
                    tag += FORMAT
                prior = db.execute("SELECT tag FROM org_vector_format").fetchone()
                reset = not prior or prior[0] != tag
                if native:
                    native.prepare(db, reset)
                if reset:
                    db.execute("DELETE FROM org_vectors")
                    db.execute("INSERT OR REPLACE INTO org_vector_format VALUES(1,?)",(tag,))
                self.ready = bool(db.execute("SELECT 1 FROM org_vectors LIMIT 1").fetchone())
            self._format_tag = tag
            self.prepared = True
        with database(path) as db:
            # A different worker generation can rebuild the cache during
            # handover, even when there are no pending documents. Reopen
            # the selected format on the next sweep, never mix the two.
            if not db.execute("SELECT 1 FROM org_vector_format WHERE id=1 AND tag=?", (self._format_tag,)).fetchone():
                self.prepared = self.ready = False
                self.after.clear()
                return 0
            pending = [(family,row,_parts(family,row)) for family in self.families
                       for row in _pending(db,family,limit,self.after.get(family))]
        if not pending:
            return 0
        results = iter(self.encoder.encode([s for _,_,parts in pending for _,s in parts]))
        written = 0
        with database(path,write=True) as db:
            # Another worker may have rebuilt the index while this batch was encoding.
            if not db.execute("SELECT 1 FROM org_vector_format WHERE id=1 AND tag=?", (self._format_tag,)).fetchone():
                self.prepared = self.ready = False
                self.after.clear()
                return 0
            watched = set()
            native = getattr(db, "vectors", None)
            documents = []
            for family,row,parts in pending:
                # An unsupported language must not strand the rest of the queue.
                self.after[family] = row["position"]
                values = [next(results,None) for _ in parts]
                if not parts or not all(values):
                    # Never mark a partly encoded note as indexed. A retry can fill it in.
                    continue
                table, where, fields, key = _source(family)
                if family in _PUBLIC and family not in watched:
                    if not _installed(db, table):
                        continue
                    _watch(db, family)
                    watched.add(family)
                current = db.execute(f"""SELECT rowid AS position,{key} AS id,{fields}
                    FROM {table} WHERE {key}=? AND {where}""", (row["id"],)).fetchone()
                if current != row:
                    continue
                windows = [(name, model, vector) for (name,_),(model,vector) in zip(parts,values)]
                if native:
                    documents.append((family, row["id"], windows))
                else:
                    db.executemany("INSERT OR REPLACE INTO org_vectors VALUES(?,?,?,?,?)",
                                   ((family, row["id"], *window) for window in windows))
                written += 1
            if native:
                native.publish(db, documents)
        self.ready = written > 0
        return written

    def query(self, text):
        if not text or not text.strip():
            return None
        try:
            values = self.encoder.encode([text[:650]], query=True)
            self.ready = bool(values and values[0])
            return values[0] if self.ready else None
        except Exception:
            # No search failure should interrupt a scheduled turn.
            self.ready = False
            LOG.warning("Local sentence lookup unavailable. Using the concept index.")
            return None

    def run(self, path, stop, *, close=True):
        try:
            while not stop.is_set():
                try:
                    if self.update(path):
                        stop.wait(.025)
                        continue
                except Exception:
                    LOG.warning("Local memory indexing paused. Retrying shortly.")
                stop.wait(3 if self.ready else 30)
        finally:
            if close:
                self.encoder.close()


def _similarity(query, blob):
    if not blob or len(query)!=len(blob) or len(blob)%4:
        return -1
    left, right = memoryview(query).cast("f"), memoryview(blob).cast("f")
    # Both encoders store normalized float32 arrays.
    score = math.sumprod(left,right) if hasattr(math,"sumprod") else sum(map(operator.mul,left,right))
    return score if math.isfinite(score) and -1.001<=score<=1.001 else -1


def _threshold(model):
    return (.65 if model.startswith("apple-nl-sentence:es") else .37
            if model.startswith("apple-nl-sentence:") else .28)


def _best(rows, vector, limit):
    """Keep a bounded list of document matches, even in a large workspace."""
    if not vector:
        return {}
    model, raw = vector
    threshold = _threshold(model)
    def candidates():
        for ident,part,blob in rows:
            try:
                score = _similarity(raw,blob)
            except (TypeError, ValueError, OverflowError):
                # The optional derived cache may contain malformed eligible
                # rows as well as excluded ones. Ignore only that unusable
                # window; it must not suppress another valid document.
                continue
            if score >= threshold:
                yield score,ident,part
    matches = {}
    for score,ident,part in heapq.nlargest(limit*10,candidates()):
        if ident not in matches:
            matches[ident] = (score,part)
        if len(matches)>=limit:
            break
    return matches


def matches(db, family, select, args, vector, limit):
    """The same source, scope, model and eligibility predicates for both stores."""
    if not vector or limit <= 0:
        return {}
    if native := getattr(db, "vectors", None):
        return native.best(db, family, select, args, vector, limit)
    return _best(db.execute(select, (vector[0], *args)), vector, limit)


def _notes_select(active, *, by_refs=False):
    # A bounded set of note IDs can probe the vector primary key directly.
    # ref has no affinity; equality with n.id would scan the entire family
    # for each batch. Preserve both integer and canonical decimal text
    # references, as in _pending(). Keep the ordinary vector-first plan
    # available for unrestricted searches over a sparse derived cache.
    join = "CROSS JOIN" if by_refs else "JOIN"
    ref = "v.ref IN (n.id, CAST(n.id AS TEXT))" if by_refs else "v.ref=n.id"
    return f"""SELECT n.id,v.part,v.vector AS link FROM org_notes n
            {join} org_vectors v ON {ref} AND v.family='note' AND v.model=?
            WHERE {active}"""


def possible_notes(db, active, args, vector, *, by_refs=False):
    """Unordered threshold candidates, with no top-k or cross-document ranking.

    This is only a necessary condition for semantic relevance. The caller
    still screens every candidate and ranks authorized public vectors anew.
    None means a failed prefilter: the caller must use its full screen.
    """
    if not vector:
        return set()
    model, raw = vector
    threshold = _threshold(model)
    select = _notes_select(active, by_refs=by_refs)
    if native := getattr(db, "vectors", None):
        prefilter = getattr(native, "possible", None)
        return prefilter(db, "note", select, args, vector, threshold) if prefilter else None
    try:
        return {ident for ident, _, blob in db.execute(select, (model, *args))
                if _similarity(raw, blob) >= threshold}
    except (sqlite3.Error, TypeError, ValueError, OverflowError):
        # This derived-cache scan runs before the public text screen. A
        # malformed or unavailable cache row may belong to a note the
        # caller would exclude. Never let an optional prefilter deny that
        # caller's eligible results; rank the fully screened batch normally.
        LOG.warning("Local meaning prefilter unavailable. Checking references normally.")
        return None


def notes(db, active, args, vector, limit, *, by_refs=False):
    return matches(db, "note", _notes_select(active, by_refs=by_refs), args, vector, limit)


def _public_matches(db, family, vector, limit):
    table, where, _, key = _PUBLIC[family]
    if not vector or limit<=0 or not _installed(db, table) or not _installed(db, "org_vectors"):
        return []
    # Drive the join from this model's vectors and probe source rowids.
    # An IN-only join can rescan the entire report table for every window.
    hits = matches(db, family, f"""SELECT s.{key},v.part,v.vector AS link FROM org_vectors v JOIN {table} s
        ON s.{key}=v.ref WHERE v.model=? AND v.family=? AND {where}
        AND v.ref IN (s.{key}, CAST(s.{key} AS TEXT))""", (family,), vector, limit)
    # Public suggestions have a higher floor than a member's own notebook.
    return [ident for ident,(score,_) in hits.items() if score>=.5]


def lessons(db, vector, limit=6):
    """Candidate IDs only. The caller resolves them under the current knowledge grant."""
    return _public_matches(db, "lesson", vector, limit)


def guides(db, vector, limit=6):
    """Positions only. The caller still checks the active catalog and validates each card."""
    return _public_matches(db, "guide", vector, limit)


def status(db, index, vector, *, options=None):
    if options is None:
        family,table,where,args = "person","org_members","n.active",()
    else:
        family,table = "note","org_notes"
        scope,args = knowledge._scope(options.get("sector"),options.get("member_id"),
                                      options.get("group_ids",()),False,options["only_scope"],db=db)
        where = "n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND " + scope
    total, indexed = db.execute(f"""SELECT count(*), count(*) FILTER (WHERE EXISTS (
          SELECT 1 FROM org_vectors v WHERE v.family=? AND v.ref IN (n.id, CAST(n.id AS TEXT))))
          FROM {table} n WHERE {where}""",(family,*args)).fetchone()
    mode = "index"
    if index and index.ready:
        mode = "hybrid" if total==indexed else "building"
    return dict(mode=mode,used=bool(vector),indexed=indexed,total=total)


def people(db, text, vector, *, visible=None, limit=6):
    """Rank colleagues by role, interests or working style within the caller's directory."""
    args = () if visible is None else tuple(visible)
    if visible is not None and not args:
        return []
    where = "m.active=1"
    if args:
        where += " AND m.id IN (" + ",".join("?" for _ in args) + ")"
    similar = {}
    if vector:
        similar = matches(db, "person", f"""SELECT m.id,v.part,v.vector AS link FROM org_members m
                JOIN org_vectors v ON v.family='person' AND v.ref=m.id AND v.model=?
                WHERE {where}""", args, vector, limit*3)
    words = set(knowledge._terms(text[:240])) - {"Syscoin"}
    ranked = []
    for row in db.execute(f"SELECT m.* FROM org_members m WHERE {where}", args):
        key = row["id"]
        scores = [(len(words.intersection(knowledge._terms(row[k],index=True))),k)
                  for k in ("role","personality","interests")]
        exact, field = max(scores)
        sim, part = similar.get(key, (0,""))
        if not sim and not exact:
            continue
        field = part if not exact else field
        label = {"role":"Role", "interests":"Interests","personality":"Working style"}[field]
        ranked.append((min(3,exact)*.15+sim, key, f"{label} · {row[field][:170]}"))
    return [{"id":key,"reason":reason} for _,key,reason in heapq.nlargest(limit, ranked)]


def hosted_index():
    """Only model weights are shared. Keep database cursors per worker."""
    from . import org_multilingual
    directory = org_multilingual.location()
    if directory.exists():
        try:
            return Index(org_multilingual.Multilingual(directory), public=True)
        except (ImportError, OSError, RuntimeError, ValueError):
            LOG.warning("Memory model unavailable. Using the concept index.")
    return None
