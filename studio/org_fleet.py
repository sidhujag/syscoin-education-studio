"""Small agent-facing inventory. No network addresses, hostnames or private credentials."""
import json

from . import org_compute, org_store as store


_OVERDUE = "Capacity report overdue"


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_servers'").fetchone()


def install(db):
    org_compute.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_servers(
        slot TEXT PRIMARY KEY, revision INTEGER, label TEXT, created INTEGER, seen INTEGER DEFAULT 0,
        service TEXT DEFAULT '', metrics TEXT DEFAULT '{}', issue TEXT DEFAULT '', since INTEGER DEFAULT 0,
        notice INTEGER DEFAULT 0, job_mode INTEGER DEFAULT 0, missing_notice INTEGER DEFAULT 0)""")
    if not db.execute("SELECT 1 FROM pragma_table_info('org_servers') WHERE name='missing_notice'").fetchone():
        db.execute("ALTER TABLE org_servers ADD COLUMN missing_notice INTEGER DEFAULT 0")
        # The previous format overwrote health with the delivery gap. Preserve
        # its existing notification and recover the last measured symptom.
        for row in db.execute("SELECT * FROM org_servers WHERE issue=?", (_OVERDUE,)).fetchall():
            issue = _reading(json.loads(row["metrics"]),row["service"],"")
            db.execute("""UPDATE org_servers SET missing_notice=notice, notice=0, issue=?, since=?
                          WHERE slot=?""", (issue, row["seen"] if issue else 0, row["slot"]))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_server_observations'").fetchone():
        # Keep the last revision even after removal. A late probe cannot
        # recreate a disconnected slot or close a newer incident.
        db.execute("""CREATE TABLE org_server_observations(
            slot TEXT PRIMARY KEY, revision INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
            checked INTEGER NOT NULL DEFAULT 0, removed INTEGER NOT NULL DEFAULT 0,
            sampled INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""INSERT INTO org_server_observations(slot,revision,checked)
            SELECT s.slot,s.revision,max(s.created,s.seen,coalesce(n.created_at,0),coalesce(g.created_at,0))
            FROM org_servers s LEFT JOIN org_events n ON s.notice=n.id
                               LEFT JOIN org_events g ON s.missing_notice=g.id""")
    elif not db.execute("SELECT 1 FROM pragma_table_info('org_server_observations') WHERE name='sampled'").fetchone():
        db.execute("ALTER TABLE org_server_observations ADD COLUMN sampled INTEGER NOT NULL DEFAULT 0")


def begin_probe(db, slot, revision):
    """Order worker and on-demand checks before either leaves the workspace."""
    install(db)
    row = db.execute("""INSERT INTO org_server_observations(slot,revision,generation) VALUES(?,?,1)
        ON CONFLICT(slot) DO UPDATE SET generation=generation+1
        WHERE revision=excluded.revision AND NOT removed RETURNING generation""",(slot,revision)).fetchone()
    return row[0] if row else None


def current_probe(db, slot, revision, probe):
    return db.execute("""SELECT 1 FROM org_server_observations
        WHERE slot=? AND revision=? AND generation=? AND NOT removed""",(slot,revision,probe)).fetchone()


def _clear(db, notice, now):
    if notice:
        db.execute("""UPDATE org_events SET unread=0, resolved_at=?
                      WHERE id=? AND kind='infrastructure'""",(now,notice))


def configure(db, slot, revision, label, now):
    install(db)
    if not db.execute("""INSERT INTO org_server_observations(slot,revision,checked,removed) VALUES(?,?,?,?)
        ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,generation=generation+1,
            checked=excluded.checked,removed=excluded.removed
        WHERE revision<excluded.revision OR (revision=excluded.revision AND NOT removed AND checked<=excluded.checked)
        """,(slot,revision,now,int(not label))).rowcount:
        return
    prior = db.execute("SELECT notice,missing_notice FROM org_servers WHERE slot=?",(slot,)).fetchone()
    if prior:
        for notice in prior:
            _clear(db,notice,now)
    db.execute("DELETE FROM org_compute_hosts WHERE slot=?",(slot,))
    db.execute("DELETE FROM org_servers WHERE slot=?",(slot,))
    if label:
        db.execute("INSERT INTO org_servers(slot,revision,label,created) VALUES(?,?,?,?)",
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
    install(db)
    if probe is not None and not current_probe(db,slot,revision,probe):
        return False
    order = db.execute("SELECT * FROM org_server_observations WHERE slot=?",(slot,)).fetchone()
    if order and (revision < order["revision"] or
                  (revision == order["revision"] and (order["removed"] or now < order["checked"]))):
        return False
    row = db.execute("SELECT * FROM org_servers WHERE slot=?",(slot,)).fetchone()
    if not row or revision!=row["revision"]:
        configure(db, slot, revision, label, now)
    elif row["service"] and not service:
        # A capacity-only sample cannot verify an already monitored service.
        service = "unknown"
    # Track when the accepted reading began, separately from the latest
    # check in flight. Several checks can share the same second.
    db.execute("""UPDATE org_server_observations SET generation=generation+1,checked=?,
                  sampled=coalesce(?,generation+1) WHERE slot=?""",(now,probe,slot))
    db.execute("""UPDATE org_servers SET seen=?,metrics=?,service=?,job_mode=? WHERE slot=?""",
               (now,store.compact(metrics),service,int(jobs or offer),slot))
    db.execute("DELETE FROM org_compute_hosts WHERE slot=?",(slot,))
    latest = db.execute("SELECT * FROM org_servers WHERE slot=?",(slot,)).fetchone()
    reading = _reading(metrics,service,latest["issue"])
    if offer and not reading:
        db.execute("INSERT INTO org_compute_hosts VALUES(?,?,?)",(slot,revision,now))
    _update(db,now,latest,reading)
    from . import org_peer_cpu_alerts
    org_peer_cpu_alerts.observe(db,slot,revision,now,metrics)
    return True


def _missing(row,now):
    stamp = row["seen"] or row["created"]
    return stamp <= now-90 or stamp>now


def _lead(db):
    leader=db.execute("""SELECT id FROM org_members WHERE active AND sector='engineering'
                         AND parent_id='coordinator' ORDER BY id LIMIT 1""").fetchone()
    return leader[0] if leader else "coordinator"


def _notify(db, now, row, notice, issue):
    """Update the open incident in place. Only a new recipient needs another wake."""
    title = row["label"] + " · " + issue
    target = _lead(db)
    if notice:
        event = db.execute("SELECT peer_id,title FROM org_events WHERE id=? AND kind='infrastructure'",
                           (notice,)).fetchone()
        if event:
            if event["peer_id"] != target:
                db.execute("UPDATE org_events SET peer_id=?,title=?,unread=1 WHERE id=?",
                           (target,title,notice))
                db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?", (now,target))
            elif event["title"] != title:
                db.execute("UPDATE org_events SET title=? WHERE id=?", (title,notice))
            return notice
    body = ("Check the reporting path. An overdue reading alone cannot confirm an outage."
            if issue == _OVERDUE else
            "Investigate the last unhealthy reading. Coordinate with the team and verify recovery.")
    return store.event(db, now,"infrastructure","infrastructure",title,body,peer=target,notify=True)


def _update(db, now, row, reading=None):
    missing = _missing(row,now)
    notice, gap = row["notice"], row["missing_notice"]
    issue, since = row["issue"], row["since"]
    if reading is not None:
        _clear(db,gap,now)
        gap = 0
        if issue and not reading:
            _clear(db,notice,now)
            if notice:
                store.event(db,now,"infrastructure","infrastructure",row["label"]+" recovered",
                            "A fresh reading verified recovery.",peer=_lead(db))
            since, notice = 0, 0
        elif reading and not issue:
            since = row["seen"]
        issue = reading
    if (issue or missing) and store.settings(db)["enabled"]:
        if issue and (notice or now-since >= 25):
            notice = _notify(db,now,row,notice,issue)
        if missing:
            gap = _notify(db,now,row,gap,_OVERDUE)
    state = issue,since,notice,gap
    if state != (row["issue"],row["since"],row["notice"],row["missing_notice"]):
        db.execute("UPDATE org_servers SET issue=?,since=?,notice=?,missing_notice=? WHERE slot=?",
                   (*state,row["slot"]))


def watch(db, now):
    if installed(db):
        install(db)
        for row in db.execute("""SELECT s.* FROM org_servers s JOIN org_server_observations o
                                 ON s.slot=o.slot WHERE o.checked<=?""",(now,)).fetchall():
            _update(db, now, row)
        db.execute("UPDATE org_server_observations SET checked=? WHERE NOT removed AND checked<?",(now,now))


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
