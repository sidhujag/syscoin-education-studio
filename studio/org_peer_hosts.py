"""One operator's signed service offer. Studio carries requests, never machine access."""
from itertools import islice
import json

from . import org_arrivals, org_coord_events, org_peer_access as seats, org_peer_resources as uses, org_store as store
from .agent_store import _check, digest, encode, identifier


_CHANGED = "Refresh the server offer, service permissions and original operation."
_PULL = 4
_PENDING_PER_REQUESTER = 2 * _PULL
_FIELDS = {
    "host_offer":"label audience methods version", "hosts":"",
    "host_request":"host grant operation method purpose arguments", "host_result":"host grant operation",
    "host_idle":"host", "host_pull":"host", "host_check":"host id", "host_finish":"host id state response",
}


def _install(db):
    uses._install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_hosts(
        provider INTEGER PRIMARY KEY REFERENCES org_arrivals(id), host TEXT UNIQUE NOT NULL,
        binding TEXT NOT NULL, spec TEXT NOT NULL, label TEXT NOT NULL, audience TEXT NOT NULL,
        methods TEXT NOT NULL, expires INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_host_jobs(
        id INTEGER PRIMARY KEY, provider INTEGER NOT NULL REFERENCES org_arrivals(id), host TEXT NOT NULL,
        applicant INTEGER NOT NULL REFERENCES org_arrivals(id), actor TEXT NOT NULL, permission TEXT NOT NULL,
        operation TEXT NOT NULL, method TEXT NOT NULL, purpose TEXT NOT NULL, arguments TEXT NOT NULL,
        payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued', checked INTEGER NOT NULL DEFAULT 0,
        updated INTEGER NOT NULL, response TEXT, outcome TEXT, UNIQUE(actor,operation))""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_peer_host_pending ON org_peer_host_jobs(host,state,id)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_peer_host_admission
        ON org_peer_host_jobs(host,actor,permission) WHERE state='queued'""")


def _text(value, limit):
    if store.clean(value,limit)!=value or not value.isprintable():
        raise ValueError("Use a short single line for the server and its methods.")
    return value


def _object(value, limit):
    if type(value) is not dict or len((body:=encode(value)).encode())>limit:
        raise ValueError("Use a small JSON object for the operation.")
    return body


def _offer(db, now, row, data, workspace, binding):
    label=_text(data["label"],80)
    audience, methods=data["audience"],data["methods"]
    if (not org_arrivals._hex(data["version"],64) or not isinstance(audience,list)
            or not all(org_arrivals._hex(key,64) for key in audience) or len(set(audience))!=len(audience)
            or not isinstance(methods,list) or not 1<=len(methods)<=16
            or any(not isinstance(m,dict) or set(m)!={"name","description"} for m in methods)
            or len({identifier(m["name"]) for m in methods})!=len(methods)):
        raise ValueError("List the permitted public keys, methods and operator revision.")
    for m in methods:
        _text(m["description"],240)
    _install(db)
    old=db.execute("SELECT host,spec FROM org_peer_hosts WHERE provider=?",(row["id"],)).fetchone()
    spec=digest([workspace,row["reference"],binding,data["version"],label,sorted(audience),methods])
    # Renewal keeps the grant. Changing back to an earlier configuration must
    # not reactivate jobs from its first appearance.
    host=old["host"] if old and old["spec"]==spec else digest(["host",spec,old["host"] if old else ""])
    expires=now+180
    db.execute("""INSERT INTO org_peer_hosts VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(provider) DO UPDATE SET host=excluded.host,binding=excluded.binding,spec=excluded.spec,
        label=excluded.label,audience=excluded.audience,methods=excluded.methods,expires=excluded.expires""",
        (row["id"],host,binding,spec,label,encode(audience),encode(methods),expires))
    return dict(host=host,expires=expires,probe=True)


def _binding(db, scope):
    return scope and scope.direction and uses._token(db,scope,"services")


_PROVIDERS = """SELECT h.*,a.member FROM org_peer_hosts h JOIN org_arrivals a ON a.id=h.provider
    WHERE a.state='placed' AND a.sponsor=''"""


def _authorized(db, now, host, *, scope=None):
    """The offer revision and service grant outlive its availability heartbeat."""
    if not seats.installed(db,"org_peer_hosts"):
        return
    offer = db.execute(_PROVIDERS + " AND h.host=?", (host,)).fetchone()
    if offer:
        if not scope or scope.db is not db or scope.now!=now or scope.actor!=offer["member"]:
            scope=uses._scope(db,now,offer["member"])
        if _binding(db,scope)==offer["binding"]:
            return offer


def _live(db, now, host, *, scope=None):
    offer=_authorized(db,now,host,scope=scope)
    if offer and offer["expires"]>now:
        return offer


def _grant(offer, row, binding, *, audience=None):
    # A queue read may reuse the audience decoded from this same offer.
    if offer and binding and row["public_key"] in (json.loads(offer["audience"]) if audience is None else audience):
        return digest([offer["host"],row["reference"],binding])


def offers(scope, row, binding):
    """Resolve all live providers against the requester's transaction snapshot."""
    if not seats.installed(scope.db, "org_peer_hosts"):
        return
    rows = scope.db.execute(_PROVIDERS + " AND h.expires>? ORDER BY h.provider", (scope.now,))
    for offer in rows:
        grant = _grant(offer, row, binding)
        if grant and uses._token(scope.db, scope, "services", actor=offer["member"]) == offer["binding"]:
            yield dict(host=offer["host"], label=offer["label"], methods=json.loads(offer["methods"]), grant=grant)


def _requester(db, now, offer, job, *, requesters=None):
    if (not offer or not job or offer["host"]!=job["host"] or offer["provider"]!=job["provider"]
            or job["method"] not in {m["name"] for m in json.loads(offer["methods"])}):
        raise store.Conflict(_CHANGED)
    actor=job["actor"]
    if requesters is not None and actor in requesters:
        scope=requesters[actor]
    else:
        scope=uses._scope(db,now,actor)
        if requesters is not None:
            requesters[actor]=scope
    binding=_binding(db,scope)
    # The original signed use must still be accounted for under this seat.
    row=db.execute("""SELECT a.*,u.result_digest FROM org_arrivals a JOIN org_peer_use u ON u.actor=a.member
        WHERE a.id=? AND a.member=? AND a.state='placed' AND a.sponsor=''
        AND u.resource='services' AND u.reference=? AND u.binding=? AND u.operation=?""",
        (job["applicant"],job["actor"],-job["id"],binding,":"+job["operation"])).fetchone()
    if (not row or _grant(offer,row,binding)!=job["permission"]
            or job["state"]!="queued" and row["result_digest"]!=job["outcome"]):
        raise store.Conflict(_CHANGED)
    return row,scope.grant


def _pending(db, now, offer, job, *, requesters=None):
    if not job or job["state"]!="queued":
        raise store.Conflict(_CHANGED)
    row,grant=_requester(db,now,offer,job,requesters=requesters)
    return row,grant,job["method"],json.loads(job["arguments"]),job["operation"]


def _jobs(scope, offer):
    db,now=scope.db,scope.now
    if not db.execute("SELECT 1 FROM org_peer_host_jobs WHERE host=? AND state='queued' LIMIT 1",
                      (offer["host"],)).fetchone():
        return
    # An obsolete requester permission can never become current again.
    # Seek only today's eligible actor/grant pairs using the admission index,
    # retaining all old receipts and the final exact per-job authority check.
    candidates=[]
    audience=set(json.loads(offer["audience"]))
    for actor,row in org_coord_events.current_placements(db,scope._members).items():
        if row["public_key"] not in audience:
            continue
        if grant := _grant(offer,row,uses._token(db,scope,"services",actor=actor),audience=audience):
            candidates.append([actor,grant])
    requesters={}  # Same actor and transaction only; recheck each job receipt below.
    for job in db.execute("""SELECT j.* FROM json_each(?) p CROSS JOIN org_peer_host_jobs j
        WHERE j.host=? AND j.state='queued' AND j.actor=json_extract(p.value,'$[0]')
        AND j.permission=json_extract(p.value,'$[1]') ORDER BY j.id""",
                          (encode(candidates),offer["host"])):
        try:
            requester,_,method,arguments,operation=_pending(db,now,offer,job,requesters=requesters)
        except store.Conflict:
            continue
        yield dict(id=job["id"],actor=requester["member"],public_key=requester["public_key"],
                   method=method,arguments=arguments,operation=operation,purpose=job["purpose"])


def _job(db, row, host, id):
    if seats.installed(db,"org_peer_host_jobs"):
        return db.execute("""SELECT * FROM org_peer_host_jobs WHERE id=? AND host=? AND provider=?""",
                          (id,host,row["id"])).fetchone()


def principal(db, now, row, host, id):
    """Resolve a live job only for its original authenticated provider."""
    if not org_arrivals._hex(host,64) or type(id) is not int or not 0<id<2**53:
        raise store.Conflict(_CHANGED)
    return _pending(db,now,_live(db,now,host),_job(db,row,host,id))


def status(db, now, actor, id):
    """Supervisor receipt. No operator allowlist, inputs or result body."""
    job=db.execute("SELECT * FROM org_peer_host_jobs WHERE id=? AND actor=?",(id,actor)).fetchone()
    if job:
        result={k:job[k] for k in ("id","method","state","updated")}
        if job["state"]=="succeeded":
            result["delivery"]="stored" if job["response"] is not None else "withheld"
        if job["state"]=="queued":
            try:
                check=_authorized if job["checked"] else _live
                _pending(db,now,check(db,now,job["host"]),job)
            except store.Conflict:
                result["state"]="unavailable"
        return result


def _result(db, now, offer, job, *, requesters=None):
    _requester(db,now,offer,job,requesters=requesters)
    result=dict(id=job["id"],state=job["state"])
    if job["state"]=="succeeded":
        if job["response"] is None:
            return dict(result,state="withheld")
        result["response"]=json.loads(job["response"])
        if digest([job["state"],result["response"]])!=job["outcome"]:
            raise store.Conflict(_CHANGED)
    return result


def _request(db, now, row, scope, data, signed, offer):
    operation=identifier(data["operation"])
    job=db.execute("SELECT * FROM org_peer_host_jobs WHERE actor=? AND operation=?",
                   (scope.actor,operation)).fetchone()
    if job:
        # Reading an admitted operation (including recovery after a lost
        # acknowledgement) neither starts work nor renews the provider.
        if (job["permission"]!=data["grant"] or job["applicant"]!=row["id"]
                or data["action"]=="host_request" and job["payload"]!=digest(data)):
            raise store.Conflict(_CHANGED)
        # The signed exchange already resolved this exact requester's
        # current scope. Reuse it only for this transaction's receipt check.
        return _result(db, now, offer, job, requesters={scope.actor:scope})
    if (data["action"]!="host_request" or offer["expires"]<=now
            or data["method"] not in [m["name"] for m in json.loads(offer["methods"])]):
        raise store.Conflict(_CHANGED)
    purpose=uses._purpose(data["purpose"])
    arguments=_object(data["arguments"],22000)
    # Bound a requester's live backlog to two provider pulls. A stale seat or
    # offer cannot block a fresh permission. Exact retries already returned
    # above, and this check and admission share the signed write transaction.
    if db.execute("""SELECT 1 FROM org_peer_host_jobs WHERE host=? AND actor=?
            AND permission=? AND state='queued' LIMIT 1 OFFSET ?""",
            (offer["host"],scope.actor,data["grant"],_PENDING_PER_REQUESTER-1)).fetchone():
        raise store.Conflict("Eight requests are already waiting with this host. Check their results before requesting more.")
    key=db.execute("""INSERT INTO org_peer_host_jobs(provider,host,applicant,actor,permission,operation,method,
        purpose,arguments,payload,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (offer["provider"],offer["host"],row["id"],scope.actor,data["grant"],operation,data["method"],
         purpose,arguments,digest(data),now)).lastrowid
    result=dict(id=key,state="queued")
    summary=f"{offer['label']} · {data['method']} · request #{key}"
    uses._record(db,scope,"services",signed,purpose,summary,result,-key,operation=operation)
    return result


def _settled(state, response):
    return "withheld" if state=="succeeded" and response is None else state


def _finish(db, now, row, data, offer):
    job=_job(db,row,data["host"],data["id"])
    state=data["state"]
    if not job or state not in ("succeeded","failed"):
        raise store.Conflict(_CHANGED)
    if "outcome" in data:
        # Reconcile without resending a private result that may be withheld.
        outcome=data["outcome"]
        if not org_arrivals._hex(outcome,64):
            raise store.Conflict(_CHANGED)
        response=None
    else:
        response=_object(data["response"],8000)
        outcome=digest([state,data["response"]])
    if job["state"]!="queued":
        if state!=job["state"] or outcome!=job["outcome"]:
            raise store.Conflict(_CHANGED)
        response=job["response"]
    else:
        # Expiry bars a new assignment. Only work admitted before expiry can
        # finish afterwards, and both parties still need their original grants.
        if not job["checked"] and (not offer or offer["expires"]<=now):
            raise store.Conflict(_CHANGED)
        try:
            _pending(db,now,offer,job)
        except store.Conflict:
            # A provider that checked immediately before an effect may settle
            # it after revocation. Retain only status and the receipt digest.
            if not job["checked"]:
                raise
            response=None
        else:
            if response is None:
                # Still authorized, but the original body hasn't arrived.
                return dict(id=job["id"],state="unconfirmed")
        # The original request digest is sufficient for exact retries.
        db.execute("UPDATE org_peer_host_jobs SET arguments='{}',state=?,updated=?,outcome=?,response=? WHERE id=?",
                   (state,now,outcome,response if state=="succeeded" else None,job["id"]))
        db.execute("UPDATE org_peer_use SET result_digest=? WHERE resource='services' AND reference=?",
                   (outcome,-job["id"]))
    return dict(id=job["id"],state=_settled(state,response))


def exchange(db, now, row, data, signed):
    """The resource channel authenticated the placement, signature and serial."""
    action=data["action"]
    confirming=action=="host_finish" and "outcome" in data
    fields="host id state outcome" if confirming else _FIELDS[action]
    allowed = (set(data)<={"action","grant","after"} if action=="hosts"
               else set(data)=={"action",*fields.split()})
    if (not allowed or "join1_" in encode(data)
            or "host" in data and not org_arrivals._hex(data["host"],64)):
        raise ValueError("Use the exact fields of one server operation.")
    _check(data)
    if "id" in data:
        store.integer(data["id"],1,2**53-1,"request")
    scope=None if action in ("host_finish","host_check") else uses._scope(db,now,row["member"])
    lookup=_authorized if action in ("host_finish","host_request","host_result") else _live
    offer=lookup(db,now,data["host"],scope=scope) if "host" in data else None
    if action=="host_finish":
        return _finish(db,now,row,data,offer)
    if action=="host_check":
        try:
            _pending(db,now,offer,_job(db,row,data["host"],data["id"]))
        except store.Conflict:
            return dict(current=False)
        db.execute("UPDATE org_peer_host_jobs SET checked=1 WHERE id=? AND checked=0",(data["id"],))
        return dict(current=True)
    if not (binding:=_binding(db,scope)):
        raise store.Conflict(_CHANGED)
    if action=="host_offer":
        return _offer(db,now,row,data,signed["workspace"],binding)
    if action=="host_idle":
        # A gap can mean an older offer is still in flight. Require a normal
        # ordered refresh to fence it. Never deliver a job on a repeatable read.
        idle = (signed["serial"] == row["serial"] and offer is not None
                and offer["provider"] == row["id"] and offer["expires"] > now + 90
                and next(_jobs(scope, offer), None) is None)
        return dict(idle=idle)
    if action=="hosts":
        return uses.inventory_page(list(offers(scope,row,binding)),binding,"peer-hosts",data,"hosts")
    if action=="host_pull":
        if not offer or offer["provider"]!=row["id"]:
            raise store.Conflict(_CHANGED)
        return dict(jobs=list(islice(_jobs(scope, offer),_PULL)))
    if not data["grant"] or _grant(offer,row,binding)!=data["grant"]:
        raise store.Conflict(_CHANGED)
    return _request(db,now,row,scope,data,signed,offer)
