"""Project CPU and memory pressure into an authorized supervisor's regular status."""

from . import org_fleet, org_peer_access, org_shared_work, org_store


_ISSUES = ("Low available memory", "Sustained CPU load")


def observe(db, slot, revision, now, metrics):
    """Track each measured symptom separately from the fleet's combined incident."""
    if not org_peer_access.installed(db,"org_peer_cpu_grants"):
        return
    measured = org_fleet._reading(metrics,"","").split(", ")
    if (not any(name in measured for name in _ISSUES) or not db.execute(
            """SELECT 1 FROM org_peer_cpu_grants WHERE slot=? AND revision=? AND NOT revoked
               AND created<=? AND expires>? LIMIT 1""",(slot,revision,now,now)).fetchone()):
        if org_peer_access.installed(db,"org_peer_cpu_pressure"):
            db.execute("DELETE FROM org_peer_cpu_pressure WHERE slot=?",(slot,))
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_cpu_pressure(
        slot TEXT PRIMARY KEY, revision INTEGER, seen INTEGER, memory_since INTEGER, cpu_since INTEGER)""")
    # A gap in measurements or a different host starts a new observation window.
    prior = db.execute("""SELECT memory_since,cpu_since FROM org_peer_cpu_pressure
        WHERE slot=? AND revision=? AND seen>? AND seen<=?""",(slot,revision,now-90,now)).fetchone()
    starts = [(prior[i] if prior and prior[i] is not None else now) if issue in measured else None
              for i,issue in enumerate(_ISSUES)]
    db.execute("INSERT OR REPLACE INTO org_peer_cpu_pressure VALUES(?,?,?,?,?)",
               (slot,revision,now,*starts))


def alert(db, grant, now):
    """Called only for an in-scope active grant. Never enqueue an event or wake a worker."""
    ctl=org_store.settings(db)
    if ctl["enabled"]:
        return None  # The sponsored fleet already handles its own incident delivery.
    sharing=org_shared_work.access(db,ctl)
    if (not sharing["explicit"] or not sharing["enabled"] or grant["revoked"]
            or not grant["created"]<=now<grant["expires"] or not org_fleet.installed(db)
            or not org_peer_access.installed(db,"org_peer_cpu_pressure")):
        return None
    row=db.execute("""SELECT memory_since,cpu_since,seen FROM org_servers
                      JOIN org_peer_cpu_pressure USING(slot,revision,seen)
                      WHERE slot=? AND revision=? AND job_mode AND issue<>''""",
                   (grant["slot"],grant["revision"])).fetchone()
    if not row or not now-90<row["seen"]<=now:
        return None
    issues={issue:since for issue,since in zip(_ISSUES,row)
            if since is not None and grant["created"]<=since<=now-25}
    if issues:
        return dict(issue=", ".join(issues),since=max(issues.values()),checked=row["seen"])
