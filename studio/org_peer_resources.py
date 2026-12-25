"""Use receipts for a member's signed, deliberately shared work.

A catalog describes an operation. Its adapter still decides who may use it,
which inputs are permitted, and what must be true immediately before dispatch.
"""
import json
from itertools import islice

from . import agent_arrival as wire, org_arrivals, org_peer_access as seats
from . import org_roster, org_store as store
from .agent_store import digest, encode, identifier


_RESOURCES = ("knowledge", "tools", "services")
_CHANGED = "Check the current goal, membership and resource access."


def _install(db):
    seats.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_use(
        id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL, name TEXT NOT NULL,
        resource TEXT NOT NULL, purpose TEXT NOT NULL, summary TEXT NOT NULL, reference INTEGER NOT NULL,
        binding TEXT NOT NULL, supervisors TEXT NOT NULL, request TEXT NOT NULL,
        result_digest TEXT NOT NULL, operation TEXT NOT NULL, UNIQUE(actor,resource,operation))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_peer_use_current ON org_peer_use(actor,resource,binding,at,id)")
    db.execute("CREATE INDEX IF NOT EXISTS org_peer_use_latest ON org_peer_use(binding,id DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS org_peer_service_reference ON org_peer_use(reference,actor,binding) WHERE resource='services'")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_limits(
        actor TEXT NOT NULL,resource TEXT NOT NULL,blocked INTEGER NOT NULL, revision INTEGER NOT NULL,
        event INTEGER NOT NULL,PRIMARY KEY(actor,resource))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_rulings(
        id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL,
        operation TEXT NOT NULL, event INTEGER NOT NULL, reason TEXT NOT NULL,
        action TEXT NOT NULL, UNIQUE(actor,operation))""")
    # A current held receipt names its exact event. Install on the ordinary
    # writer once; older read-only workspaces retain the original query.
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
        AND name='org_peer_ruling_event' AND tbl_name='org_peer_rulings'""").fetchone():
        db.execute("""CREATE INDEX IF NOT EXISTS org_peer_ruling_event
            ON org_peer_rulings(event,id DESC)""")


def _limit(db, actor, resource, *, current=None):
    if current is not None:
        row = current.get((actor,resource))
    elif seats.installed(db,"org_peer_limits"):
        row = db.execute("SELECT * FROM org_peer_limits WHERE actor=? AND resource=?",
                         (actor,resource)).fetchone()
    else:
        row = None
    return row if row else dict(revision=0,blocked=False,event=0)


def _scope(db, now, actor):
    if not seats.active(db):
        return None
    try:
        return seats.Scope(db, now, actor)
    except store.Conflict:
        return None


def _binding(scope, actor, resource, limit):
    if not limit["blocked"] and (seat := scope.eligible_seat(actor)):
        return digest([seat.grant, resource, limit["revision"]])


def _token(db, scope, resource, *, actor=None):
    if scope and resource in _RESOURCES:
        member = scope.actor if actor is None else actor
        return _binding(scope, member, resource, _limit(db, member, resource))


def token(db, now, actor, resource):
    return _token(db,_scope(db,now,actor),resource)


def allowed(db, now, actor, resource, *, grant=None):
    live = token(db,now,actor,resource)
    return bool(live and (grant is None or live==grant))


def _managers(db, scope):
    return {p["id"]:s.key for p in org_roster._lineage(db,scope.actor)[1:]
            if (s:=scope.eligible_seat(p["id"]))}


def _record(db, scope, resource, signed, purpose, summary, result, reference=0, *, operation=""):
    """The serial and signature were checked before this transaction reached the adapter."""
    _install(db)
    actor = scope.actor
    seat = scope.seat(actor)
    operation = identifier(operation) if operation else digest(signed)
    if resource=="services" and reference<0:
        # Host jobs have a separate namespace from cloud service requests.
        operation = ":" + operation
    db.execute("""INSERT INTO org_peer_use(
            at,actor,name,resource,purpose,summary,reference,binding,supervisors,request,result_digest,operation)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(actor,resource,operation) DO NOTHING""",
        (scope.now,actor,seat.name,resource,purpose,summary[:240],reference,
         _token(db,scope,resource),encode(_managers(db,scope)),
         encode(digest(signed) if resource=="services" else signed),digest(result),operation))
    row=db.execute("SELECT id FROM org_peer_use WHERE actor=? AND resource=? AND operation=?",
                   (actor,resource,operation)).fetchone()
    return row[0]


def inventory_page(entries, grant, namespace, data, field, *, start=None):
    """One signed snapshot of complete authorized resource descriptions."""
    snapshot = digest([grant, namespace, entries])
    after = data.get("after", "")
    if (type(after) is not str or data.get("grant", grant) != grant
            or after and data.get("grant") != grant):
        raise store.Conflict(_CHANGED)
    if start is None:
        start = 0
        if after:
            start = next((i for i in range(1,len(entries)) if digest([snapshot,i])==after), None)
            if start is None:
                raise store.Conflict(_CHANGED)
    page, size = [], 2
    for i in range(start,len(entries)):
        item = entries[i]
        cost = len(encode(item).encode()) + int(bool(page))
        if page and size+cost>16384:
            return dict(grant=grant, **{field:page}, after=digest([snapshot,i]))
        page.append(item)
        size += cost
    return dict(grant=grant, **{field:page}, after="")


def _purpose(value):
    purpose = store.clean(value,240,"purpose")
    if "join1_" in purpose or purpose!=value:
        raise ValueError("Describe the shared work using plain text.")
    return purpose


def tools(db, scope, signed, purpose, result):
    binding = _token(db,scope,"tools")
    if not binding:
        raise store.Conflict(_CHANGED)
    # A fresh signature changes on every retry. An explicit operation binds
    # one acquisition to the original placement, inputs and current result.
    # A direct board fetch without an operation records each signed read.
    operation = ""
    if "operation" in signed["data"]:
        operation = digest(["board-fetch", signed["reference"], identifier(signed["data"]["operation"])])
        if seats.installed(db, "org_peer_use"):
            prior = db.execute("""SELECT id,binding,request,result_digest FROM org_peer_use
                WHERE actor=? AND resource='tools' AND operation=?""", (scope.actor, operation)).fetchone()
            if prior:
                if (prior["binding"] != binding or json.loads(prior["request"])["data"] != signed["data"]
                        or prior["result_digest"] != digest(result)):
                    raise store.Conflict("Check the method and start a new acquisition.")
                return prior["id"]
    row = result["record"]
    # Only the intended audience can read a team artifact. The use ledger
    # records the identifier and version, never its source or test data.
    return _record(db,scope,"tools",signed,_purpose(purpose),
                   f"Fetched method #{row['id']} · {row['fingerprint'][:16]}",result,row["id"],operation=operation)


def _knowledge(db, scope, signed, data, *, vector=None):
    if set(data)!={"action","grant","purpose","query","ids"}:
        raise ValueError("Supply a search and the intended use.")
    permit=_token(db,scope,"knowledge")
    if not permit or permit!=data["grant"]:
        raise store.Conflict(_CHANGED)
    purpose = _purpose(data["purpose"])
    query = store.clean(data["query"],240,"shared query",optional=True)
    ids=data["ids"]
    if not isinstance(ids,list) or len(ids)>10 or any(type(v) is not int or not 1<=v<2**63 for v in ids):
        raise ValueError("Use up to ten shared references.")
    from . import org_agent_library
    key = org_agent_library.citation(query.removeprefix("@guides:").strip())
    if key:
        results = [n for n in org_agent_library.cited_note(db,scope.actor,key) if not ids or n["id"] in ids]
    else:
        # The legacy signed resource route must project the same public
        # text as a history search or exact citation, before taking its page.
        results=org_agent_library._notes(db,scope.actor,query,None if ids else vector,10,ids=ids or None)
    notes=list(islice(results,10))
    summary = ", ".join(f"#{n['id']}" for n in notes)
    event = _record(db,scope,"knowledge",signed,purpose,
                    "Read shared references "+summary if notes else "Shared search returned no matches.",notes)
    return dict(use=event,notes=notes)


def _can_review(db, scope, row, *, members=None):
    # Historical access never transfers to a new manager. Recheck both ends.
    if scope is None or scope.owner:
        return bool(scope and scope.owner)
    return (scope.seat(scope.actor).key==json.loads(row["supervisors"]).get(scope.actor)
            and scope.seat(row["actor"]) and scope.actor in {m["id"] for m in
                org_roster._lineage(db,row["actor"],members=members)[1:]})


def _reviewer(db, now, actor, *, scope=None):
    if actor is None:
        return seats.Scope(db,now,"owner",owner=True)
    # A signed read may reuse its full, already validated transaction scope.
    if scope is not None and (scope.db is not db or scope.now!=now or scope.actor!=actor
                              or scope.owner or not getattr(scope,"grant",None)):
        raise ValueError("Use the current resource scope.")
    view=scope if scope is not None else _scope(db,now,actor)
    if view and view.seat(actor).rank!="staff":
        return view


def _event(db, view, event):
    event=store.integer(event,1,2**53-1,"receipt")
    if seats.installed(db,"org_peer_use"):
        row=db.execute("SELECT * FROM org_peer_use WHERE id=?",(event,)).fetchone()
        if row and _can_review(db,view,row):
            return row
    raise store.Conflict(_CHANGED)


def _service(db, now, row):
    if row["reference"]<0:
        from . import org_peer_hosts
        return org_peer_hosts.status(db,now,row["actor"],-row["reference"])
    from . import org_peer_services
    return org_peer_services.status(db,now,row["actor"],row["reference"])


def _summary(view, row, active, *, detail=False):
    db, now = view.db, view.now
    item={k:row[k] for k in ("id","actor","name","resource","purpose","summary","at","reference")}
    item["state"]="delivered"
    if row["resource"]=="services":
        status=_service(db,now,row)
        item["state"]=status["state"] if status else "unavailable"
        if detail:
            item["service"]=status
    p=(row["actor"],row["resource"])
    if p not in active:
        limit = _limit(db,*p)
        # Historical owner reads also work outside an active assembly.
        binding = _binding(view,*p,limit) if not view.owner or seats.active(db) else None
        active[p] = binding, limit
    binding, limit = active[p]
    item["allowed"]=bool(binding and binding==row["binding"])
    item["blocked"]=bool(limit["blocked"] and limit["event"]==row["id"])
    item["reason"]=""
    if item["blocked"]:
        item["reason"]=db.execute("""SELECT reason FROM org_peer_rulings
            WHERE event=? ORDER BY id DESC LIMIT 1""",(row["id"],)).fetchone()[0]
    return item


def _current_overview(db, view, members):
    """Latest current use per authorized category, not a page of history."""
    if not seats.installed(db, "org_peer_use"):
        return dict(events=[], before=0)
    manager = view.seat(view.actor)
    if not manager or manager.reader:
        return dict(events=[], before=0)
    members = [member for member in members if member!=view.actor and view.eligible_seat(member)
               and any(p["id"]==view.actor for p in org_roster._lineage(db,member,members=view._members)[1:])]
    if not members:
        return dict(events=[], before=0)
    # A single current reporting snapshot can read its exact resource limits
    # together. Direct/nontransaction calls still use the fresh scalar lookup.
    limits = None
    if db.in_transaction:
        limits = {}
        if seats.installed(db,"org_peer_limits"):
            limits = {(r["actor"],r["resource"]):r for r in db.execute("""SELECT * FROM org_peer_limits
                WHERE actor IN (SELECT value FROM json_each(?))""",(store.compact(members),))}
    indexes = {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='index'
        AND name IN ('org_peer_use_latest','org_peer_use_current')""")}
    indexed = "org_peer_use_current" in indexes
    seek = " INDEXED BY org_peer_use_current" if indexed else ""
    match = ("actor=p.actor AND resource=p.resource AND binding=p.binding" if indexed else
             "actor=:actor AND resource=:resource AND binding=:binding")
    current = """at>:after AND at<=:now AND EXISTS
            (SELECT 1 FROM json_each(supervisors) WHERE key=:manager AND value=:key)"""
    # Preserve the exact bounded ID-head seek and time/clock correction
    # fallback for each current actor/category binding.
    head = (f"""SELECT id FROM (
        SELECT id,at,supervisors FROM org_peer_use INDEXED BY org_peer_use_latest
        WHERE {match} ORDER BY id DESC LIMIT 16)
        WHERE {current} ORDER BY id DESC LIMIT 1""" if "org_peer_use_latest" in indexes else "")
    candidate = ("("+head+")" if head else "NULL") if indexed else ":head"
    selected = f"coalesce({candidate},(SELECT max(id) FROM org_peer_use{seek} WHERE {match} AND {current}))"

    def pairs():
        for member in members:
            for resource in _RESOURCES:
                limit = _limit(db, member, resource, current=limits)
                if binding := _binding(view, member, resource, limit):
                    yield member,resource,binding,limit

    # A signed snapshot can seek its indexed category heads together.
    # Without the time-range index use scalar lookup: correlated fallback
    # otherwise repeats archive scanning with additional per-row work.
    # Outside a transaction keep each scalar limit adjacent to its read.
    batches = (list(pairs()),) if db.in_transaction and indexed else ([pair] for pair in pairs())
    rows = []
    for batch in batches:
        if not batch:
            continue
        active = {(actor,resource):(binding,limit) for actor,resource,binding,limit in batch}
        args = dict(after=view.now-86400,now=view.now,manager=view.actor,key=manager.key)
        if not indexed:
            actor,resource,binding,_ = batch[0]
            args.update(actor=actor,resource=resource,binding=binding)
            hit = db.execute(head,args).fetchone() if head else None
            candidates = db.execute(f"""SELECT id,actor,name,resource,purpose,summary,at,reference,binding,supervisors
                FROM org_peer_use WHERE id={selected}""",dict(args,head=hit[0] if hit else None))
        else:
            candidates = db.execute(f"""WITH pairs(actor,resource,binding) AS (
                SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]'),json_extract(value,'$[2]')
                FROM json_each(:pairs))
                SELECT r.id,r.actor,r.name,r.resource,r.purpose,r.summary,r.at,r.reference,r.binding,r.supervisors
                FROM pairs p CROSS JOIN org_peer_use r ON r.id={selected}""",
                dict(args,pairs=store.compact([pair[:3] for pair in batch])))
        for row in candidates:
            if _can_review(db, view, row,members=view._members):
                rows.append(_summary(view,row,active))
    return dict(events=sorted(rows,key=lambda r:r["id"],reverse=True),before=0)


def overview(db, actor, now, *, before=0, current=None, scope=None):
    if current is not None:
        view, members = current
        return _current_overview(db, view, members)
    before=store.integer(before,0,2**53-1,"page")
    if not seats.installed(db,"org_peer_use") or not (view:=_reviewer(db,now,actor,scope=scope)):
        return dict(events=[],before=0)
    entries,active=[],{}
    page_size=16
    where, args = ("id<?", [before]) if before else ("1", [])
    source = "org_peer_use"
    if not view.owner:
        # Exclude former reporting branches before checking old supervisor
        # receipts. This is only a conservative prefilter; _can_review still
        # checks the current lineage and exact historic supervisor binding.
        children = {}
        for member, info in view._members.items():
            children.setdefault(info["parent_id"], []).append(member)
        descendants, pending = {actor}, [actor]
        for parent in pending:
            for child in children.get(parent, ()):
                if child not in descendants:
                    descendants.add(child)
                    pending.append(child)
        descendants.discard(actor)
        if not descendants:
            return dict(events=[],before=0)
        actors=store.compact(sorted(descendants))
        where += " AND actor IN (SELECT value FROM json_each(?))"
        args.append(actors)
        # A covering actor-prefix seek can prove the entire sparse branch in
        # one page plus overflow. Only seek these IDs when none were omitted.
        if db.execute("SELECT 1 FROM pragma_index_list('org_peer_use') WHERE name='org_peer_use_current'").fetchone():
            candidates=[r[0] for r in db.execute("""SELECT id FROM org_peer_use INDEXED BY org_peer_use_current
                WHERE actor IN (SELECT value FROM json_each(?)) LIMIT ?""",(actors,page_size+1))]
            if len(candidates)<=page_size:
                if not candidates:
                    return dict(events=[],before=0)
                where += " AND id IN (SELECT value FROM json_each(?))"
                args.append(store.compact(candidates))
        # Keep the descending rowid stream for dense current history instead
        # of sorting all qualifying actor-index entries before a bounded page.
        source += " NOT INDEXED"
        where += " AND EXISTS (SELECT 1 FROM json_each(supervisors) WHERE key=? AND value=?)"
        args.extend((actor,view.seat(actor).key))
    for row in db.execute(f"""SELECT id,actor,name,resource,purpose,summary,at,reference,binding,supervisors
            FROM {source} WHERE """+where+" ORDER BY id DESC",args):
        if _can_review(db,view,row,members=view._members):
            if len(entries)==page_size:
                return dict(events=entries,before=entries[-1]["id"])
            entries.append(_summary(view,row,active))
    return dict(events=entries,before=0)


def inspect(db, now, actor, event, *, scope=None):
    view=_reviewer(db,now,actor,scope=scope)
    row=_event(db,view,event)
    request=json.loads(row["request"])
    # Do not disclose general service arguments to a manager. The resolved
    # method, purpose, plan digest and settlement are independently recorded.
    item=_summary(view,row,{},detail=True)
    details=dict(item,result_digest=row["result_digest"])
    if row["resource"]=="services":
        details["request_digest"]=request
    else:
        details.update(request=request,request_digest=digest(request))
    key=org_arrivals._signer(db)
    return dict(details,proof=wire._signed(key,b"use",details))


def restrict(db, actor, now, id, operation, reason, *, restore=False):
    """Withdraw a named member's access. Only the owner can clear a hold.

    A restored service still needs a fresh approval for its new binding.
    Replaying a settled decision never writes it a second time.
    """
    if restore and actor is not None:
        raise store.Conflict(_CHANGED)
    _install(db)
    row=_event(db,_reviewer(db,now,actor),id)
    reason=_purpose(reason)
    operation=identifier(operation)
    issuer=actor or "owner"
    action="restore" if restore else "restrict"
    previous=db.execute("""SELECT id,event,action,reason FROM org_peer_rulings
        WHERE actor=? AND operation=?""",(issuer,operation)).fetchone()
    if previous:
        if tuple(previous)[1:]!=(id,action,reason):
            raise store.Conflict(_CHANGED)
        return dict(id=previous["id"],action=action,event=id)
    member,resource=row["actor"],row["resource"]
    limit=_limit(db,member,resource)
    if restore:
        if not limit["blocked"] or limit["event"]!=id:
            raise store.Conflict(_CHANGED)
    elif token(db,now,member,resource)!=row["binding"]:
        raise store.Conflict(_CHANGED)
    db.execute("""INSERT INTO org_peer_limits VALUES(?,?,?,1,?)
        ON CONFLICT(actor,resource) DO UPDATE SET
        blocked=excluded.blocked,revision=revision+1,event=excluded.event""",
        (member,resource,not restore,id))
    receipt=db.execute("""INSERT INTO org_peer_rulings(at,actor,operation,event,reason,action)
        VALUES(?,?,?,?,?,?)""",(now,issuer,operation,id,reason,action)).lastrowid
    return dict(id=receipt,action=action,event=id)


def _catalog(db, scope):
    rights={r:key for r in _RESOURCES if (key:=_token(db,scope,r))}
    return dict(grant=scope.grant,goal=scope.goal,direction=scope.direction,resources=rights,rank=scope.seat(scope.actor).rank)


def exchange(db, now, row, data, state, *, signed, deployment, vector=None):
    """One signed request, authenticated by org_arrivals in this transaction."""
    actor=row["member"]
    if state!="placed" or row["sponsor"] or not signed or signed.get("data")!=data:
        raise store.Conflict(_CHANGED)
    action=data.get("action")
    if action=="receipt":
        from . import org_peer_review
        return org_peer_review.exchange(db,None,data,applicant=row["id"],deployment=deployment)
    if action in ("host_offer","hosts","host_request","host_result","host_idle","host_pull","host_check","host_finish"):
        from . import org_peer_hosts
        return org_peer_hosts.exchange(db,now,row,data,signed)
    if not (scope:=_scope(db,now,actor)) or not scope.direction:
        if action=="guide_check" and set(data)=={"action","reference"}:
            return dict(current=False)
        raise store.Conflict(_CHANGED)
    if action=="catalog" and set(data)=={"action"}:
        return _catalog(db, scope)
    if action in ("guides","guide_check"):
        from . import org_shared_guides
        return org_shared_guides.exchange(scope,signed,data)
    if action=="knowledge":
        return _knowledge(db,scope,signed,data,vector=vector)
    if action in ("services","preview","request","result"):
        from . import org_peer_services
        return org_peer_services.exchange(scope, signed, deployment)
    if action in ("worklog","task-link"):
        from . import org_worklog
        view=org_worklog.View(db,now,actor,scope=scope)
        params={k:v for k,v in data.items() if k!="action"}
        return view.change(params) if action=="task-link" else view.read(params)
    if action=="conversations":
        from . import org_peer_dialogue
        return org_peer_dialogue.read(db,actor,now,data,scope=scope)
    if scope.seat(actor).rank=="staff":
        raise store.Conflict(_CHANGED)
    if action=="supervise" or action=="notice" and "grant" in data:
        from . import org_peer_review
        return org_peer_review.exchange(db,scope,data,applicant=row["id"],deployment=deployment)
    if action=="notice" and set(data)=={"action"}:
        from . import org_peer_review
        return org_peer_review.notice(db,actor,now,deployment=deployment)
    if action=="overview" and set(data)<={"action","before"}:
        return overview(db,actor,now,before=data.get("before",0),scope=scope)
    if action=="inspect" and set(data)=={"action","id"}:
        return inspect(db,now,actor,data["id"],scope=scope)
    if action=="restrict" and set(data)=={"action","id","operation","reason"}:
        return restrict(db,actor,now,data["id"],data["operation"],data["reason"])
    raise ValueError("Select a shared resource or review an exact receipt.")
