"""Project existing fleet incidents into an authorized supervisor's regular status."""
import json

from . import org_fleet, org_shared_work, org_store


def alert(db, grant, now):
    """Called only for an in-scope active grant. Never enqueue an event or wake a worker."""
    ctl=org_store.settings(db)
    if ctl["enabled"]:
        return None  # The sponsored fleet already handles its own incident delivery.
    sharing=org_shared_work.access(db,ctl)
    if (not sharing["explicit"] or not sharing["enabled"] or grant["revoked"]
            or not grant["created"]<=now<grant["expires"] or not org_fleet.installed(db)):
        return None
    row=db.execute("""SELECT issue,since,seen,metrics FROM org_servers
                      WHERE slot=? AND revision=? AND job_mode AND issue<>''""",
                   (grant["slot"],grant["revision"])).fetchone()
    # Follow the fleet's sustained-incident and freshness windows. An old
    # symptom carried through a partial sample is not a new measurement.
    if (not row or not grant["created"]<=row["since"]<=now-25
            or not now-90<row["seen"]<=now):
        return None
    measured=org_fleet._reading(json.loads(row["metrics"]),"","").split(", ")
    allowed=("Low available memory","Sustained CPU load")
    issues=[issue for issue in row["issue"].split(", ") if issue in allowed and issue in measured]
    if issues:
        return dict(issue=", ".join(issues),since=row["since"],checked=row["seen"])
