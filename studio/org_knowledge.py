"""Local organization memory. The caller decides who may review and read notes.

Only explicit, reviewed writes should use 'core'. Recurrence never promotes a
note. A normal SQLite index stores normalized literal keywords.
Ranking uses only the visible note, so private documents cannot change the
order or score of an unrelated team's results.
"""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import math
import re
import sqlite3

from . import org_roster
from .client_terms import _terms, _words


KINDS = ("note", "lesson", "core")
MAX_TITLE, MAX_BODY, MAX_SOURCE = 125, 2500, 300
MAX_QUERY, MAX_TERMS, MAX_RESULTS, MAX_GROUPS = 2000, 32, 100, 128

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_notes (
 id INTEGER PRIMARY KEY,
 sector TEXT NOT NULL CHECK(length(sector) BETWEEN 1 AND 60),
 member_id TEXT NOT NULL DEFAULT '',
 group_id TEXT NOT NULL DEFAULT '',
 kind TEXT NOT NULL CHECK (kind IN ('core','lesson','note')),
 title TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
 created_at REAL NOT NULL,
 shared INTEGER NOT NULL DEFAULT 0 CHECK (shared IN (0,1)),
 fingerprint TEXT NOT NULL UNIQUE,
 withdrawn_at REAL,
 superseded_by INTEGER REFERENCES org_notes(id),
 CHECK (member_id='' OR group_id=''),
 CHECK (shared=0 OR (member_id='' AND group_id='')),
 CHECK (kind!='core' OR length(source)>0),
 CHECK (superseded_by IS NULL OR (withdrawn_at IS NULL AND superseded_by!=id))
);
CREATE UNIQUE INDEX IF NOT EXISTS org_notes_successor ON org_notes(superseded_by)
 WHERE superseded_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS org_notes_recent ON org_notes(created_at DESC,id DESC)
 WHERE withdrawn_at IS NULL AND superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS org_notes_shared_title ON org_notes(title COLLATE NOCASE,created_at DESC,id DESC)
 WHERE shared=1 AND withdrawn_at IS NULL AND superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS org_notes_scope ON org_notes(sector,member_id,group_id,created_at DESC,id DESC)
 WHERE withdrawn_at IS NULL AND superseded_by IS NULL;
CREATE TABLE IF NOT EXISTS org_note_terms (
 term TEXT NOT NULL, note_id INTEGER NOT NULL REFERENCES org_notes(id) ON DELETE CASCADE,
 weight INTEGER NOT NULL, PRIMARY KEY(term,note_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS org_note_terms_note ON org_note_terms(note_id);
CREATE TABLE IF NOT EXISTS org_authors (
 note_id INTEGER PRIMARY KEY REFERENCES org_notes(id), author TEXT NOT NULL
);
-- Earlier revisions kept their source but lost their author. Follow only
-- missing links so an explicitly attributed revision is never overwritten.
WITH RECURSIVE missing(note_id,author) AS (
 SELECT n.superseded_by,a.author FROM org_notes n JOIN org_authors a ON a.note_id=n.id
 WHERE n.superseded_by IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM org_authors WHERE note_id=n.superseded_by)
 UNION
 SELECT n.superseded_by,m.author FROM missing m JOIN org_notes n ON n.id=m.note_id
 WHERE n.superseded_by IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM org_authors WHERE note_id=n.superseded_by)
)
INSERT OR IGNORE INTO org_authors(note_id,author) SELECT note_id,author FROM missing;
CREATE TABLE IF NOT EXISTS org_inherited_groups (
 sector TEXT NOT NULL, holder_id TEXT NOT NULL CHECK(holder_id!=''),
 group_id TEXT NOT NULL CHECK(group_id!=''),
 descendants INTEGER NOT NULL CHECK(descendants IN (0,1)),
 PRIMARY KEY (sector,holder_id,group_id)
) WITHOUT ROWID;
"""


_LOCATION = {12:"title", 8:"body", 4:"source"}


def _weights(title, body, source, *, terms=_terms):
    # Each word counts once, at its strongest location. Repetition adds no points.
    weights = {}
    for value, weight in ((title, 12), (body, 8), (source, 4)):
        for term in terms(value):
            weights.setdefault(term, weight)
    return weights


def _index(db, ident, title, body, source):
    weights = _weights(title, body, source)
    db.executemany("INSERT INTO org_note_terms(term,note_id,weight) VALUES(?,?,?)",
                   ((term, ident, weight) for term, weight in weights.items()))


def terms_stale(db):
    return (db.execute("PRAGMA user_version").fetchone()[0] < 1
            and db.execute("SELECT 1 FROM sqlite_master WHERE name='org_note_terms'").fetchone())


def refresh_terms(db):
    """Rebuild disposable search indexes from current original records once."""
    if not terms_stale(db):
        return
    db.execute("DELETE FROM org_note_terms")
    for row in db.execute("""SELECT id,title,body,source FROM org_notes
                             WHERE withdrawn_at IS NULL AND superseded_by IS NULL"""):
        _index(db, *row)
    from . import org_field_reports
    org_field_reports.refresh_terms(db)
    db.execute("PRAGMA user_version=1")


@contextmanager
def literal_view(db, *, needed=True):
    """Only an indexed lexical lookup needs rebuilt terms on an old image.

    Normal writers and explicit initialization persist the derived index.
    Cold offline lookups instead use a disposable exact current snapshot,
    leaving the caller's read transaction and original records unchanged.
    """
    if not needed or not terms_stale(db):
        yield db
        return
    with closing(sqlite3.connect(":memory:")) as view:
        view.deserialize(db.serialize())
        view.row_factory = sqlite3.Row
        with view:
            refresh_terms(view)
        view.execute("PRAGMA query_only=ON")
        yield view


def _identity(value):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,128}", value):
        raise ValueError("Invalid member or manager ID.")
    return value


def _time(value):
    if type(value) not in (int, float) or not 0 <= value < 2**63 or not math.isfinite(value):
        raise ValueError("Use a Unix timestamp for this change.")
    return value


def _field(value, label, maximum, *, optional=False):
    if not isinstance(value, str) or len(value)>maximum or "\0" in value or not (optional or value.strip()):
        raise ValueError(f"Enter a valid {label} of at most {maximum} characters.")
    return value.strip()


def _content(sector, member_id, group_id, kind, title, body, source, shared, *, db=None):
    if not org_roster.known_department(db, sector) or kind not in KINDS:
        raise ValueError("Choose an existing sector and memory kind.")
    member_id, group_id = _identity(member_id), _identity(group_id)
    if type(shared) is not bool or bool(member_id) + bool(group_id) + shared > 1:
        raise ValueError("Choose only one audience for this memory.")
    title = _field(title, "title", MAX_TITLE)
    body = _field(body, "memory", MAX_BODY)
    source = _field(source, "source", MAX_SOURCE, optional=kind!="core")
    fields = (sector, member_id, group_id, kind, title, body, source, shared)
    return (*fields, sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest())


@contextmanager
def _write(db):
    """Protect a multi-statement edit without committing any caller-owned work."""
    nested = db.in_transaction
    if nested:
        db.execute("SAVEPOINT org_knowledge_write")
    else:
        db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK TO org_knowledge_write" if nested else "ROLLBACK")
        raise
    finally:
        if nested and db.in_transaction:
            db.execute("RELEASE org_knowledge_write")


def _insert(db, content, now):
    cursor = db.execute("""INSERT INTO org_notes
        (sector,member_id,group_id,kind,title,body,source,shared,fingerprint,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING""", (*content, now))
    if cursor.rowcount:
        _index(db, cursor.lastrowid, *content[4:7])
        return cursor.lastrowid
    return db.execute("SELECT id FROM org_notes WHERE fingerprint=?", (content[-1],)).fetchone()[0]


def remember(db, *, sector, member_id="", group_id="", kind, title, body, source, now, shared=False):
    """Return a stable integer ID. A retry cannot reactivate retired material."""
    now = _time(now)
    content = _content(sector, member_id, group_id, kind, title, body, source, shared, db=db)
    with _write(db):
        return _insert(db, content, now)


def _existing(db, note_id):
    if type(note_id) is not int or not 0 < note_id < 2**63:
        raise ValueError("Choose an existing memory.")
    row = db.execute("""SELECT sector,member_id,group_id,kind,shared,created_at,
                               withdrawn_at,superseded_by,fingerprint FROM org_notes WHERE id=?""",
                     (note_id,)).fetchone()
    if not row:
        raise ValueError("Choose an existing memory.")
    return row


def install_inputs(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_note_inputs(
          source INTEGER REFERENCES org_notes(id), result INTEGER REFERENCES org_notes(id),
          PRIMARY KEY(source,result)) WITHOUT ROWID""")


def depends_on(db, note, sources):
    """Track derived results so withdrawing their source removes stale answers too."""
    if not sources:
        return
    install_inputs(db)
    db.executemany("INSERT OR IGNORE INTO org_note_inputs VALUES(?,?)",
                   ((key,note) for key in sources if key!=note))


# Follow only current derivatives. A manual correction has a new ID. The
# source is a fixed SELECT supplied by the writer or its invalidation trigger.
DEPENDENTS = """WITH RECURSIVE stale(id) AS (
    {source} UNION SELECT i.result FROM stale s JOIN org_note_inputs i ON s.id=i.source
    JOIN org_notes n ON n.id=i.result WHERE n.superseded_by IS NULL AND n.withdrawn_at IS NULL
    ) SELECT id FROM stale"""


def _invalidate(db, note, now):
    db.execute("DELETE FROM org_note_terms WHERE note_id=?", (note,))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_note_inputs'").fetchone():
        return
    linked=DEPENDENTS.format(source="SELECT ?")
    db.execute(f"UPDATE org_notes SET withdrawn_at=? WHERE id IN ({linked}) AND id!=?",(now,note,note))
    db.execute("""DELETE FROM org_note_terms WHERE note_id IN
               (SELECT id FROM org_notes WHERE withdrawn_at=?)""",(now,))


def supersede(db, note_id, *, title, body, source, now):
    """Replace exactly this revision, keeping its audience and review class."""
    return supersede_batch(db, {note_id:(title,body,source)}, now=now)[note_id]


def supersede_batch(db, changes, *, now):
    """Link simultaneous revisions before invalidating their older derivatives."""
    now = _time(now)
    replaced = {}
    with _write(db):
        for note_id,(title,body,source) in changes.items():
            sector, member, group, kind, shared, created, withdrawn, successor, old = _existing(db, note_id)
            content = _content(sector, member, group, kind, title, body, source, bool(shared), db=db)
            if successor and _existing(db, successor)[-1] == content[-1]:
                replaced[note_id] = successor
                continue
            if successor or withdrawn is not None or now < created:
                raise ValueError("This memory changed. Refresh before replacing it.")
            if content[-1] == old:
                replaced[note_id] = note_id
                continue
            if db.execute("SELECT 1 FROM org_notes WHERE fingerprint=?", (content[-1],)).fetchone():
                raise ValueError("That revision already exists. Check its history.")
            replacement = _insert(db, content, now)
            db.execute("""INSERT INTO org_authors(note_id,author)
                          SELECT ?,author FROM org_authors WHERE note_id=?""", (replacement, note_id))
            db.execute("UPDATE org_notes SET superseded_by=? WHERE id=?", (replacement, note_id))
            replaced[note_id] = replacement
        for prior, successor in replaced.items():
            if prior != successor:
                _invalidate(db,prior,now)
    return replaced


def withdraw(db, note_id, *, now):
    """Retain provenance but remove the selected memory from every search."""
    now = _time(now)
    with _write(db):
        *_, created, withdrawn, successor, _ = _existing(db, note_id)
        if successor or now < created:
            raise ValueError("This memory changed. Refresh before withdrawing it.")
        if withdrawn is not None:
            return False
        db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?", (now, note_id))
        _invalidate(db,note_id,now)
        return True


def _scope(sector, member_id, group_ids, member_only, only_scope, *, db=None):
    member = _identity(member_id)
    if not isinstance(group_ids, (list, tuple, set, frozenset)) or len(group_ids)>MAX_GROUPS:
        raise ValueError("Supply a bounded list of manager IDs.")
    groups = tuple(_identity(g) for g in group_ids)
    if "" in groups or type(member_only) is not bool:
        raise ValueError("Specify a valid member and manager scope.")
    if only_scope not in ("", "personal", "team", "sector", "shared", "lessons", "conversation"):
        raise ValueError("Choose a valid memory audience.")
    if member_only:
        if only_scope not in ("", "personal"):
            raise ValueError("Conflicting memory audiences.")
        only_scope = "personal"
    if sector is None and not (member or groups or only_scope):
        return "1", ()
    known = org_roster.known_department(db, sector)
    if only_scope == "shared" and (sector is None or known):
        # The public shelf never includes historical source-linked work or
        # speech. Apply the same boundary before every search and exact read.
        where = "n.shared=1"
        if db is not None:
            tables = {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='table'
                AND name IN ('org_meet_parts','org_spoken','org_brief_links')""")}
            for table, predicate in (("org_meet_parts", "note=n.id"), ("org_spoken", "note=n.id"),
                                     ("org_brief_links", "family='note' AND ref=n.id")):
                if table in tables:
                    where += f" AND NOT EXISTS(SELECT 1 FROM {table} WHERE {predicate})"
        return where, ()
    if not known:
        raise ValueError("Specify the member's sector.")
    if only_scope in ("lessons", "conversation"):
        # A member can draw on their own lessons. Raw transcripts and work logs
        # are observations, separate from learned core beliefs and lessons.
        if not member:
            raise ValueError("Choose a member to recall their lessons.")
        own = """(n.sector=? AND n.member_id=? AND n.kind IN ('core','lesson')
            AND EXISTS(SELECT 1 FROM org_authors a WHERE a.note_id=n.id AND a.author=n.member_id))"""
        return ("(n.shared=1 OR "+own+")" if only_scope=="conversation" else own), (sector,member)
    if only_scope == "personal":
        if not member:
            raise ValueError("Choose a member to see personal memories.")
        return "n.sector=? AND n.member_id=?", (sector, member)
    if only_scope == "sector":
        return "n.sector=? AND n.member_id='' AND n.group_id='' AND n.shared=0", (sector,)
    # A retired manager's notes stay on one shelf. The new custodian may read
    # them personally. Only branches that used to report to the retired
    # manager also get access through their ordinary chain of managers.
    team, team_args = [], []
    if groups:
        marks = ",".join("?" for _ in groups)
        team.append(f"n.group_id IN ({marks})")
        team.append(f"""n.group_id IN (SELECT group_id FROM org_inherited_groups
                        WHERE sector=? AND holder_id IN ({marks}) AND descendants=1)""")
        team_args.extend((*groups, sector, *groups))
    if member:
        team.append("""n.group_id IN (SELECT group_id FROM org_inherited_groups
                       WHERE sector=? AND holder_id=?)""")
        team_args.extend((sector, member))
    # The coordinator has a separate sector. Only the explicit team lesson
    # reaches the leads, never private reflections or owner-supplied notes.
    leads = (" OR (n.sector='studio' AND n.group_id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') AND n.kind='lesson'"
             " AND n.source='Team review')" if org_roster.coordinator(db) in groups and sector!="studio" else "")
    if only_scope == "team":
        if not groups:
            raise ValueError("Choose a manager to see team memories.")
        return f"((n.sector=? AND ({' OR '.join(team)})){leads})", (sector, *team_args)
    allowed = ["(n.member_id='' AND n.group_id='')"]
    params = [sector]
    if member:
        allowed.append("n.member_id=?")
        params.append(member)
    allowed.extend(team)
    params.extend(team_args)
    return f"(n.shared=1 OR (n.sector=? AND ({' OR '.join(allowed)})){leads})", params


_FIELDS = ("id","sector","member_id","group_id","kind","title","body","source","created_at","shared")
_SELECT = ",".join(f"n.{field}" for field in _FIELDS)


def visible(db, keys, *, sector, member_id, group_ids):
    """Recheck saved references against the current reporting line and current versions."""
    if not keys:
        return True
    scope, args = _scope(sector, member_id, group_ids, False, "", db=db)
    found = db.execute(f"""SELECT count(*) FROM org_notes n WHERE {scope}
        AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
        AND n.id IN (SELECT value FROM json_each(?))""", (*args,json.dumps(sorted(keys)))).fetchone()[0]
    return found == len(set(keys))


def covered_page(ranked, candidates, limit, *, exact=lambda item: False):
    """Keep one representative of a missing query word without losing another.

    Pairs contain an already ranked, authorized record and its matched words.
    Replace only a redundant lower-ranked hit, never the leading result or an exact title. No corpus
    frequencies or private source data are needed.
    """
    page = list(ranked[:limit])
    if len(page) < 2:
        return page
    for candidate in candidates:
        item, words = candidate
        covered = set().union(*(hits for _, hits in page))
        if not words - covered:
            continue
        for i in range(len(page) - 1, 0, -1):
            old, hits = page[i]
            if exact(old):
                continue
            others = set().union(*(t for j, (_, t) in enumerate(page) if j != i))
            if hits <= others | words:
                page[i] = candidate
                break
    return page


def _hit_words(row):
    return {part.rsplit(":",1)[0] for part in row[-1].split("|") if part}


def search(db, query, *, sector=None, member_id=None, group_ids=(), member_only=False,
           only_scope="", kind=None, limit=12, vector=None, ids=None, own_notes=None, rank_titles=False):
    """Search only the supplied audience. An entirely unscoped search is owner-only.

    Empty searches return newest first. Otherwise sum title/body/source weights
    (12/8/4) once per word, add 2 for core or 1 for a lesson, rank greater
    lexical coverage first, then break ties by newest revision. Blend the
    strongest visible semantic matches
    with the broad lexical shortlist before applying the caller's limit.
    Signed title searches give the best exact title first place in that blend.
    """
    scope, args = _scope(sector, member_id, group_ids, member_only, only_scope, db=db)
    if kind is not None:
        if kind not in KINDS:
            raise ValueError("Choose a memory kind.")
        scope += " AND n.kind=?"
        args = (*args, kind)
    if not isinstance(query, str) or type(limit) is not int or limit < 0:
        raise ValueError("Use a text query and a nonnegative result limit.")
    limit = min(limit, MAX_RESULTS)
    active = f"n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND {scope}"
    if ids is not None:
        if (not isinstance(ids,(tuple,list)) or len(ids)>MAX_RESULTS
                or any(type(v) is not int or not 1<=v<2**63 for v in ids)):
            raise ValueError("Choose a bounded set of memory IDs.")
        active += " AND n.id IN (SELECT value FROM json_each(?))"
        args = (*args,json.dumps(ids))
    # A grouped Meet fragment can be half a number or a negation. Members
    # recall it only through the complete, visibility-checked spoken view.
    if member_id and only_scope != "shared" and db.execute("SELECT 1 FROM sqlite_master WHERE name='org_meet_parts'").fetchone():
        active += " AND NOT EXISTS(SELECT 1 FROM org_meet_parts p WHERE p.note=n.id)"
    if own_notes is not None and member_id:
        from . import org_spoken
        if org_spoken.installed(db):
            # Apply the same window before both lexical and semantic ranking.
            active += f""" AND NOT EXISTS (SELECT 1 FROM org_spoken s JOIN org_calls c ON c.id=s.call
                WHERE s.note=n.id AND c.actor=? AND NOT {org_spoken.REPLY_WINDOW})"""
            args = (*args,member_id,own_notes,own_notes)
    sample = query[:MAX_QUERY]
    if not limit:
        return []
    similar = {}
    wanted = ""
    terms = []
    if not sample.strip() and len(query)<=MAX_QUERY:
        rows = db.execute(f"""SELECT {_SELECT}, 0, '' FROM org_notes n WHERE {active}
                              ORDER BY n.created_at DESC,n.id DESC LIMIT ?""", (*args, limit))
    else:
        terms = list(dict.fromkeys(_terms(sample)))[:MAX_TERMS]
        breadth = max(30,2*limit) if vector else limit
        if rank_titles:
            from .org_agent_library import title_key, title_query
            wanted = title_query(db, sample)
        if vector:
            from . import org_semantic
            similar = org_semantic.notes(db,active,args,vector,breadth)
        if not terms and not (similar or wanted):
            return []
        with literal_view(db, needed=bool(terms)) as index_db:
            if index_db is not db and wanted:
                title_query(index_db, sample)
            marks = ",".join("?" for _ in terms) or "NULL"
            # Signed reference searches rank whole titles before cutting the
            # lexical shortlist. No score or matching reason changes.
            priority, extra = "0", ()
            if wanted:
                priority, extra = "studio_title_key(n.title)=?", (wanted,)
            # One ranked row per authorized lexical hit, including any bounded
            # semantic candidate that was outside the initial lexical shortlist.
            def aggregate(source):
                return f"""SELECT t.note_id, sum(t.weight) + CASE n.kind WHEN 'core' THEN 2 WHEN 'lesson' THEN 1 ELSE 0 END AS score,
                           group_concat(t.term || ':' || t.weight, '|') AS hits, count(*) AS coverage,
                           n.created_at, {priority} AS exact
                    FROM {source} CROSS JOIN org_notes n ON n.id=t.note_id
                    WHERE t.term IN ({marks}) AND {active}
                    GROUP BY t.note_id"""
            params = (*extra,*terms,*args)
            if not terms and wanted:
                # A complete title can contain only stop words, punctuation or a
                # long technical identifier. Apply the same normalized comparison
                # directly, never turn it into an unfiltered topic search.
                rows = list(index_db.execute(f"""SELECT {_SELECT},0,'' FROM org_notes n
                    WHERE {active} AND {priority}
                    ORDER BY n.created_at DESC,n.id DESC LIMIT ?""", (*args,*extra,breadth)))
            else:
                # Hybrid results use weighted scores. Cut the lexical shortlist
                # in that same order so a higher weighted hit cannot disappear
                # before semantic scores are combined. Pure text uses coverage.
                order = ("r.exact DESC," + ("" if similar else "r.coverage DESC,")
                         + "r.score DESC,r.created_at DESC,r.note_id DESC")
                ranked = ("WITH ranked AS (" + aggregate("org_note_terms t") +
                          f" ORDER BY {order.replace('r.','')} LIMIT ?)")
                output = f"""SELECT {_SELECT},r.score,r.hits FROM ranked r JOIN org_notes n ON n.id=r.note_id"""
                rows = list(index_db.execute(f"{ranked} {output} ORDER BY {order}", (*params,breadth)))
                if len(rows) >= limit and limit > 1 and len(terms) > 1:
                    missing = set(terms) - set().union(*(_hit_words(r) for r in rows[:limit]))
                    if missing:
                        wanted_marks = ",".join("?" for _ in missing)
                        # At most one winner per missing word, not a new unbounded
                        # result scan or a count that can leak another audience.
                        candidate_ranked = f"""WITH candidates AS (
                            SELECT DISTINCT note_id FROM org_note_terms WHERE term IN ({wanted_marks})),
                            ranked AS ({aggregate("candidates c CROSS JOIN org_note_terms t ON t.note_id=c.note_id")})"""
                        winners = f""", winners AS (
                            SELECT r.note_id, row_number() OVER (PARTITION BY t.term ORDER BY {order}) AS position
                            FROM ranked r JOIN org_note_terms t ON t.note_id=r.note_id
                            WHERE t.term IN ({wanted_marks}))
                            {output} WHERE r.note_id IN
                            (SELECT note_id FROM winners WHERE position=1) ORDER BY {order}"""
                        seen = {row[0] for row in rows}
                        rows.extend(row for row in index_db.execute(candidate_ranked+winners, (*sorted(missing),*params,*sorted(missing)))
                                    if row[0] not in seen)
            extras = set(similar).difference(row[0] for row in rows)
            if extras:
                # A semantic hit may also have lexical weight below the cutoff.
                # Probe only these bounded IDs through the same scoped aggregate.
                rows.extend(index_db.execute(f"""WITH candidates AS (SELECT value AS note_id FROM json_each(?)),
                            ranked AS ({aggregate("candidates c CROSS JOIN org_note_terms t ON t.note_id=c.note_id")})
                            SELECT {_SELECT},coalesce(r.score,0),coalesce(r.hits,'')
                            FROM candidates c JOIN org_notes n ON n.id=c.note_id
                            LEFT JOIN ranked r ON r.note_id=n.id WHERE {active}""",
                            (json.dumps(sorted(extras)),*params,*args)))
    results = []
    coverage = {}
    for row in rows:
        result = dict(zip(_FIELDS, row))
        result["shared"] = bool(result["shared"])
        score, hits = row[-2:]
        coverage[result["id"]] = _hit_words(row)
        matches = []
        if hits:
            for hit in sorted(hits.split("|")):
                term, weight = hit.split(":")
                matches.append(f"{term} ({_LOCATION[int(weight)]} +{weight})")
        reason = "Matched " + ", ".join(matches) + "." if matches else "Newest first."
        if hits and result["kind"] != "note":
            reason += " Reviewed core memory +2." if result["kind"]=="core" else " Saved lesson +1."
        match = similar.get(result["id"])
        if match:
            similarity,part = match
            # A strong paraphrase can beat one incidental keyword, while
            # multiple exact terms still count for technical identifiers.
            score += round(26*similarity)
            if not hits:
                score += 2 if result["kind"]=="core" else int(result["kind"]=="lesson")
            reason = "Similar meaning." + (" " + reason if hits else "")
            result["match_offset"] = int(part) if part.isdigit() else 0
        results.append({**result, "score":score, "reason":reason})
    if not similar and terms:
        results.sort(key=lambda r:(bool(wanted and title_key(r["title"]) == wanted),
                                   len(coverage[r["id"]]),r["score"],r["created_at"],r["id"]),reverse=True)
    if similar:
        results.sort(key=lambda r:(r["score"],r["created_at"],r["id"]),reverse=True)
        if wanted and not terms:
            results.sort(key=lambda r:title_key(r["title"]) == wanted,reverse=True)
        elif wanted:
            # A one- or two-word title can score below every paraphrase.
            # Surface its best match and preserve the remaining hybrid order.
            for i, item in enumerate(results):
                if title_key(item["title"]) == wanted:
                    results.insert(0, results.pop(i))
                    break
    entries = [(item,coverage[item["id"]]) for item in results]
    return [item for item, _ in covered_page(entries,entries[limit:],limit,
        exact=lambda item: bool(wanted and title_key(item["title"])==wanted))]
