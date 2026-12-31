"""Small agent-facing inventory. No network addresses, hostnames or private credentials."""

import json

from . import org_store as store


_OVERDUE = "Capacity report overdue"


def installed(db):
    return db.table_exists("org_servers")


def install(db):
    db.execute("""CREATE TABLE org_compute_hosts(slot TEXT PRIMARY KEY, revision BIGINT, seen BIGINT)""")
    db.execute("""CREATE TABLE org_servers(
        slot TEXT PRIMARY KEY, revision BIGINT, label TEXT, created BIGINT, seen BIGINT DEFAULT 0,
        service TEXT DEFAULT '', metrics TEXT DEFAULT '{}', issue TEXT DEFAULT '', since BIGINT DEFAULT 0,
        job_mode INTEGER DEFAULT 0, attempted BIGINT NOT NULL DEFAULT 0)""")
    # Retain the revision after removal so late probes cannot reopen a slot.
    db.execute("""CREATE TABLE org_server_observations(
        slot TEXT PRIMARY KEY, revision BIGINT NOT NULL, generation BIGINT NOT NULL DEFAULT 0,
        checked BIGINT NOT NULL DEFAULT 0, removed INTEGER NOT NULL DEFAULT 0,
        sampled BIGINT NOT NULL DEFAULT 0)""")


def begin_probe(db, slot, revision):
    """Order worker and on-demand checks before either leaves the workspace."""
    row = db.execute("""INSERT INTO org_server_observations(slot,revision,generation) VALUES(%s,%s,1)
        ON CONFLICT(slot) DO UPDATE SET generation=org_server_observations.generation+1
        WHERE org_server_observations.revision=excluded.revision AND org_server_observations.removed=0 RETURNING generation""",(slot,revision)).fetchone()
    return row[0] if row else None


def current_probe(db, slot, revision, probe):
    return db.execute("""SELECT 1 FROM org_server_observations
        WHERE slot=%s AND revision=%s AND generation=%s AND removed=0""",(slot,revision,probe)).fetchone()


def configure(db, slot, revision, label, now):
    if not db.execute("""INSERT INTO org_server_observations(slot,revision,checked,removed) VALUES(%s,%s,%s,%s)
        ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,generation=org_server_observations.generation+1,
            checked=excluded.checked,removed=excluded.removed
        WHERE org_server_observations.revision<excluded.revision OR (org_server_observations.revision=excluded.revision AND org_server_observations.removed=0 AND org_server_observations.checked<=excluded.checked)
        """,(slot,revision,now,int(not label))).rowcount:
        return
    db.execute("DELETE FROM org_compute_hosts WHERE slot=%s",(slot,))
    db.execute("DELETE FROM org_servers WHERE slot=%s",(slot,))
    if label:
        db.execute("INSERT INTO org_servers(slot,revision,label,created) VALUES(%s,%s,%s,%s)",
                   (slot,revision,label,now))


def _reading(metrics, service, previous):
    """Keep one incident, clearing each condition only on a matching reading."""
    prior = set(previous.split(", "))
    faults = []
    if service and service != "active":
        faults.append("Monitored service " + service)
    total, free = metrics.get("disk_total_mib"), metrics.get("disk_free_mib")
    memory = metrics.get("ram_available_mib")
    cores, load = metrics.get("cores"), metrics.get("load100")
    for label, unhealthy in (
        ("Low free disk", (free * 10 <= total or free < 4096) if total and free is not None else None),
        ("Low available memory", memory < 1024 if memory is not None else None),
        ("Sustained CPU load", load >= 100 * cores if cores and load is not None else None),
    ):
        if unhealthy or (unhealthy is None and label in prior):
            faults.append(label)
    return ", ".join(faults)


def sample(db, slot, revision, label, now, metrics, *, service="", offer=False, jobs=False, probe=None):
    if probe is not None and not current_probe(db,slot,revision,probe):
        return False
    order = db.execute("SELECT * FROM org_server_observations WHERE slot=%s",(slot,)).fetchone()
    if order and (revision < order["revision"] or
                  (revision == order["revision"] and (order["removed"] or now < order["checked"]))):
        return False
    row = db.execute("SELECT * FROM org_servers WHERE slot=%s",(slot,)).fetchone()
    if not row or revision!=row["revision"]:
        configure(db, slot, revision, label, now)
        row=None
    elif row["service"] and not service:
        # A capacity-only sample cannot verify an already monitored service.
        service = "unknown"
    # Track when the accepted reading began, separately from the latest
    # check in flight. Several checks can share the same second.
    db.execute("""UPDATE org_server_observations SET generation=generation+1,checked=%s,
                  sampled=coalesce(%s,generation+1) WHERE slot=%s""",(now,probe,slot))
    previous = row["issue"] if row else ""
    reading = _reading(metrics,service,previous)
    since = (row["since"] if previous else now) if reading else 0
    db.execute("""UPDATE org_servers SET seen=%s,metrics=%s,service=%s,job_mode=%s,issue=%s,since=%s
                  WHERE slot=%s""",(now,store.compact(metrics),service,int(jobs or offer),reading,since,slot))
    db.execute("DELETE FROM org_compute_hosts WHERE slot=%s",(slot,))
    if offer and not reading:
        db.execute("INSERT INTO org_compute_hosts VALUES(%s,%s,%s)",(slot,revision,now))
    from . import org_peer_cpu_alerts
    org_peer_cpu_alerts.observe(db,slot,revision,now,metrics)
    return True


def _missing(row,now):
    stamp = row["seen"] or row["created"]
    return stamp <= now-90 or stamp>now


def watch(db, now):
    """Reject readings older than the last check. Inventory computes freshness at read time."""
    if installed(db):
        db.execute("UPDATE org_server_observations SET checked=%s WHERE removed=0 AND checked<%s",(now,now))


def inventory(db,now,*,revisions=None):
    if not installed(db):
        return []
    result=[]
    for row in db.execute("""SELECT s.*,h.seen AS offered FROM org_servers s
                LEFT JOIN org_compute_hosts h ON h.slot=s.slot AND h.revision=s.revision
                ORDER BY s.label,s.slot"""):
        # A connection may have been replaced after reading owner metadata.
        if revisions is not None and revisions.get(row["slot"])!=row["revision"]:
            continue
        recent=bool(row["seen"] and now-90 < row["seen"] <= now)
        info=dict(label=row["label"],slot=row["slot"],recent=recent,
                  available=bool(recent and row["offered"] and now-90 < row["offered"] <= now),
                  issue=_OVERDUE if _missing(row,now) else row["issue"])
        if row["issue"] and row["issue"] != _OVERDUE:
            info["unhealthy_since"] = row["since"]
            if not recent:
                info["last_problem"] = row["issue"]
        if recent:
            if row["service"]:
                info["service"]=row["service"]
            info.update(json.loads(row["metrics"]))
        result.append(info)
    return result
