"""Owner-limited CPU experiments for signed, independently hosted members.

The Studio transaction orders approvals, claims and one final dispatch. This
module neither opens connections nor executes programs. The existing worker
owns the isolated runner, host credentials and the last check before sending.
"""

from . import org_roster
from hashlib import sha256
import json
import re

from . import agent_arrival as wire, cloud_machine, org_arrivals, org_fleet
from . import client_peer_numeric as numeric, org_peer_access as access, org_store as store
from .agent_store import digest, encode, identifier


_LIMITS = dict(cores=1, cpu_seconds=90, memory_mib=512)
_JOBS, _MINUTES = 8, 60
_IMAGE = re.compile("sha256:[0-9a-f]{64}")
_CHANGED = "Check the current team, CPU permission and server before trying again."
_STATES = ("queued", "claimed", "running", "completed", "failed", "unknown", "cancelled")
_PERMISSIONS_INDEX = """CREATE INDEX IF NOT EXISTS org_peer_cpu_current_permissions
    ON org_peer_cpu_grants(actor,expires) WHERE revoked=0"""


def installed(db):
    return access.installed(db, "org_peer_cpu_grants")


def _install(db):
    access.install(db)
    if installed(db):
        return
    db.execute("""CREATE TABLE org_peer_cpu_grants(
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, name TEXT NOT NULL, binding TEXT NOT NULL,
        slot TEXT NOT NULL, revision INTEGER NOT NULL, image TEXT NOT NULL, deployment TEXT NOT NULL,
        created INTEGER NOT NULL, expires INTEGER NOT NULL, quota INTEGER NOT NULL, used INTEGER DEFAULT 0,
        revoked INTEGER DEFAULT 0, revoker TEXT DEFAULT '', reason TEXT DEFAULT '')""")
    db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")
    db.execute(_PERMISSIONS_INDEX)
    db.execute("""CREATE TABLE org_peer_cpu_jobs(
        id INTEGER PRIMARY KEY, grant_id INTEGER REFERENCES org_peer_cpu_grants(id),
        request TEXT NOT NULL, program_sha256 TEXT NOT NULL, state TEXT NOT NULL,
        created INTEGER NOT NULL, deadline INTEGER DEFAULT 0, started INTEGER DEFAULT 0,
        finished INTEGER DEFAULT 0, output TEXT DEFAULT '', proof TEXT DEFAULT '')""")
    db.execute("CREATE INDEX org_peer_cpu_queue ON org_peer_cpu_jobs(state,id)")
    db.execute("CREATE INDEX org_peer_cpu_usage ON org_peer_cpu_jobs(grant_id,id)")
    db.execute("""CREATE TABLE org_peer_cpu_writes(
        principal TEXT, operation TEXT, checksum TEXT NOT NULL, result TEXT NOT NULL,
        request TEXT NOT NULL, PRIMARY KEY(principal,operation))""")


def _open(db):
    return access.sharing(db) and access.installed(db, "org_arrival_signer")


def offer(db, slot, revision, now, image):
    """Bind a private SSH sample to the accepted fleet observation. Reporters cannot offer this lane."""
    if (not _open(db) or type(image) is not str or not _IMAGE.fullmatch(image) or not org_fleet.installed(db)
            or not access.installed(db,"org_server_observations")):
        return False
    row = db.execute("""SELECT sampled FROM org_server_observations o JOIN org_compute_hosts h
        USING(slot,revision) WHERE slot=? AND revision=? AND h.seen=? AND NOT o.removed""",
        (slot,revision,now)).fetchone()
    if not row:
        return False
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_cpu_hosts(
        slot TEXT PRIMARY KEY,revision INTEGER NOT NULL,sample INTEGER NOT NULL,image TEXT NOT NULL)""")
    db.execute("INSERT OR REPLACE INTO org_peer_cpu_hosts VALUES(?,?,?,?)",(slot,revision,row[0],image))
    # A different runner on the same server revision ends access permanently.
    # Returning to the previous image must not unblock a pending dispatch.
    if installed(db) and db.execute("""UPDATE org_peer_cpu_grants SET revoked=?,revoker='studio',
            reason='Runner image changed.' WHERE slot=? AND revision=? AND image!=?
            AND revoked=0 AND expires>?""",(now,slot,revision,image,now)).rowcount:
        expire(db,now)
    return True


def _hosts(db, now):
    if not access.installed(db,"org_peer_cpu_hosts"):
        return {}
    hosts = {}
    readings = {item["slot"]:item for item in org_fleet.inventory(db,now)}
    for slot,rev,image,matching in db.execute("""SELECT s.slot,s.revision,h.image,h.sample=o.sampled
            FROM org_servers s JOIN org_peer_cpu_hosts h USING(slot,revision)
            JOIN org_server_observations o USING(slot,revision)
            WHERE s.job_mode AND NOT o.removed ORDER BY s.slot"""):
        sample = readings[slot]
        ready = bool(matching and sample["available"] and not sample["issue"]
                     and sample.get("service","") in ("","active"))
        fields = ("load100","cores","ram_available_mib","disk_free_mib","disk_total_mib")
        ready = ready and all(type(sample.get(k)) is int and sample[k]>=0 for k in fields)
        info = {k:sample.get(k) for k in ("load100","cores","ram_available_mib","ram_total_mib")}
        hosts[slot] = dict(info, slot=slot, revision=rev, label=sample["label"], image=image,
                           available=bool(ready and cloud_machine.idle(sample)),
                           issue=sample["issue"] or sample.get("cpu_reason",""))
    return hosts


def _public_host(host):
    return {key:value for key,value in host.items() if key!="image"}


class _View:
    """Reconstruct the audience from the current transaction, never a cached membership."""
    def __init__(self, db, now, deployment=""):
        self.db, self.now, self.deployment = db, int(now), deployment
        self.hosts = _hosts(db,self.now)
        self.members = {}
        self.enabled = _open(db)
        if not self.enabled:
            return
        from . import cloud_assembly, org_coord_events
        workspace = wire._public(org_arrivals._signer(db))
        batch = cloud_assembly.current(db)["batch"]
        self.scope = access.Scope(db,self.now,"owner",owner=True)
        for row in org_coord_events.current_placements(db, self.scope._members).values():
            actor = row["member"]
            seat = self.scope.eligible_seat(actor)
            if (not seat or not org_arrivals._hex(row["public_key"],64)
                    or not org_arrivals._hex(row["identity"],32)):
                continue
            managers = {}
            parent = seat.parent
            while parent:
                manager = self.scope.eligible_seat(parent)
                if not manager:
                    break
                managers[parent] = manager.grant
                parent = manager.parent
            if seat.parent and (self.scope._coordinator if db.in_transaction else org_roster.coordinator(db)) not in managers:
                continue
            binding = digest(["peer-cpu-v1",workspace,batch,row["reference"],row["public_key"],
                              actor,seat.grant,managers,_LIMITS])
            self.members[actor] = (seat.name,binding,managers,row["reference"])

    def actor(self, actor, *, prior=...):
        if actor not in self.members:
            raise store.Conflict(_CHANGED)
        name, binding, _, _ = self.members[actor]
        if prior is ...:
            prior = self.db.execute("SELECT * FROM org_peer_cpu_grants WHERE actor=? ORDER BY id DESC LIMIT 1",
                                    (actor,)).fetchone() if installed(self.db) else None
        last = [prior["id"],self.state(prior)] if prior else None
        return dict(actor=actor,name=name,scope=digest([binding,last,self.deployment]))

    def actors(self):
        if not self.db.in_transaction:
            return [self.actor(a) for a in self.members]
        # Only a current roster member's newest grant affects their owner
        # approval preview, even if that grant is revoked, stale or expired.
        prior = {}
        if self.members and installed(self.db):
            # A restored snapshot without the actor/ID index retains the
            # original per-actor seek, rather than a correlated full scan.
            if not self.db.execute("SELECT 1 FROM pragma_index_list('org_peer_cpu_grants') WHERE name='org_peer_cpu_actor'").fetchone():
                return [self.actor(a) for a in self.members]
            prior = {r["actor"]:r for r in self.db.execute("""SELECT g.* FROM json_each(?) a
                JOIN org_peer_cpu_grants g ON g.id=(SELECT id FROM org_peer_cpu_grants
                    WHERE actor=a.value ORDER BY id DESC LIMIT 1)""",(encode(list(self.members)),))}
        return [self.actor(a, prior=prior.get(a)) for a in self.members]

    def manages(self, actor, grant):
        member = self.members.get(grant["actor"])
        return bool(member and member[1]==grant["binding"] and actor in member[2])

    def state(self, grant):
        if grant["revoked"]:
            return "revoked"
        if self.now>=grant["expires"]:
            return "expired"
        member = self.members.get(grant["actor"])
        host = self.hosts.get(grant["slot"])
        if (not member or member[1]!=grant["binding"] or self.now<grant["created"]
                or self.deployment and grant["deployment"]!=self.deployment or not host
                or host["revision"]!=grant["revision"] or host["image"]!=grant["image"]):
            return "stale"
        return "active" if grant["used"]<grant["quota"] else "exhausted"


def _token(grant):
    return digest([grant[k] for k in ("id","binding","slot","revision","image","deployment",
                                      "created","expires","quota")])


def _grant(db, ident):
    return db.execute("SELECT * FROM org_peer_cpu_grants WHERE id=?",(ident,)).fetchone()


def _job(db, ident):
    return db.execute("SELECT * FROM org_peer_cpu_jobs WHERE id=?",(ident,)).fetchone()


def _id(value):
    return store.integer(value,1,2**63-1,"CPU record")


def _shape(data, *names):
    if type(data) is not dict or set(data)!={"action",*names}:
        raise ValueError("Check the CPU request fields.")


def _cache(db, principal, data):
    key = (principal,identifier(data["operation"]))
    row = db.execute("SELECT checksum,result FROM org_peer_cpu_writes WHERE principal=? AND operation=?",
                     key).fetchone() if installed(db) else None
    if row and row[0]!=digest(data):
        raise store.Conflict("This operation already has a different CPU receipt.")
    return json.loads(row[1]) if row else None


def _record(db, principal, data, result, signed=None):
    db.execute("INSERT INTO org_peer_cpu_writes VALUES(?,?,?,?,?)",
               (principal,data["operation"],digest(data),encode(result),encode(signed) if signed else ""))
    return result


def _sha(text):
    return sha256(text.encode()).hexdigest()


def _summary(job):
    return {k:job[k] for k in ("id","grant_id","state","created","started","finished")}


def _evidence(job, grant, packet):
    return dict(_summary(job),workspace=packet["workspace"],actor=grant["actor"],
                slot=grant["slot"],revision=grant["revision"],request_sha256=digest(packet),
                program_sha256=job["program_sha256"],image=grant["image"],
                output_sha256=_sha(job["output"]) if job["output"] else "",**_LIMITS)


def _seal(db, ident):
    job = _job(db,ident)
    evidence = _evidence(job, _grant(db,job["grant_id"]), json.loads(job["request"]))
    proof = wire._signed(org_arrivals._signer(db),b"compute",evidence)
    db.execute("UPDATE org_peer_cpu_jobs SET proof=? WHERE id=?",(encode(proof),ident))


def _verify(db, job, grant):
    packet = json.loads(job["request"])
    workspace = wire._public(org_arrivals._signer(db))
    original = wire._verify(packet["public_key"],b"request",packet)
    signed = json.loads(job["proof"])
    proof = wire._verify(workspace,b"compute",signed)
    if (workspace!=packet["workspace"] or proof!=_evidence(job,grant,packet)
            or original["data"]["grant"]!=_token(grant)
            or _sha(original["data"]["program"])!=job["program_sha256"]):
        raise store.Conflict("This CPU record does not match its signed receipt.")
    return dict(_summary(job), request=packet, proof=signed, program_sha256=proof["program_sha256"],
                output_sha256=proof["output_sha256"])


def _inspection_job(db, ident):
    job = _job(db,_id(ident)) if installed(db) else None
    if not job:
        raise store.Conflict(_CHANGED)
    return job


def inspect(db, now, id, *, actor=None, deployment=""):
    """Trusted owner or a currently assigned supervisor, on explicit request only."""
    job = _inspection_job(db,id)
    return _inspect(_View(db,now,deployment),job,actor)


def _inspect(view, job, actor):
    db = view.db
    grant = _grant(db,job["grant_id"])
    if actor is not None and not view.manages(actor,grant):
        raise store.Conflict(_CHANGED)
    receipt = _verify(db,job,grant)
    data = receipt["request"]["data"]
    return dict(receipt, **{k:grant[k] for k in ("actor","name","slot","revision","image")},
                grant_state=view.state(grant),purpose=data["purpose"],program=data["program"],
                workspace=receipt["request"]["workspace"],output=job["output"])


def _report(view, actor=None):
    db = view.db
    result = dict(grants=[],jobs=[])
    if not installed(db):
        return result
    selected = {}
    source, prefix = "org_peer_cpu_grants", ""
    params = dict(now=view.now)
    if actor is not None:
        # Bound the visible reporting chain, not the entire organization's
        # history. Unrelated grants cannot displace a supervisor's receipts.
        bindings = {member: binding for member, (_, binding, managers, _) in view.members.items()
                    if actor in managers}
        if not bindings:
            return result
        params["bindings"] = encode(bindings)
        source = "visible"
        prefix = """WITH visible AS (
            SELECT g.* FROM org_peer_cpu_grants g
            JOIN json_each(:bindings) a ON a.key=g.actor AND a.value=g.binding) """
    query = prefix+f"""SELECT * FROM {source} WHERE id IN
            (SELECT id FROM {source} ORDER BY id DESC LIMIT 64)
            OR (expires>:now AND revoked=0) ORDER BY id DESC"""
    if actor is None and db.execute("SELECT 1 FROM pragma_index_list('org_peer_cpu_grants') WHERE name='org_peer_cpu_current_permissions'").fetchone():
        # The owner receives both recent and still-unexpired grants. Seek the
        # two ID sets separately; IN deduplicates grants that meet both rules.
        query = """SELECT * FROM org_peer_cpu_grants WHERE id IN (
            SELECT id FROM (SELECT id FROM org_peer_cpu_grants ORDER BY id DESC LIMIT 64)
            UNION ALL SELECT id FROM org_peer_cpu_grants INDEXED BY org_peer_cpu_current_permissions
            WHERE expires>:now AND revoked=0) ORDER BY id DESC"""
    for row in db.execute(query,params):
        if actor is not None and not view.manages(actor,row):
            continue
        host = view.hosts.get(row["slot"])
        matching = host and host["revision"]==row["revision"]
        counts = dict.fromkeys(_STATES,0)
        counts.update(db.execute("SELECT state,count(*) FROM org_peer_cpu_jobs WHERE grant_id=? GROUP BY state",
                                 (row["id"],)))
        counts["queued"] += counts.pop("claimed")
        summary = dict(counts, **{k:row[k] for k in ("id","actor","name","slot","revision","expires","used")},
                       state=view.state(row),limit=row["quota"],revoked=row["revoked"],
                       revoker=row["revoker"],reason=row["reason"],
                       available=bool(matching and host["available"]),
                       load100=host["load100"] if matching else None,
                       cores=host["cores"] if matching else None,
                       ram_available_mib=host["ram_available_mib"] if matching else None)
        if summary["state"] in ("active","exhausted"):
            from . import org_peer_cpu_alerts
            if alert := org_peer_cpu_alerts.alert(db,row,view.now):
                summary["alert"] = alert
        result["grants"].append(summary)
        selected[row["id"]] = row
    if selected:
        for job in db.execute("""SELECT * FROM org_peer_cpu_jobs
                WHERE grant_id IN (SELECT value FROM json_each(?)) ORDER BY id DESC LIMIT 64""",
                (encode(list(selected)),)):
            grant = selected[job["grant_id"]]
            data = json.loads(job["request"])["data"]
            result["jobs"].append(dict(_summary(job),actor=grant["actor"],name=grant["name"],
                                       purpose=data["purpose"],program_sha256=job["program_sha256"]))
    return result


def owner(db, now, *, deployment=""):
    view = _View(db,now,deployment)
    return dict(_report(view),enabled=view.enabled,actors=view.actors(),
                hosts=[_public_host(h) for h in view.hosts.values()] if view.enabled else [],
                max_jobs=_JOBS,max_minutes=_MINUTES,**_LIMITS)


def overview(db, actor, now, *, deployment=""):
    """Supervisor summaries carry no program, output, grant token or signing material."""
    return _report(_View(db,now,deployment),identifier(actor))


def _revoke(view, actor, data, signed=None):
    db, now = view.db, view.now
    _shape(data,"id","operation",*(("reason",) if actor else ()))
    grant = _grant(db,_id(data["id"])) if installed(db) else None
    if not grant or actor and not view.manages(actor,grant):
        raise store.Conflict(_CHANGED)
    principal = "manager:"+actor if actor else "owner"
    if prior := _cache(db,principal,data):
        return prior
    if grant["revoked"] or actor and view.state(grant) not in ("active","exhausted"):
        raise store.Conflict("This CPU permission is no longer current.")
    reason = numeric.public(data["reason"],240,"reason") if actor else "Revoked by owner."
    db.execute("UPDATE org_peer_cpu_grants SET revoked=?,revoker=?,reason=? WHERE id=?",
               (now,actor or "owner",reason,grant["id"]))
    expire(db,now)
    signer = org_arrivals._signer(db)
    proof = wire._signed(signer,b"compute-revoke",dict(workspace=wire._public(signer),id=grant["id"],
        actor=grant["actor"],revoker=actor or "owner",reason=reason,revoked=now,
        request_sha256=digest(signed or data)))
    result = dict(id=grant["id"],state="revoked",revoked=now,proof=proof)
    if signed:
        result["request"] = signed
    return _record(db,principal,data,result,signed)


def revoke(db, actor, now, id, operation, reason, deployment=""):
    """A trusted hosted supervisor may withdraw an existing permission, never grant one."""
    return _revoke(_View(db,now,deployment),identifier(actor),
                   dict(action="revoke",id=id,operation=operation,reason=reason))


def decide(db, now, data, *, deployment=""):
    """The same fresh owner decision, returning just its immutable receipt."""
    view = _View(db,now,deployment)
    if data.get("action")=="revoke":
        return _revoke(view,None,data)
    elif data.get("action")=="grant":
        _shape(data,"actor","scope","slot","revision","limit","minutes","operation")
        if prior := _cache(db,"owner",data):
            return prior
        actor = identifier(data["actor"])
        member = view.actor(actor)
        host = view.hosts.get(identifier(data["slot"]))
        limit = store.integer(data["limit"],1,_JOBS,"job count")
        minutes = store.integer(data["minutes"],1,_MINUTES,"minutes")
        if (not deployment or data["scope"]!=member["scope"] or not host or not host["available"]
                or host["revision"]!=_id(data["revision"])):
            raise store.Conflict(_CHANGED)
        _install(db)
        if next(_permissions(view, actor), None):
            raise store.Conflict("Revoke the earlier CPU permission before issuing another.")
        # A stale build or a restored image cannot revive an earlier permission.
        db.execute("""UPDATE org_peer_cpu_grants SET revoked=?,revoker='owner',reason='Permission replaced.'
                   WHERE actor=? AND revoked=0 AND expires>?""",(view.now,actor,view.now))
        expire(db,now)
        ident = db.execute("""INSERT INTO org_peer_cpu_grants(
            actor,name,binding,slot,revision,image,deployment,created,expires,quota)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(actor,member["name"],view.members[actor][1],
            host["slot"],host["revision"],host["image"],deployment,view.now,view.now+60*minutes,limit)).lastrowid
        return _record(db,"owner",data,dict(id=ident))
    else:
        raise ValueError("Choose a CPU permission action.")


def _permissions(view, actor):
    if installed(view.db):
        for row in view.db.execute("""SELECT * FROM org_peer_cpu_grants
                WHERE actor=? AND expires>? AND revoked=0 ORDER BY id DESC""",(actor,view.now)):
            if view.state(row) in ("active","exhausted"):
                yield row


def _status(view, actor):
    result = dict(grants=[],jobs=[])
    for row in _permissions(view,actor):
        result["grants"].append(dict(id=row["id"],grant=_token(row),expires=row["expires"],
            limit=row["quota"],used=row["used"],state=view.state(row),
            available=view.hosts[row["slot"]]["available"]))
        result["jobs"].extend(_summary(job) for job in view.db.execute(
            "SELECT * FROM org_peer_cpu_jobs WHERE grant_id=? ORDER BY id DESC",(row["id"],)))
    return result


def _pull(db, grant, ident):
    job = _job(db, _id(ident))
    if not job or job["grant_id"]!=grant["id"]:
        raise store.Conflict(_CHANGED)
    reply = _verify(db,job,grant)
    if job["state"]=="completed":
        reply["output"] = job["output"]
    return reply


def exchange(db, now, row, data, state, *, signed, deployment=""):
    """Only the signed arrival route supplies the authenticated application and packet."""
    view = _View(db,now,deployment)
    actor = row["member"]
    member = view.members.get(actor)
    if (state!="placed" or not member or member[3]!=row["reference"] or row["sponsor"]
            or row["state"]!="placed"):
        raise store.Conflict(_CHANGED)
    fields, _, _ = org_arrivals._verified(db,signed)
    if (fields["action"]!="compute" or fields["reference"]!=row["reference"]
            or fields["identity"]!=row["identity"] or fields["public_key"]!=row["public_key"]
            or fields["serial"]<=row["serial"] or digest(fields["data"])!=digest(data)):
        raise store.Conflict(_CHANGED)
    action = data.get("action")
    expire(db,now)
    if action=="status":
        _shape(data)
        return _status(view,actor)
    if action=="overview":
        _shape(data)
        return _report(view,actor)
    if action=="inspect":
        _shape(data,"id")
        # Expiry settles jobs, not the current roster or server binding.
        # Reuse this signed request's authority, but read the post-expiry job.
        return _inspect(view,_inspection_job(db,data["id"]),actor)
    if action=="revoke":
        return _revoke(view,actor,data,signed)
    if action not in ("submit","pull"):
        raise ValueError("Choose an available CPU action.")
    grant = next((g for g in _permissions(view,actor) if _token(g)==data.get("grant")),None)
    if not grant:
        raise store.Conflict(_CHANGED)
    if action=="pull":
        _shape(data,"grant","id")
        return _pull(db, grant, data["id"])
    _shape(data,"grant","purpose","program","operation")
    principal = "member:"+row["reference"]
    if prior := _cache(db,principal,data):
        return prior
    if view.state(grant)!="active" or not view.hosts[grant["slot"]]["available"]:
        raise store.Conflict("This CPU permission is exhausted or its server is unavailable.")
    numeric.public(data["purpose"],240,"purpose")
    program = numeric.program(data["program"])
    db.execute("UPDATE org_peer_cpu_grants SET used=used+1 WHERE id=?",(grant["id"],))
    ident = db.execute("""INSERT INTO org_peer_cpu_jobs(grant_id,request,program_sha256,state,created)
        VALUES(?,?,?,'queued',?)""",(grant["id"],encode(signed),_sha(program),view.now)).lastrowid
    _seal(db,ident)
    return _record(db,principal,data,_summary(_job(db,ident)))


def _end(db, ident, now, state, output=""):
    db.execute("UPDATE org_peer_cpu_jobs SET state=?,finished=?,output=? WHERE id=?",
               (state,int(now),output,ident))
    _seal(db,ident)
    return True


def expire(db, now):
    """Abandoned claims never go back to the queue. A possibly sent job is unknown."""
    if not installed(db):
        return
    # Signed status already settles expirations in a write transaction. Upgrade
    # older CPU ledgers here without changing their read-only views or receipts.
    db.execute(_PERMISSIONS_INDEX)
    # Idle sweeps and elapsed deadlines need no current roster or host view.
    view = None
    for job in db.execute("""SELECT * FROM org_peer_cpu_jobs
            WHERE state IN ('queued','claimed') OR (state='running' AND deadline<=?)""",(now,)).fetchall():
        if job["state"]=="running":
            _end(db,job["id"],now,"unknown")
        elif (job["deadline"] and job["deadline"]<=now) or job["created"]<=now-1800:
            _end(db,job["id"],now,"cancelled")
        else:
            if view is None:
                view = _View(db,now)
            if view.state(_grant(db,job["grant_id"])) not in ("active","exhausted"):
                _end(db,job["id"],now,"cancelled")


def busy(db, now, slot, *, exclude=0):
    """Include other worker builds, previous slot revisions and ambiguous dispatches."""
    if org_fleet.installed(db) and db.execute("""SELECT 1 FROM org_compute WHERE device='cpu'
            AND state IN ('running','unknown') AND deadline>?
            AND substr(worker,1,length(?)+1)=?||':' LIMIT 1""",(now,slot,slot)).fetchone():
        return True
    return bool(installed(db) and db.execute("""SELECT 1 FROM org_peer_cpu_jobs j
        JOIN org_peer_cpu_grants g ON g.id=j.grant_id WHERE g.slot=? AND j.id!=?
        AND j.state IN ('claimed','running','unknown') AND j.deadline>? LIMIT 1""",
        (slot,exclude,now)).fetchone())


def claim(db, now, slot, revision, image, *, deployment=""):
    """Reserve a single job for the current idle, job-enabled SSH server."""
    if not installed(db) or not deployment:
        return None
    expire(db,now)
    view = _View(db,now,deployment)
    host = view.hosts.get(slot)
    if (not host or not host["available"] or host["revision"]!=revision or host["image"]!=image
            or busy(db,now,slot)):
        return None
    job = db.execute("""SELECT j.* FROM org_peer_cpu_jobs j JOIN org_peer_cpu_grants g ON g.id=j.grant_id
        WHERE j.state='queued' AND g.slot=? AND g.revision=? AND g.image=? AND g.deployment=?
        ORDER BY j.id LIMIT 1""",(slot,revision,image,deployment)).fetchone()
    if not job:
        return None
    grant = _grant(db,job["grant_id"])
    if job["created"]>now or view.state(grant) not in ("active","exhausted"):
        return None
    data = _verify(db,job,grant)["request"]["data"]
    db.execute("UPDATE org_peer_cpu_jobs SET state='claimed',deadline=? WHERE id=?",
               (int(now)+45,job["id"]))
    _seal(db,job["id"])
    return dict(peer=True,job=job["id"],program=data["program"],image=image)


def _match(db, slot, revision, task):
    if (not installed(db) or type(task) is not dict or set(task)!={"peer","image","job","program"}
            or task["peer"] is not True or type(task["job"]) is not int or type(task["program"]) is not str):
        return None
    job = _job(db,task["job"])
    if not job:
        return None
    grant = _grant(db,job["grant_id"])
    if (grant["slot"]!=slot or grant["revision"]!=revision or grant["image"]!=task["image"]
            or _sha(task["program"])!=job["program_sha256"]):
        return None
    _verify(db,job,grant)
    return job


def eligible(db, now, slot, revision, task, *, deployment=""):
    """Read-only check before starting a connection and again before committing the send."""
    job = _match(db,slot,revision,task)
    if (not deployment or not job or job["state"]!="claimed" or not job["created"]<=now<job["deadline"]
            or job["created"]<=now-1800 or busy(db,now,slot,exclude=job["id"])):
        return False
    view = _View(db,now,deployment)
    grant = _grant(db,job["grant_id"])
    return (view.state(grant) in ("active","exhausted") and view.hosts[slot]["available"])


def preflight(db, now, slot, revision, task, *, deployment=""):
    """One irreversible dispatch marker, committed before the runner receives input."""
    if not eligible(db,now,slot,revision,task,deployment=deployment):
        return False
    db.execute("UPDATE org_peer_cpu_jobs SET state='running',started=?,deadline=? WHERE id=?",
               (int(now),int(now)+150,task["job"]))
    _seal(db,task["job"])
    return True


def cancel(db, now, slot, revision, task):
    job = _match(db,slot,revision,task)
    return bool(job and job["state"]=="claimed" and _end(db,job["id"],now,"cancelled"))


def lost(db, now, slot, revision, task):
    job = _match(db,slot,revision,task)
    return bool(job and job["state"]=="running" and _end(db,job["id"],now,"unknown"))


def finish(db, now, slot, revision, task, output):
    """Keep a paired receipt after revocation. No uncertain task is dispatched again."""
    job = _match(db,slot,revision,task)
    if not job or job["state"]!="running":
        return False
    if now>=job["deadline"]:
        return _end(db,job["id"],now,"unknown")
    if output in ("failed","unavailable"):
        return _end(db,job["id"],now,"failed")
    try:
        result = numeric.output(output)
    except (ValueError,TypeError,RecursionError,OverflowError):
        return _end(db,job["id"],now,"unknown")
    return _end(db,job["id"],now,"completed",result)
