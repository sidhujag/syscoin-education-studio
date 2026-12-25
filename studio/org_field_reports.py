"""Opt-in field reports from members, separate from the Studio starter catalog.

A report is an observation, never an endorsement. Share the peer operation
receipt and ID sequence, but do not send reports in ordinary board traffic.
"""
from itertools import islice
import json

from . import org_knowledge, org_peer_access, org_store as store
from .agent_store import digest, encode


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_field_reports(
        id INTEGER PRIMARY KEY REFERENCES org_peer_entries(id), topic TEXT NOT NULL,
        title TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL, identity TEXT NOT NULL,
        created INTEGER NOT NULL, withdrawn INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_field_terms(
        term TEXT, entry INTEGER REFERENCES org_field_reports(id), weight INTEGER NOT NULL,
        PRIMARY KEY(term,entry)) WITHOUT ROWID""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_report_title
        ON org_field_reports(title COLLATE NOCASE,id DESC) WHERE withdrawn IS NULL""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_report_active
        ON org_field_reports(id DESC) WHERE withdrawn IS NULL""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS org_report_once
        ON org_field_reports(identity,title,body) WHERE withdrawn IS NULL""")


def _identity(scope):
    actor = scope._arrivals.get(scope.actor)
    if not actor or actor[2]!="placed":
        raise store.Conflict("Use the signing identity of your current placement.")
    return actor[0]


def append(scope, item, reference, knowledge):
    from . import org_agent_library, org_peer_resources as resources
    db = scope.db
    permit = resources._token(db,scope,"knowledge")
    if not scope.direction or not permit:
        raise store.Conflict(resources._CHANGED)
    if set(item)!={"kind","title","body"}:
        raise ValueError("Share only a public lesson title and observation.")
    try:
        title = store.clean(item["title"],100,"lesson title")
        body = store.clean(item["body"],800,"public observation")
    except ValueError:
        return dict(state="held")
    if reference is not None:
        # The enclosing peer transaction rechecked the exact public result.
        row = db.execute("SELECT request FROM org_peer_use WHERE id=?", (reference,)).fetchone()
        topic = json.loads(row[0])["data"]["query"].strip().removeprefix("@guides:").strip() or title
    else:
        if knowledge!=digest(["reference_guides",dict(kind="guides",grant=permit)])[:16]:
            raise store.Conflict(resources._CHANGED)
        topic = title
    identity = _identity(scope)
    public = dict(title=title,body=body,source=topic)
    if org_agent_library._item(public,tuple(public))!=public:
        return dict(state="held")
    install(db)
    prior = db.execute("""SELECT id FROM org_field_reports WHERE identity=? AND title=? AND body=?
                          AND withdrawn IS NULL""",(identity,title,body)).fetchone()
    if prior:
        return dict(id=prior["id"],state="active")
    # A distinct namespace keeps reports discoverable after a change of goal.
    # Neither the personal board nor a manager's task snapshot carries the text.
    seat = scope.seat(scope.actor)
    entry = db.execute("""INSERT INTO org_peer_entries(
        goal,actor,seat,name,created,kind,target,audience,circle,details,state)
        VALUES('knowledge',?,?,?,?,'lesson',0,'studio','{}','{}','active')""",
        (scope.actor,seat.key,seat.name,scope.now)).lastrowid
    db.execute("INSERT INTO org_field_reports VALUES(?,?,?,?,?,?,?,NULL)",
               (entry,topic,title,body,scope.actor,identity,scope.now))
    _index(db, entry, topic, title, body)
    return dict(id=entry,state="active")


def _index(db, entry, topic, title, body):
    scores = {}
    for text, weight in ((body,1),(topic,2),(title,3)):
        for term in org_knowledge._terms(text):
            scores[term]=weight
    db.executemany("INSERT INTO org_field_terms VALUES(?,?,?)",
                   [(term,entry,n) for term,n in scores.items()])


def refresh_terms(db):
    if not org_peer_access.installed(db,"org_field_reports"):
        return
    db.execute("DELETE FROM org_field_terms")
    for row in db.execute("SELECT id,topic,title,body FROM org_field_reports WHERE withdrawn IS NULL"):
        _index(db, *row)


def withdraw(scope, target, reason):
    db = scope.db
    if not org_peer_access.installed(db,"org_field_reports"):
        return None
    row = db.execute("SELECT * FROM org_field_reports WHERE id=?",(target,)).fetchone()
    if not row:
        return None
    # Public reports outlive a placement. The exact signing identity (which
    # the join protocol binds to the same key across departures) owns their
    # withdrawal; the original member attribution never moves.
    identity = _identity(scope)
    reference = scope._arrivals[scope.actor][1]
    if (row["identity"]!=identity or row["withdrawn"] is not None
            or not db.execute("""SELECT 1 FROM org_arrivals old JOIN org_arrivals current
                ON current.identity=old.identity AND current.public_key=old.public_key
                WHERE old.member=? AND old.identity=? AND old.sponsor=''
                AND current.member=? AND current.reference=? AND current.state='placed'
                AND current.sponsor=''""", (row["author"],identity,scope.actor,reference)).fetchone()):
        raise store.Conflict("Choose your own active observation.")
    reason = store.clean(reason,300,"reason",optional=True)
    db.execute("UPDATE org_field_reports SET withdrawn=? WHERE id=?",(scope.now,target))
    db.execute("UPDATE org_peer_entries SET state='withdrawn',reason=?,changed=? WHERE id=?",
               (reason,scope.now,target))
    return dict(id=target,state="withdrawn")


def _chronological(db, terms, end, limit):
    """Seek the newest distinct current term matches, not all matching postings."""
    if limit<=0:
        return []
    recent = []
    if db.execute("SELECT 1 FROM pragma_index_list('org_field_reports') WHERE name='org_report_active'").fetchone():
        cap = 2*limit
        head = [r[0] for r in db.execute("""SELECT id FROM org_field_reports INDEXED BY org_report_active
            WHERE withdrawn IS NULL AND id<? ORDER BY id DESC LIMIT ?""",(end,cap))]
        recent = sorted({r[0] for r in db.execute("""SELECT DISTINCT t.entry
            FROM json_each(?) w CROSS JOIN json_each(?) i CROSS JOIN org_field_terms t
            ON t.term=w.value AND t.entry=i.value""",(encode(terms),encode(head)))},reverse=True)
        if len(head)<cap or len(recent)>=limit:
            return recent[:limit]
        end = head[-1]
    # Any entry below the first remaining distinct rows of one term
    # is also below the global cutoff. Keep the current union semantics.
    remaining = limit-len(recent)
    older = {r[0] for term in terms for r in db.execute("""SELECT t.entry
        FROM org_field_terms t CROSS JOIN org_field_reports f ON f.id=t.entry
        WHERE t.term=? AND t.entry<? AND f.withdrawn IS NULL
        ORDER BY t.entry DESC LIMIT ?""",(term,end,remaining))}
    return recent + sorted(older,reverse=True)[:remaining]


def matches(scope, query, limit=6, *, vector=None, before=None, reference=None):
    from . import org_agent_library, org_peer_resources as resources, org_semantic
    if not scope or not scope.direction or not resources._token(scope.db,scope,"knowledge"):
        return []
    db = scope.db
    if not org_peer_access.installed(db,"org_field_reports"):
        return []
    topic = query.removeprefix("@guides:").strip()
    terms = list(islice(dict.fromkeys(org_knowledge._terms(topic)),org_knowledge.MAX_TERMS))
    # Only the explicit chronological browser uses an ID cursor. Never use a
    # lexical result's last ID as a continuation through a differently ranked set.
    end = before or 2**63-1
    if reference is not None:
        ranked = [reference]
    elif not topic:
        # Skip a withdrawn suffix even when current planner statistics favor
        # the rowid. Older read-only stores may not have the partial index yet.
        hint = (" INDEXED BY org_report_active" if db.execute(
            "SELECT 1 FROM pragma_index_list('org_field_reports') WHERE name='org_report_active'").fetchone() else "")
        ranked = [r[0] for r in db.execute(f"""SELECT id FROM org_field_reports{hint}
                  WHERE withdrawn IS NULL AND id<? ORDER BY id DESC LIMIT ?""",(end,limit))]
    elif not terms:
        ranked = [r[0] for r in db.execute("""SELECT id FROM org_field_reports
            WHERE withdrawn IS NULL AND studio_title_key(title)=? AND id<? ORDER BY id DESC LIMIT ?""",
            (org_agent_library.title_query(db,topic),end,limit))]
    else:
        with org_knowledge.literal_view(db) as index_db:
            if before is not None:
                ranked = _chronological(index_db,terms,end,limit)
            else:
                ranked = [r[0] for r in index_db.execute("""SELECT t.entry FROM org_field_terms t
                    JOIN org_field_reports f ON f.id=t.entry WHERE f.withdrawn IS NULL AND t.entry<?
                    AND t.term IN (SELECT value FROM json_each(?))
                    GROUP BY t.entry ORDER BY studio_title_key(f.title)=? DESC,SUM(t.weight) DESC,t.entry DESC LIMIT ?""",
                    (end,encode(terms),org_agent_library.title_query(index_db,topic),limit))]
    if reference is None and topic and before is None and vector and len(ranked)<limit and not query.casefold().startswith("@guides"):
        ranked.extend(org_semantic.lessons(db,vector,limit))
    found = {}
    if ranked:
        published = "AND e.kind='lesson' AND e.audience='studio' AND e.circle='{}'" if reference is not None else ""
        for row in db.execute(f"""SELECT f.id,f.author,f.topic,f.title,f.body,f.created,e.name
            FROM org_field_reports f JOIN org_peer_entries e ON e.id=f.id
            WHERE f.withdrawn IS NULL AND e.state='active' {published}
            AND f.id IN (SELECT value FROM json_each(?))""",(encode(ranked),)):
            item = org_agent_library._item(row,("id","title","body","author","name","created"))
            if item:
                found[row["id"]] = dict(item,topic=row["topic"],kind="field report",verified=False)
    return [found[i] for i in dict.fromkeys(ranked) if i in found][:limit]
