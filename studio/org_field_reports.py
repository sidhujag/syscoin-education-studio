"""Opt-in field reports from members, shared voluntarily by members.

A report is an observation, never an endorsement. Share the peer operation
receipt and ID sequence, but do not send reports in ordinary board traffic.
"""
from hashlib import sha256
from itertools import islice
import json

from . import org_knowledge, org_peer_access, org_store as store
from .agent_store import digest, encode


def install(db):
    if db.table_exists("org_field_reports"):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_field_reports(
        id BIGINT PRIMARY KEY REFERENCES org_peer_entries(id), topic TEXT NOT NULL,
        title TEXT NOT NULL, title_key TEXT COLLATE "C" NOT NULL, body TEXT NOT NULL, body_hash BYTEA NOT NULL, author TEXT NOT NULL, identity TEXT NOT NULL,
        created BIGINT NOT NULL, withdrawn BIGINT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_field_terms(
        term TEXT, entry BIGINT REFERENCES org_field_reports(id), weight INTEGER NOT NULL,
        PRIMARY KEY(term,entry))""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_report_title
        ON org_field_reports(title_key COLLATE "C",id DESC) WHERE withdrawn IS NULL""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_report_active
        ON org_field_reports(id DESC) WHERE withdrawn IS NULL""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS org_report_once
        ON org_field_reports(identity,title,body_hash) WHERE withdrawn IS NULL""")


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
        row = db.execute("SELECT request FROM org_peer_use WHERE id=%s", (reference,)).fetchone()
        topic = json.loads(row[0])["data"]["query"].strip().removeprefix("@guides:").strip()
        # The earlier signed query was a private selector, not public authorship.
        # Preserve its conservative screen even when the new lesson is public.
        inherited = dict(source=topic)
        if topic and org_agent_library._item(inherited,tuple(inherited),published=False)!=inherited:
            return dict(state="held")
        topic = topic or title
    else:
        if knowledge!=digest(["reference_guides",dict(kind="guides",grant=permit)])[:16]:
            raise store.Conflict(resources._CHANGED)
        topic = title
    identity = _identity(scope)
    public = dict(title=title,body=body,source=topic)
    if org_agent_library._item(public,tuple(public))!=public:
        return dict(state="held")
    prior = db.execute("""SELECT id FROM org_field_reports WHERE identity=%s AND title=%s AND body_hash=%s AND body=%s
                          AND withdrawn IS NULL""",(identity,title,sha256(body.encode()).digest(),body)).fetchone()
    if prior:
        return dict(id=prior["id"],state="active")
    # A distinct namespace keeps reports discoverable after a change of goal.
    # Neither the personal board nor a manager's task snapshot carries the text.
    seat = scope.seat(scope.actor)
    entry = db.execute("""INSERT INTO org_peer_entries(
        goal,actor,seat,name,created,kind,target,audience,circle,details,state)
        VALUES('knowledge',%s,%s,%s,%s,'lesson',0,'studio','{}','{}','active') RETURNING id""",
        (scope.actor,seat.key,seat.name,scope.now)).fetchone()[0]
    db.execute("INSERT INTO org_field_reports (id,topic,title,title_key,body,body_hash,author,identity,created,withdrawn) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL)",
               (entry,topic,title,org_agent_library.title_key(title),body,sha256(body.encode()).digest(),scope.actor,identity,scope.now))
    _index(db, entry, topic, title, body)
    return dict(id=entry,state="active")


def _index(db, entry, topic, title, body):
    scores = {}
    for text, weight in ((body,1),(topic,2),(title,3)):
        for term in org_knowledge._terms(text):
            scores[term]=weight
    db.executemany("INSERT INTO org_field_terms VALUES(%s,%s,%s)",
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
    row = db.execute("SELECT * FROM org_field_reports WHERE id=%s",(target,)).fetchone()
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
                WHERE old.member=%s AND old.identity=%s AND old.sponsor=''
                AND current.member=%s AND current.reference=%s AND current.state='placed'
                AND current.sponsor=''""", (row["author"],identity,scope.actor,reference)).fetchone()):
        raise store.Conflict("Choose your own active observation.")
    reason = store.clean(reason,300,"reason",optional=True)
    db.execute("UPDATE org_field_reports SET withdrawn=%s WHERE id=%s",(scope.now,target))
    db.execute("UPDATE org_peer_entries SET state='withdrawn',reason=%s,changed=%s WHERE id=%s",
               (reason,scope.now,target))
    return dict(id=target,state="withdrawn")


def _chronological(db, terms, end, limit):
    """Seek the newest distinct current term matches, not all matching postings."""
    if limit<=0:
        return []
    # Each posting is unique by term and entry, so no global top-k candidate
    # can rank below the per-term cutoff. Use bounded index seeks.
    return [r[0] for r in db.execute("""SELECT DISTINCT hits.entry
        FROM unnest(%s::text[]) AS words(term) CROSS JOIN LATERAL (
            SELECT t.entry FROM org_field_terms t JOIN org_field_reports f ON f.id=t.entry
            WHERE t.term=words.term AND t.entry<%s AND f.withdrawn IS NULL
            ORDER BY t.entry DESC LIMIT %s
        ) hits ORDER BY hits.entry DESC LIMIT %s""",(terms,end,limit,limit))]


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
        ranked = [r[0] for r in db.execute("""SELECT id FROM org_field_reports
                  WHERE withdrawn IS NULL AND id<%s ORDER BY id DESC LIMIT %s""",(end,limit))]
    elif not terms:
        ranked = [r[0] for r in db.execute("""SELECT id FROM org_field_reports
            WHERE withdrawn IS NULL AND title_key=%s AND id<%s ORDER BY id DESC LIMIT %s""",
            (org_agent_library.title_query(db,topic),end,limit))]
    else:
        with org_knowledge.literal_view(db) as index_db:
            if before is not None:
                ranked = _chronological(index_db,terms,end,limit)
            else:
                ranked = [r[0] for r in index_db.execute("""SELECT t.entry FROM org_field_terms t
                    JOIN org_field_reports f ON f.id=t.entry WHERE f.withdrawn IS NULL AND t.entry<%s
                    AND t.term = ANY(%s::text[])
                    GROUP BY t.entry,f.id ORDER BY f.title_key=%s DESC,SUM(t.weight) DESC,t.entry DESC LIMIT %s""",
                    (end,terms,org_agent_library.title_query(index_db,topic),limit))]
    if reference is None and topic and before is None and vector and len(ranked)<limit and not query.casefold().startswith("@guides"):
        ranked.extend(org_semantic.lessons(db,vector,limit))
    found = {}
    if ranked:
        published = "AND e.kind='lesson' AND e.audience='studio' AND e.circle='{}'" if reference is not None else ""
        for row in db.execute(f"""SELECT f.id,f.author,f.topic,f.title,f.body,f.created,e.name
            FROM org_field_reports f JOIN org_peer_entries e ON e.id=f.id
            WHERE f.withdrawn IS NULL AND e.state='active' {published}
            AND f.id = ANY(%s::bigint[])""",(ranked,)):
            item = org_agent_library._item(row,("id","title","body","author","name","created"))
            if item:
                found[row["id"]] = dict(item,topic=row["topic"],kind="field report",verified=False)
    return [found[i] for i in dict.fromkeys(ranked) if i in found][:limit]
