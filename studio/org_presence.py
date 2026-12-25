"""Latest signed self-report per placement. No work or spending authority."""
from .agent_arrival import ACTIVITY_STATES
TTL = 120
SKEW = 30
HEARTBEAT = 10
BURST = 4


def report(db, now, applicant, data):
    # The caller verified the signature and active placement. Client time
    # orders this separate lane; neither a delayed replay nor future time
    # extends the server's bounded presence window.
    if (set(data) != {"state", "at"} or data["state"] not in ACTIVITY_STATES
            or type(data["at"]) is not int
            or not (now-SKEW)*1000 <= data["at"] < (now+SKEW+1)*1000):
        raise ValueError("Report only a current activity state.")
    from . import cloud_assembly
    team = cloud_assembly.current(db)
    if not team or team["state"] != "active" or team["batch"] != applicant["batch"]:
        raise ValueError("Check the current Studio placement.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_presence_reports(
        applicant INTEGER PRIMARY KEY REFERENCES org_arrivals(id),
        state TEXT NOT NULL, reported INTEGER NOT NULL, seen INTEGER NOT NULL,
        expires INTEGER NOT NULL, writes INTEGER NOT NULL)""")
    # Upgrade on the first ordinary report, never on the owner's read.
    db.execute("CREATE INDEX IF NOT EXISTS org_presence_expiry ON org_presence_reports(expires)")
    old = db.execute("SELECT * FROM org_presence_reports WHERE applicant=?",
                     (applicant["id"],)).fetchone()
    # A rejected heartbeat is not an acknowledgment or a lease extension.
    # Still retain a verified newer timestamp, so an older delayed change
    # cannot follow it. This watermark never triggers a status refresh.
    if old and (data["at"] <= old["reported"] or now < old["seen"]):
        return {"accepted": False, "expires": 0}
    if old and (old["state"] == data["state"] and now-old["seen"] < HEARTBEAT
                or now == old["seen"] and old["writes"] >= BURST
                   and not (old["state"] == "working" and data["state"] != "working")):
        db.execute("UPDATE org_presence_reports SET reported=? WHERE applicant=?",
                   (data["at"],applicant["id"]))
        return {"accepted": False, "expires": 0}
    expires = min(now+TTL, data["at"]//1000+TTL)
    writes = old["writes"]+1 if old and now == old["seen"] else 1
    db.execute("""INSERT INTO org_presence_reports VALUES(?,?,?,?,?,?)
        ON CONFLICT(applicant) DO UPDATE SET state=excluded.state,reported=excluded.reported,
        seen=excluded.seen,expires=excluded.expires,writes=excluded.writes""",
               (applicant["id"], data["state"], data["at"], now, expires, writes))
    return {"accepted": True, "expires": expires}


def current(db, now):
    objects = {r[0] for r in db.execute("""SELECT name FROM sqlite_master
               WHERE name IN ('org_presence_reports','org_presence_expiry')""")}
    if "org_presence_reports" not in objects:
        return {}
    from . import cloud_assembly
    team = cloud_assembly.current(db)
    if not team or team["state"] != "active":
        return {}
    # Seek unexpired reports, not every former applicant or old heartbeat.
    # Older read-only workspaces retain the same predicates and report order.
    seek = " INDEXED BY org_presence_expiry" if "org_presence_expiry" in objects else ""
    return {r["member"]: dict(state=r["state"], source="reported", at=r["seen"], expires=r["expires"])
            for r in db.execute(f"""SELECT a.member,p.state,p.seen,p.expires
                FROM org_presence_reports p{seek} CROSS JOIN org_arrivals a ON a.id=p.applicant
                CROSS JOIN org_members m ON m.id=a.member
                WHERE a.state='placed' AND m.active AND a.batch=?
                      AND p.expires>? AND p.seen<=? ORDER BY p.applicant""", (team["batch"],now,now))}
