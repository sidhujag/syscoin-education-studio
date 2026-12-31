"""Server enrollment and scheduled capacity checks for the hosted worker."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
import secrets
import time

from psycopg.types.json import Jsonb

from . import cloud_machine, cloud_resources as vault, org_fleet, cloud_service_authority as authority, org_store
from .cloud_vault import Conflict, VaultError


def server(slot):
    return isinstance(slot,str) and bool(re.fullmatch(r"server-[0-9a-f]{16}",slot))


def new_slot(pg,path):
    # The resource lock also serializes new SSH/reporter enrollment. A
    # revoked server's fleet observation retains its exact lifetime identity.
    with org_store.database(path) as db:
        while True:
            slot="server-"+secrets.token_hex(8)
            if (not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s",(slot,)).fetchone()
                and not db.execute("SELECT 1 FROM org_server_observations WHERE slot=%s",(slot,)).fetchone()):
                return slot


def profile(slot,value):
    if len(value) in (0,32):
        return {"label":slot.title(), "pairing":value.hex()}
    try:
        info=json.loads(value)
        if isinstance(info,dict) and info.get("label") and ("private" in info or "pairing" in info):
            return info
    except (ValueError,TypeError):
        pass
    raise VaultError(vault._INVALID)


def verifier(slot,value):
    return bytes.fromhex(profile(slot,value).get("pairing",""))


def label(value):
    if not isinstance(value,str) or not re.fullmatch(r"[\w][\w +·()/-]{0,46}",value.strip()):
        raise ValueError("Use 1–47 characters starting with a letter, number or underscore. Use letters, numbers, underscores, spaces or + · ( ) / -. Example: Shared build server.")
    return value.strip()


def metadata(slot,value):
    info=profile(slot,value)
    if "private" in info:
        return dict(label=info["label"],mode="ssh",host=info["host"],username=info["username"],
                    unit=info["unit"],fingerprint=info["fingerprint"],jobs=info["jobs"])
    return dict(label=info["label"],mode="reporter" if value else "")


def _select(pg, cipher, slot, revision):
    row=vault._locked(pg,slot)
    if row[1]!=revision:
        raise Conflict("The server changed. Refresh before trying again.")
    return profile(slot,vault._open(cipher,row))


def _check_unique(pg,cipher,slot,info):
    count=0
    for row in pg.execute("SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources"):
        if not server(row[0]) or row[0]==slot:
            continue
        prior=profile(row[0],vault._open(cipher,row))
        if prior["label"].casefold()==info["label"].casefold():
            raise Conflict("Give this server a distinct label.")
        if info.get("host") and prior.get("host")==info["host"]:
            raise Conflict("That address is already connected. Edit the existing server.")
        count+=1
    if count>=32:
        raise Conflict("All 32 server slots are occupied.")


# Typed observations remain stable when the owner-facing wording changes.
_CPU_ISSUES={
    "image_unconfirmed":"Docker access or local python:3.12-slim image unconfirmed",
    "image_verification_unavailable":"Image unavailable for verification",
    "capacity_insufficient":"Insufficient spare capacity",
    "capacity_unreported":"Available memory or CPU load was not reported",
}


def _sample(db, slot, rev, info, now, result, *, probe=None):
    metrics, status, image, *diagnostic = result
    if info["jobs"] and not image:
        code=diagnostic[0] if diagnostic else "image_unconfirmed"
        if not isinstance(code,str) or code not in cloud_machine.IMAGE_ISSUES and code!="image_verification_unavailable":
            code="image_unconfirmed"
        reason=cloud_machine.IMAGE_ISSUES.get(code) or _CPU_ISSUES[code]
        metrics=dict(metrics,cpu_reason_code=code,cpu_reason=reason)
    elif info["jobs"] and not cloud_machine.idle(metrics):
        code="capacity_insufficient" if {"ram_available_mib","load100"}<=metrics.keys() else "capacity_unreported"
        metrics=dict(metrics,cpu_reason_code=code,cpu_reason=_CPU_ISSUES[code])
    offer=bool(info["jobs"] and image and cloud_machine.idle(metrics))
    accepted=org_fleet.sample(db,slot,rev,info["label"],now,metrics,service=status,
                              jobs=info["jobs"],offer=offer,probe=probe)
    if accepted and offer:
        # Only a paired SSH observation pins a local image. A reporting-only
        # host can still serve ordinary work but can't advertise a peer slot.
        from . import org_peer_compute
        org_peer_compute.offer(db,slot,rev,now,image)
    return accepted


def edit(service, data, *, authorize=None, authorize_commit=None):
    from . import cloud_ssh
    slot,action,rev=(data.get(k) for k in ("slot","action","revision"))
    expected={"slot","action","revision"}
    new=slot=="new"
    if (type(rev) is not int or rev<0 or (new and rev!=0) or
            (not new and not server(slot)) or action not in ("identify","connect","update")):
        raise ValueError("Choose a server and current revision.")
    fields={"identify":{"host"},"connect":{"host","username","label","unit","jobs",
            "host_key","fingerprint","key","passphrase"},"update":{"label","unit","jobs"}}
    if set(data)!=expected | fields[action] or new and action=="update":
        raise ValueError("Check the server details.")
    with vault._database(service) as (pg,cipher):
        vault._authorize(authorize)
        prev={} if new else _select(pg,cipher,slot,rev)
    if action=="identify":
        vault._authorize(authorize)
        result=cloud_ssh.identity(data["host"])
        vault._authorize(authorize)
        return result
    name=label(data["label"])
    if action=="connect":
        info=cloud_ssh.profile(data)
    else:
        if "private" not in prev:
            raise ValueError("Choose a connected SSH server.")
        cloud_ssh.validate_options(prev["username"],data["unit"],data["jobs"])
        info={**prev,"unit":data["unit"],"jobs":data["jobs"]}
    info["label"]=name
    # No database lock during SSH. A replaced login cannot commit stale state.
    vault._authorize(authorize)
    result=cloud_ssh.call(info)
    with vault._database(service) as (pg,cipher):
        vault._authorize(authorize)
        if new:
            slot=new_slot(pg,service.swarm.db_path)
        else:
            _select(pg,cipher,slot,rev)
        _check_unique(pg,cipher,slot,info)
        now=int(time.time())
        nonce,sealed=vault._seal(cipher,slot,rev+1,now,org_store.compact(info).encode())
        pg.execute("""INSERT INTO studio_resources
                 (slot,revision,updated_at,nonce,sealed,last_seen,hostname,metrics)
            VALUES(%s,%s,%s,%s,%s,clock_timestamp(),'',%s)
            ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision, updated_at=excluded.updated_at,
            nonce=excluded.nonce,sealed=excluded.sealed,hostname='',last_seen=excluded.last_seen,
            metrics=excluded.metrics""",(slot,rev+1,now,nonce,sealed,Jsonb(result[0])))
        with org_store.database(service.swarm.db_path,write=True) as db:
            org_fleet.configure(db,slot,rev+1,name,now)
            _sample(db,slot,rev+1,info,now,result)
        response={**vault._report(service,pg,cipher),"selected":slot}
        vault._authorize(authorize)
        if authorize_commit is not None and not authorize_commit(pg):
            raise PermissionError("Confirm your current owner session.")
        return response


def install(db):
    db.execute("""CREATE TABLE org_cpu_preparations(
        slot TEXT PRIMARY KEY, started BIGINT NOT NULL)""")


def can_prepare(db, entry, item, now):
    """A current SSH observation must identify the missing image specifically."""
    if (entry.get("mode")!="ssh" or not entry.get("online") or entry.get("jobs") is not True
            or not item["recent"] or item["available"] or item["issue"]
            or item.get("cpu_reason_code")!="image_missing"
            or not cloud_machine.can_prepare(item,item.get("service",""))):
        return False
    if db.table_exists("org_cpu_preparations"):
        # Longer than both the request deadline and the 90s observation window.
        # No retry on lost acknowledgements or during a slow transfer.
        return not db.execute("SELECT 1 FROM org_cpu_preparations WHERE slot=%s AND started>%s",
                              (item["slot"],now-150)).fetchone()
    return True


def prepare(service,data,*,authorize=None):
    """Reserve one owner-confirmed download, never a job or a standing grant."""
    from . import cloud_ssh
    slot,rev,observed=(data.get(k) for k in ("slot","revision","observed"))
    if (set(data)!={"slot","action","revision","confirm","observed"} or data["confirm"] is not True
            or data["action"]!="prepare_cpu" or not server(slot) or type(rev) is not int
            or rev<1 or type(observed) is not int):
        raise ValueError("Confirm CPU setup for a current server.")
    swarm=service.swarm
    with vault._database(service) as (pg,cipher):
        vault._authorize(authorize)
        info=_select(pg,cipher,slot,rev)
        if "private" not in info or info.get("jobs") is not True:
            raise Conflict("Choose a connected SSH server sharing spare CPU.")
        if not pg.execute("""SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s
                AND floor(extract(epoch FROM last_seen))::bigint=%s
                AND last_seen > statement_timestamp()-interval '90 seconds'
                AND last_seen <= statement_timestamp()""",(slot,rev,observed)).fetchone():
            raise Conflict("The server reading changed. Refresh before preparing CPU jobs.")
        entry=dict(mode="ssh",online=True,jobs=True)
        with org_store.database(swarm.db_path,write=True) as db:
            now=int(time.time())
            item=next(iter(org_fleet.inventory(db,now,revisions={slot:rev})),None)
            if not item or not can_prepare(db,entry,item,now):
                raise Conflict("CPU setup is unavailable. Check the latest server reading.")
            probe=org_fleet.begin_probe(db,slot,rev)
            if probe is None:
                raise Conflict("Server settings changed. Refresh and review the server.")
            db.execute("INSERT INTO org_cpu_preparations VALUES(%s,%s) ON CONFLICT(slot) DO UPDATE SET started=excluded.started",(slot,now))
        vault._authorize(authorize)
    sent=False
    refusal=None

    def abandon(error):
        # No dispatch took place. Clear only our still-current reservation;
        # any intervening probe/replacement keeps the ordinary bounded cooldown.
        with vault._database(service):
            with org_store.database(swarm.db_path,write=True) as db:
                if org_fleet.current_probe(db,slot,rev,probe):
                    db.execute("DELETE FROM org_cpu_preparations WHERE slot=%s AND started=%s",(slot,now))
        raise error

    def before_send():
        nonlocal sent, refusal
        if sent or refusal is not None:
            return False
        try:
            # Match pairing's lock order. Recheck after SSH setup, before
            # the first preparation byte, without holding locks over I/O.
            with vault._database(service,reporter=True) as (pg,cipher):
                vault._authorize(authorize)
                if _select(pg,cipher,slot,rev)!=info:
                    raise Conflict("The server changed. Refresh before trying again.")
                with org_store.database(swarm.db_path,write=True) as db:
                    if (not org_fleet.current_probe(db,slot,rev,probe) or
                            not db.execute("SELECT 1 FROM org_cpu_preparations WHERE slot=%s AND started=%s",
                                           (slot,now)).fetchone()):
                        raise Conflict("The server reading changed. Refresh before preparing CPU jobs.")
                    vault._authorize(authorize)
            sent=True
            return True
        except (Conflict,VaultError,PermissionError) as error:
            refusal=error
            return False

    # Neither a workspace lock nor a connection to Postgres spans either call.
    if authorize is not None and not authorize():
        abandon(PermissionError("Confirm your current owner session."))
    try:
        result=cloud_ssh.prepare(info,before_send=before_send)
    except (ValueError,OSError):
        result=None
    if refusal is not None:
        abandon(refusal)
    for attempt in range(2):
        state="unconfirmed"
        recheck=False
        with vault._database(service) as (pg,cipher):
            try:
                _select(pg,cipher,slot,rev)
            except (Conflict,VaultError):
                # Never pass a receipt or capacity to a replacement server.
                return {"selected":slot,"preparation":state}
            with org_store.database(swarm.db_path,write=True) as db:
                if result and _record(pg,db,slot,rev,info,int(time.time()),result,probe):
                    state=_preparation_state(result,check_only=bool(attempt))
                else:
                    # A monitor may have observed the host during the transfer.
                    # Neither overlapping sample establishes current capacity.
                    probe=_withhold(db,slot,rev)
                    recheck=bool(result and not attempt and probe is not None)
            if authorize is not None and not authorize():
                # Settle the original attempt, not a new health probe or
                # current inventory read under a withdrawn browser session.
                return {"selected":slot,"preparation":state}
            if not recheck:
                report=vault._report(service,pg,cipher)
                if authorize is not None and not authorize():
                    return {"selected":slot,"preparation":state}
                return {**report,"selected":slot,"preparation":state}
        if authorize is not None and not authorize():
            return {"selected":slot,"preparation":"unconfirmed"}
        try:
            result=cloud_ssh.call(info,timeout=8)
        except (ValueError,OSError):
            result=None


def _withhold(db,slot,revision):
    # Fence checks still in flight before withdrawing the last offer. Only a
    # new reading can restore it. The caller may perform one such reading.
    probe=org_fleet.begin_probe(db,slot,revision)
    db.execute("DELETE FROM org_compute_hosts WHERE slot=%s AND revision=%s",(slot,revision))
    return probe


def _preparation_state(result,*,check_only):
    if result[2]:
        return "ready"
    if check_only or (len(result)>4 and result[4]):
        return ("failed" if len(result)>3 and result[3]=="image_missing"
                else "unconfirmed")
    return "failed" if cloud_machine.can_prepare(result[0],result[1]) else "busy"


def _record(pg,db,slot,revision,info,now,result,probe):
    if not _sample(db,slot,revision,info,now,result,probe=probe):
        return False
    pg.execute("""UPDATE studio_resources SET last_seen=clock_timestamp(),metrics=%s
                 WHERE slot=%s AND revision=%s""",(Jsonb(result[0]),slot,revision))
    return True


def _probe(service, slot, revision, info, *, monitor_only=False):
    from . import cloud_ssh
    swarm=service.swarm
    if swarm.org_shutdown.is_set():
        return
    with org_store.database(swarm.db_path,write=True) as db:
        if authority.shutdown(swarm):
            return
        probe=org_fleet.begin_probe(db,slot,revision)
    if probe is None:
        return
    try:
        result=cloud_ssh.call(info,timeout=8) if monitor_only else cloud_ssh.call(info)
    except ValueError:
        # The last good timestamp ages normally. Withdraw the CPU offer immediately.
        with org_store.database(swarm.db_path,write=True) as db:
            if (not authority.shutdown(swarm)
                    and org_fleet.current_probe(db,slot,revision,probe)):
                db.execute("DELETE FROM org_compute_hosts WHERE slot=%s AND revision=%s",(slot,revision))
        return
    with vault._database(service,reporter=True) as (pg,cipher):
        # Match the settings writer's lock order. Only a current observation
        # may refresh the inventory, change availability or claim work.
        if not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s FOR UPDATE",
                          (slot,revision)).fetchone():
            return
        with org_store.database(swarm.db_path,write=True) as db:
            now=int(time.time())
            if authority.shutdown(swarm):
                return
            if not _record(pg,db,slot,revision,info,now,result,probe):
                return
            if monitor_only:
                return True
            if not info["jobs"] or swarm.org_shutdown.is_set():
                return
            if not db.execute("SELECT 1 FROM org_compute_hosts WHERE slot=%s AND revision=%s",(slot,revision)).fetchone():
                return
            from . import org_peer_compute
            peers=org_peer_compute.installed(db)
            if peers and org_peer_compute.busy(db,now,slot):
                return
            if peers:
                task=org_peer_compute.claim(db,now,slot,revision,result[2],
                                            deployment=getattr(swarm,"org_deployment",""))
                if task:
                    return slot,revision,info,task


def _execute_peer(service,slot,revision,info,task):
    from . import cloud_ssh, org_peer_compute as jobs
    swarm=service.swarm
    sent=False

    def allowed(check,job,*,write=False):
        # Same lock order as pairing. Release both locks before any SSH I/O.
        with vault._database(service,reporter=True) as (pg,_):
            if not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s FOR UPDATE",
                              (slot,revision)).fetchone():
                return False
            with org_store.database(swarm.db_path,write=write) as db:
                return (info.get("jobs") is True and not swarm.org_shutdown.is_set()
                        and check(db,int(time.time()),slot,revision,job,
                                  deployment=getattr(swarm,"org_deployment","")))

    def before_send(program,image):
        nonlocal sent
        if sent:
            return False
        sent=allowed(jobs.preflight,{**task,"program":program,"image":image},write=True)
        return sent

    output=None
    try:
        if allowed(jobs.eligible,task):
            output=cloud_ssh.call(info,dict(program=task["program"],image=task["image"]),
                                  before_send=before_send)
    except (ValueError,OSError):
        pass
    # Reconcile the original claim even after a stop or revision change.
    # A lost reply never permits a second dispatch.
    with org_store.database(swarm.db_path,write=True) as db:
        now=int(time.time())
        if not sent:
            jobs.cancel(db,now,slot,revision,task)
        elif output is None:
            jobs.lost(db,now,slot,revision,task)
        else:
            if output=="unavailable":
                _withhold(db,slot,revision)
                output="failed"
            jobs.finish(db,now,slot,revision,task,output)


def _execute(service, slot, revision, info, task):
    # Never execute an old centrally assigned batch. Only a verified
    # independent peer claim can start new server work.
    if task.get("peer") is True:
        return _execute_peer(service,slot,revision,info,task)


def _configs(service):
    try:
        with vault._database(service,reporter=True) as (pg,cipher):
            rows=pg.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
                   WHERE slot LIKE 'server-%'
                   ORDER BY last_seen ASC NULLS FIRST,slot""").fetchall()
            configs=[]
            for row in rows:
                info=profile(row[0],vault._open(cipher,row))
                if "private" in info:
                    configs.append((row[0],row[1],info))
            return configs
    except PermissionError:
        return []


def refresh(service):
    """One bounded monitoring pass. No job claim, runner, arbitrary command or host input."""
    configs=_configs(service)
    batch=configs[:8]
    if len(configs)>8:
        # Failed hosts must take their turn too. Never use an attempted check
        # as a successful heartbeat, and never hold the writer across SSH.
        with org_store.database(service.swarm.db_path,write=True) as db:
            last={(slot,rev):stamp for slot,rev,stamp in db.execute(
                "SELECT slot,revision,greatest(attempted,seen) FROM org_servers")}
            batch=sorted(configs,key=lambda row:last.get(row[:2],0))[:8]
            now=int(time.time())
            db.executemany("UPDATE org_servers SET attempted=%s WHERE slot=%s AND revision=%s",
                           [(now,slot,rev) for slot,rev,_ in batch])
    with ThreadPoolExecutor(max_workers=8) as probes:
        samples=list(probes.map(lambda cfg:_probe(service,*cfg,monitor_only=True),batch))
    return dict(checked=len(batch),refreshed=samples.count(True),remaining=len(configs)-len(batch))


def tick(service, runners):
    """Sample registered servers in parallel. Long batches never block monitoring."""
    if authority.shutdown(service.swarm):
        return
    configs=_configs(service)
    if configs:
        with ThreadPoolExecutor(max_workers=8) as probes:
            for task in probes.map(lambda cfg:_probe(service,*cfg),configs):
                if task:
                    runners.submit(_execute,service,*task)
    with org_store.database(service.swarm.db_path) as db:
        if not org_fleet.installed(db):
            return
    with org_store.database(service.swarm.db_path,write=True) as db:
        if not authority.shutdown(service.swarm):
            from . import org_peer_compute
            now=int(time.time())
            org_fleet.watch(db,now)
            if org_peer_compute.installed(db):
                org_peer_compute.expire(db,now)
