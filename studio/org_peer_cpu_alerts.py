"""Project CPU and memory pressure into an authorized supervisor's regular status."""

from . import org_fleet, org_peer_access, org_shared_work, org_store


_ISSUES = ("Low available memory", "Sustained CPU load")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_cpu_pressure(
        slot TEXT PRIMARY KEY, revision BIGINT, seen BIGINT, memory_since BIGINT, cpu_since BIGINT)""")


def observe(db, slot, revision, now, metrics):
    """Track each measured symptom separately from the fleet's combined incident."""
    if not org_peer_access.installed(db,"org_peer_cpu_grants"):
        return
    measured = org_fleet._reading(metrics,"","").split(", ")
    if (not any(name in measured for name in _ISSUES) or not db.execute(
            """SELECT 1 FROM org_peer_cpu_grants WHERE slot=%s AND revision=%s AND revoked=0
               AND created<=%s AND expires>%s LIMIT 1""",(slot,revision,now,now)).fetchone()):
        if org_peer_access.installed(db,"org_peer_cpu_pressure"):
            db.execute("DELETE FROM org_peer_cpu_pressure WHERE slot=%s",(slot,))
        return
    # A gap in measurements or a different host starts a new observation window.
    prior = db.execute("""SELECT memory_since,cpu_since FROM org_peer_cpu_pressure
        WHERE slot=%s AND revision=%s AND seen>%s AND seen<=%s""",(slot,revision,now-90,now)).fetchone()
    starts = [(prior[i] if prior and prior[i] is not None else now) if issue in measured else None
              for i,issue in enumerate(_ISSUES)]
    db.execute("INSERT INTO org_peer_cpu_pressure VALUES(%s,%s,%s,%s,%s) ON CONFLICT(slot) DO UPDATE SET revision=EXCLUDED.revision,seen=EXCLUDED.seen,memory_since=EXCLUDED.memory_since,cpu_since=EXCLUDED.cpu_since",
               (slot,revision,now,*starts))


def _sharing(db):
    ctl=org_store.settings(db)
    if ctl["enabled"]:
        return False  # The sponsored fleet already handles its own incident delivery.
    sharing=org_shared_work.access(db,ctl)
    return sharing["explicit"] and sharing["enabled"]


def _current(grant,now):
    return not grant["revoked"] and grant["created"]<=now<grant["expires"]


def _available(db):
    return org_fleet.installed(db) and org_peer_access.installed(db,"org_peer_cpu_pressure")


def _sample(db,slot,revision):
    return db.execute("""SELECT memory_since,cpu_since,seen FROM org_servers
                         JOIN org_peer_cpu_pressure USING(slot,revision,seen)
                         WHERE slot=%s AND revision=%s AND job_mode=1 AND issue<>''""",
                      (slot,revision)).fetchone()


def _project(grant,now,row):
    if not row or not now-90<row["seen"]<=now:
        return None
    issues={issue:since for issue,since in zip(_ISSUES,row)
            if since is not None and grant["created"]<=since<=now-25}
    if issues:
        return dict(issue=", ".join(issues),since=max(issues.values()),checked=row["seen"])


def alert(db, grant, now):
    """Called only for an in-scope active grant. Never enqueue an event or wake a worker."""
    if _sharing(db) and _current(grant,now) and _available(db):
        return _project(grant,now,_sample(db,grant["slot"],grant["revision"]))


def reader(db,now):
    """Reuse raw host pressure, never another grant's alert, within one read snapshot."""
    if not db.repeatable_snapshot:
        return lambda grant:alert(db,grant,now)
    enabled=None
    samples={}
    def read(grant):
        nonlocal enabled
        if not _current(grant,now):
            return None
        if enabled is None:
            enabled=_sharing(db) and _available(db)
        if not enabled:
            return None
        key=(grant["slot"],grant["revision"])
        if key not in samples:
            samples[key]=_sample(db,*key)
        return _project(grant,now,samples[key])
    return read
