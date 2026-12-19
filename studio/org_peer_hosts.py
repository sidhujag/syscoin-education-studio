"""One operator's signed service offer. Studio carries requests, never machine access."""
import json

from . import org_arrivals, org_peer_access as seats, org_peer_resources as uses, org_store as store
from .agent_store import _check, digest, encode, identifier


_CHANGED = "Refresh the server offer, service permissions and original operation."
_FIELDS = {
    "host_offer":"label audience methods version", "hosts":"",
    "host_request":"host grant operation method purpose arguments", "host_result":"host grant operation",
    "host_pull":"host", "host_check":"host id", "host_finish":"host id state response",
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
    return dict(host=host,expires=expires)


def _binding(db, scope):
    return scope and scope.direction and uses._token(db,scope,"services")


def _live(db, now, host):
    if not seats.installed(db,"org_peer_hosts"):
        return
    offer=db.execute("""SELECT h.*,a.member FROM org_peer_hosts h JOIN org_arrivals a ON a.id=h.provider
        WHERE h.host=? AND h.expires>? AND a.state='placed' AND a.sponsor=''""",(host,now)).fetchone()
    if offer and _binding(db,uses._scope(db,now,offer["member"]))==offer["binding"]:
        return offer


def _grant(offer, row, binding):
    if offer and binding and row["public_key"] in json.loads(offer["audience"]):
        return digest([offer["host"],row["reference"],binding])


def _pending(db, now, offer, job):
    if not offer or not job or job["state"]!="queued" or offer["host"]!=job["host"]:
        raise store.Conflict(_CHANGED)
    scope=uses._scope(db,now,job["actor"])
    binding=_binding(db,scope)
    # The original signed use must still be accounted for under this seat.
    row=db.execute("""SELECT a.* FROM org_arrivals a JOIN org_peer_use u ON u.actor=a.member
        WHERE a.id=? AND a.member=? AND a.state='placed' AND a.sponsor=''
        AND u.resource='services' AND u.reference=? AND u.binding=?""",
        (job["applicant"],job["actor"],-job["id"],binding)).fetchone()
    if not row or _grant(offer,row,binding)!=job["permission"]:
        raise store.Conflict(_CHANGED)
    return row,scope.grant,job["method"],json.loads(job["arguments"]),job["operation"]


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
        if job["state"]=="queued":
            try:
                _pending(db,now,_live(db,now,job["host"]),job)
            except store.Conflict:
                result["state"]="unavailable"
        return result


def _request(db, now, row, scope, data, signed, offer):
    operation=identifier(data["operation"])
    job=db.execute("SELECT * FROM org_peer_host_jobs WHERE actor=? AND operation=?",
                   (scope.actor,operation)).fetchone()
    if job:
        if (job["permission"]!=data["grant"] or job["applicant"]!=row["id"]
                or data["action"]=="host_request" and job["payload"]!=digest(data)):
            raise store.Conflict(_CHANGED)
        result=dict(id=job["id"],state=job["state"])
        if job["state"]=="succeeded":
            if job["response"] is None:
                raise store.Conflict(_CHANGED)
            result["response"]=json.loads(job["response"])
        return result
    if data["action"]!="host_request" or data["method"] not in [m["name"] for m in json.loads(offer["methods"])]:
        raise store.Conflict(_CHANGED)
    purpose=uses._purpose(data["purpose"])
    arguments=_object(data["arguments"],22000)
    key=db.execute("""INSERT INTO org_peer_host_jobs(provider,host,applicant,actor,permission,operation,method,
        purpose,arguments,payload,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (offer["provider"],offer["host"],row["id"],scope.actor,data["grant"],operation,data["method"],
         purpose,arguments,digest(data),now)).lastrowid
    result=dict(id=key,state="queued")
    summary=f"{offer['label']} · {data['method']} · request #{key}"
    uses._record(db,scope,"services",signed,purpose,summary,result,-key,operation=operation)
    return result


def _finish(db, now, row, data, offer):
    job=_job(db,row,data["host"],data["id"])
    state=data["state"]
    if not job or state not in ("succeeded","failed"):
        raise store.Conflict(_CHANGED)
    response=_object(data["response"],8000)
    outcome=digest([state,data["response"]])
    if job["state"]!="queued":
        if outcome!=job["outcome"]:
            raise store.Conflict(_CHANGED)
    else:
        try:
            _pending(db,now,offer,job)
        except store.Conflict:
            # A provider that checked immediately before an effect may settle
            # it after revocation. Retain only status and the receipt digest.
            if not job["checked"]:
                raise
            response=None
        # The original request digest is sufficient for exact retries.
        db.execute("UPDATE org_peer_host_jobs SET arguments='{}',state=?,updated=?,outcome=?,response=? WHERE id=?",
                   (state,now,outcome,response if state=="succeeded" else None,job["id"]))
        db.execute("UPDATE org_peer_use SET result_digest=? WHERE resource='services' AND reference=?",
                   (outcome,-job["id"]))
    return dict(id=job["id"],state=state)


def exchange(db, now, row, data, signed):
    """The existing resource channel authenticated the placement, signature and fresh serial."""
    action=data["action"]
    if (set(data)!={"action",*_FIELDS[action].split()} or "join1_" in encode(data)
            or "host" in data and not org_arrivals._hex(data["host"],64)):
        raise ValueError("Use the exact fields of one server operation.")
    _check(data)
    if "id" in data:
        store.integer(data["id"],1,2**53-1,"request")
    offer=_live(db,now,data["host"]) if "host" in data else None
    if action=="host_finish":
        return _finish(db,now,row,data,offer)
    if action=="host_check":
        try:
            _pending(db,now,offer,_job(db,row,data["host"],data["id"]))
        except store.Conflict:
            return dict(current=False)
        db.execute("UPDATE org_peer_host_jobs SET checked=1 WHERE id=? AND checked=0",(data["id"],))
        return dict(current=True)
    scope=uses._scope(db,now,row["member"])
    if not (binding:=_binding(db,scope)):
        raise store.Conflict(_CHANGED)
    if action=="host_offer":
        return _offer(db,now,row,data,signed["workspace"],binding)
    if action=="hosts":
        hosts=[]
        if seats.installed(db,"org_peer_hosts"):
            for key, in db.execute("SELECT host FROM org_peer_hosts WHERE expires>? ORDER BY provider",(now,)):
                offer=_live(db,now,key)
                if grant:=_grant(offer,row,binding):
                    hosts.append(dict(host=key,label=offer["label"],methods=json.loads(offer["methods"]),grant=grant))
        return dict(hosts=hosts)
    if action=="host_pull":
        if not offer or offer["provider"]!=row["id"]:
            raise store.Conflict(_CHANGED)
        jobs=[]
        for job in db.execute("SELECT * FROM org_peer_host_jobs WHERE host=? AND state='queued' ORDER BY id",
                              (offer["host"],)):
            try:
                requester,_,method,arguments,operation=_pending(db,now,offer,job)
            except store.Conflict:
                continue
            jobs.append(dict(id=job["id"],actor=requester["member"],public_key=requester["public_key"],
                             method=method,arguments=arguments,operation=operation,purpose=job["purpose"]))
            if len(jobs)==4:
                break
        return dict(jobs=jobs)
    if not data["grant"] or _grant(offer,row,binding)!=data["grant"]:
        raise store.Conflict(_CHANGED)
    return _request(db,now,row,scope,data,signed,offer)
