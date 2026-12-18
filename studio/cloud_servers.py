"""Server enrollment and scheduled capacity checks for the hosted worker."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
import secrets
import time

from psycopg.types.json import Jsonb

from . import cloud_machine, cloud_resources as vault, org_compute, org_fleet, org_runtime, org_store
from .cloud_vault import Conflict, VaultError


def server(slot):
    return isinstance(slot,str) and (slot in vault.SERVERS or bool(re.fullmatch(r"server-[0-9a-f]{16}",slot)))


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
        raise ValueError("Use a short server label like Testnet RPC or General.")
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


def _sample(db, slot, rev, info, now, result, *, probe=None):
    metrics, status, image, *diagnostic = result
    if info["jobs"] and not image:
        reason = diagnostic[0] if diagnostic else "Docker access or local python:3.12-slim image unconfirmed"
        metrics=dict(metrics,cpu_reason=reason)
    elif info["jobs"] and not cloud_machine.idle(metrics):
        reason=("Insufficient spare capacity" if {"ram_available_mib","load100"}<=metrics.keys()
                else "Available memory or CPU load was not reported")
        metrics=dict(metrics,cpu_reason=reason)
    return org_fleet.sample(db,slot,rev,info["label"],now,metrics,service=status,jobs=info["jobs"],
                            offer=bool(info["jobs"] and image and cloud_machine.idle(metrics)),probe=probe)


def edit(service, data):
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
        prev={} if new else _select(pg,cipher,slot,rev)
    if action=="identify":
        return cloud_ssh.identity(data["host"])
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
    result=cloud_ssh.call(info)
    with vault._database(service) as (pg,cipher):
        if new:
            slot="server-"+secrets.token_hex(8)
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
        return {**vault._report(service,pg,cipher),"selected":slot}


def _probe(service, slot, revision, info, *, monitor_only=False):
    from . import cloud_ssh
    swarm=service.swarm
    if swarm.org_shutdown.is_set():
        return
    with org_store.database(swarm.db_path,write=True) as db:
        if not monitor_only and not org_runtime.maintenance_allowed(db,swarm):
            return
        probe=org_fleet.begin_probe(db,slot,revision)
    if probe is None:
        return
    try:
        result=cloud_ssh.call(info,timeout=8) if monitor_only else cloud_ssh.call(info)
    except ValueError:
        # The last good timestamp ages normally. Withdraw the CPU offer immediately.
        with org_store.database(swarm.db_path,write=True) as db:
            if ((monitor_only or org_runtime.maintenance_allowed(db,swarm))
                    and org_fleet.current_probe(db,slot,revision,probe)):
                db.execute("DELETE FROM org_compute_hosts WHERE slot=? AND revision=?",(slot,revision))
        return
    with vault._database(service,reporter=True) as (pg,cipher):
        # Match the settings writer's lock order. Only a current observation
        # may refresh the inventory, change availability or claim work.
        if not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s FOR UPDATE",
                          (slot,revision)).fetchone():
            return
        with org_store.database(swarm.db_path,write=True) as db:
            now=int(time.time())
            if not monitor_only and not org_runtime.maintenance_allowed(db,swarm):
                return
            if not _sample(db,slot,revision,info,now,result,probe=probe):
                return
            pg.execute("""UPDATE studio_resources SET last_seen=clock_timestamp(),metrics=%s
                         WHERE slot=%s AND revision=%s""",(Jsonb(result[0]),slot,revision))
            if monitor_only:
                return True
            if not info["jobs"] or swarm.org_shutdown.is_set() or not org_runtime.api_authorized(db,swarm):
                return
            if not db.execute("SELECT 1 FROM org_compute_hosts WHERE slot=? AND revision=?",(slot,revision)).fetchone():
                return
            worker=f"{slot}:{revision}"
            task=org_compute.exchange(db,now,worker,"cpu",{},image=result[2])
            if "job" not in task:
                return
    return slot, revision, info, {**task,"image":result[2]}


def _execute(service, slot, revision, info, task):
    from . import cloud_ssh
    swarm=service.swarm
    with vault._database(service,reporter=True) as (pg,_):
        if not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s",
                          (slot,revision)).fetchone():
            return
        with org_store.database(swarm.db_path) as db:
            if (swarm.org_shutdown.is_set() or not org_runtime.api_authorized(db,swarm)
                    or not db.execute("""SELECT 1 FROM org_compute j,org_control c WHERE j.id=? AND
                        j.epoch=c.epoch AND j.state='running' AND j.deadline>?""",
                        (task["job"],int(time.time()))).fetchone()):
                return
    try:
        output=cloud_ssh.call(info,task)
        with vault._database(service,reporter=True) as (pg,_):
            if not pg.execute("SELECT 1 FROM studio_resources WHERE slot=%s AND revision=%s FOR UPDATE",
                              (slot,revision)).fetchone():
                return
            with org_store.database(swarm.db_path,write=True) as db:
                org_compute.exchange(db,int(time.time()),f"{slot}:{revision}","cpu",
                                     dict(job=task["job"],output=output))
    except ValueError:
        # No second execution after an uncertain handoff. The job deadline
        # converts an absent or malformed receipt to unknown.
        return


def _configs(service):
    try:
        with vault._database(service,reporter=True) as (pg,cipher):
            rows=pg.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
                   WHERE slot=ANY(%s) OR slot LIKE 'server-%%'
                   ORDER BY last_seen ASC NULLS FIRST,slot""",(list(vault.SERVERS),)).fetchall()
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
            org_fleet.install(db)
            if not db.execute("SELECT 1 FROM pragma_table_info('org_servers') WHERE name='attempted'").fetchone():
                db.execute("ALTER TABLE org_servers ADD COLUMN attempted INTEGER NOT NULL DEFAULT 0")
            last={(slot,rev):stamp for slot,rev,stamp in db.execute(
                "SELECT slot,revision,max(attempted,seen) FROM org_servers")}
            batch=sorted(configs,key=lambda row:last.get(row[:2],0))[:8]
            now=int(time.time())
            db.executemany("UPDATE org_servers SET attempted=? WHERE slot=? AND revision=?",
                           [(now,slot,rev) for slot,rev,_ in batch])
    with ThreadPoolExecutor(max_workers=8) as probes:
        samples=list(probes.map(lambda cfg:_probe(service,*cfg,monitor_only=True),batch))
    return dict(checked=len(batch),refreshed=samples.count(True),remaining=len(configs)-len(batch))


def tick(service, runners):
    """Sample registered servers in parallel. Long batches never block monitoring."""
    with org_store.database(service.swarm.db_path) as db:
        if not org_runtime.maintenance_allowed(db,service.swarm):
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
        if org_runtime.maintenance_allowed(db,service.swarm):
            org_fleet.watch(db,int(time.time()))
