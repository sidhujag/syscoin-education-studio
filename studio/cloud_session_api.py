"""Studio task visibility and durable quotas for read-only session inspection."""
from hashlib import sha256
import json
import re

from . import client_session_api, org_store as store
from .client_session_api import LIMIT, NAME, Request, _id, arguments, fetch, operations


_UNAVAILABLE={"error":"Helper read unconfirmed. No status or result can be inferred."}


def tasks(db,who,query,inputs,now):
    """Only Studio task IDs. No project-wide SDK list, text or provider identifiers."""
    from . import org_sessions
    if not (match:=re.fullmatch(r"@tasks(?::([1-9][0-9]{0,17}))?",query)):
        return {"error":"Use @tasks or @tasks:<task number>."}
    member=store.member(db,who["id"],active=False)
    if (not member["active"] or member["sector"]!=who["sector"] or not org_sessions.eligible(member)
            or not org_sessions.policy(db)):
        return {"tasks":[]}
    ident=int(match[1]) if match[1] else None
    rows=list(db.execute(f"""SELECT id,kind,state,created,cents,helpers,note,event_id,{org_sessions.RECEIPT}
        FROM org_sessions WHERE actor=? AND sector=? AND (? IS NULL OR id=?) AND {org_sessions.visible_sql(db)}
        ORDER BY state IN {org_sessions.OPEN} DESC,updated DESC,id DESC LIMIT ?""",
        (member["id"],member["sector"],ident,ident,LIMIT)))
    held=inputs.filter(db,now,"event",[r["event_id"] for r in rows])
    hidden=inputs.filter(db,now,"note",[r["note"] for r in rows if r["event_id"] not in held])
    visible=[r for r in rows if r["event_id"] not in held and r["note"] not in hidden]
    inputs.sessions.extend((r["id"],r["state"]) for r in visible)
    # Managed lookups persist note references for subsequent worker and notebook checks.
    inputs.note_ids=tuple(sorted(set(inputs.note_ids)|{r["note"] for r in visible if r["note"]}))
    # A live poll can change provisional usage or timestamps during delivery.
    # Keep the same lookup stable and count only confirmed receipts.
    return {"tasks":[dict(id=r["id"],kind=r["kind"],status=r["state"],created_at=r["created"],
                          requested_cents=r["cents"],reported_cents=r["spent"],
                          helper_limit=r["helpers"],helpers_used=r["helper_count"])
                     for r in visible]}


def schema():
    spec = client_session_api.schema()
    spec["description"] += " Use search_studio @tasks for your Studio task IDs."
    return spec


def reserve(db,job,calls):
    """Charge the read quota once, before leaving the lock. A lost GET is never replayed."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_session_reads(
        job INTEGER REFERENCES org_sessions(id),call_id TEXT,request TEXT NOT NULL,output TEXT NOT NULL,
        PRIMARY KEY(job,call_id)) WITHOUT ROWID""")
    old={r["call_id"]:r for r in db.execute("SELECT * FROM org_session_reads WHERE job=?",(job["id"],))}
    cached={}
    new=[]
    # Replaying an event requires the same whole, sorted call set, including mixed local tools.
    signature=sha256(store.compact([job["nonce"],job["actor"],calls]).encode()).hexdigest()
    for turn,call,query in calls:
        if not isinstance(query,Request):
            if call in old:
                return None
            continue
        if query.session!=job["session"]:
            return None
        if call in old:
            if old[call]["request"]!=signature:
                return None
            cached[call]=json.loads(old[call]["output"])
        elif db.execute("SELECT 1 FROM org_session_lookups WHERE job=? AND call_id=?",(job["id"],call)).fetchone():
            return None
        else:
            new.append((job["id"],call,signature,store.compact(_UNAVAILABLE)))
    if len(old)+len(new)>LIMIT:
        return None
    db.executemany("INSERT INTO org_session_reads VALUES(?,?,?,?)",new)
    return cached


def conflicts(db,job,calls):
    """A lost helper read cannot be retried as a local tool with the same call ID."""
    if not job["helpers"] or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_session_reads'").fetchone():
        return False
    used={r[0] for r in db.execute("SELECT call_id FROM org_session_reads WHERE job=?",(job["id"],))}
    return any(call in used for _,call,_ in calls)
