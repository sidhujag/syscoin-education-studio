"""Small agent-facing inventory. No network addresses, hostnames or private credentials."""
import json

from . import org_compute, org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_servers'").fetchone()


def install(db):
    org_compute.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_servers(
        slot TEXT PRIMARY KEY, revision INTEGER, label TEXT, created INTEGER, seen INTEGER DEFAULT 0,
        service TEXT DEFAULT '', metrics TEXT DEFAULT '{}', issue TEXT DEFAULT '', since INTEGER DEFAULT 0,
        notice INTEGER DEFAULT 0, job_mode INTEGER DEFAULT 0)""")


def _clear(db, notice):
    if notice:
        db.execute("UPDATE org_events SET unread=0 WHERE id=? AND kind='infrastructure'",(notice,))


def configure(db, slot, revision, label, now):
    install(db)
    prior = db.execute("SELECT notice FROM org_servers WHERE slot=?",(slot,)).fetchone()
    if prior:
        _clear(db,prior[0])
    db.execute("DELETE FROM org_compute_hosts WHERE slot=?",(slot,))
    db.execute("DELETE FROM org_servers WHERE slot=?",(slot,))
    if label:
        db.execute("INSERT INTO org_servers(slot,revision,label,created) VALUES(?,?,?,?)",
                   (slot,revision,label,now))


def problem(sample, status):
    if status and status!="active":
        return "Monitored service " + status
    if sample.get("disk_total_mib") and (sample["disk_free_mib"]*10 <= sample["disk_total_mib"]
                                         or sample["disk_free_mib"]<4096):
        return "Low free disk"
    if sample.get("ram_available_mib",2048)<1024:
        return "Low available memory"
    if sample.get("cores") and sample.get("load100",0) >= 100*sample["cores"]:
        return "Sustained CPU load"
    return ""


def sample(db, slot, revision, label, now, metrics, *, service="", offer=False, jobs=False):
    install(db)
    row = db.execute("SELECT * FROM org_servers WHERE slot=?",(slot,)).fetchone()
    if not row or revision!=row["revision"]:
        configure(db, slot, revision, label, now)
    db.execute("""UPDATE org_servers SET seen=?,metrics=?,service=?,job_mode=? WHERE slot=?""",
               (now,store.compact(metrics),service,int(jobs or offer),slot))
    db.execute("DELETE FROM org_compute_hosts WHERE slot=?",(slot,))
    if offer and not problem(metrics,service):
        db.execute("INSERT INTO org_compute_hosts VALUES(?,?,?)",(slot,revision,now))
    _update(db, now, db.execute("SELECT * FROM org_servers WHERE slot=?",(slot,)).fetchone())


def _issue(row,now):
    stamp = row["seen"] or row["created"]
    if stamp <= now-90 or stamp>now:
        return "Capacity report overdue"
    return problem(json.loads(row["metrics"]),row["service"])


def _lead(db):
    leader=db.execute("""SELECT id FROM org_members WHERE active AND sector='engineering'
                         AND parent_id='coordinator' ORDER BY id LIMIT 1""").fetchone()
    return leader[0] if leader else "coordinator"


def _update(db, now, row):
    issue=_issue(row,now)
    notice=row["notice"]
    since=row["since"]
    if issue!=row["issue"]:
        _clear(db,notice)
        if notice and not issue:
            store.event(db,now,"infrastructure","infrastructure",row["label"]+" recovered",
                        "Capacity reports returned to normal.",peer=_lead(db))
        since, notice = now, 0
    if issue and notice:
        target=db.execute("SELECT peer_id FROM org_events WHERE id=?",(notice,)).fetchone()
        if not target or target[0] != _lead(db):
            _clear(db,notice)
            notice=0
    if (issue and not notice and store.settings(db)["enabled"]
            and (issue=="Capacity report overdue" or now-since>=25)):
        notice=store.event(db, now,"infrastructure","infrastructure", row["label"]+" · "+issue,
             "Investigate the latest infrastructure reading. Coordinate with the team and verify recovery. "
             "An overdue reading alone cannot confirm an outage.", peer=_lead(db),notify=True)
    if (issue,since,notice)!=(row["issue"],row["since"],row["notice"]):
        db.execute("UPDATE org_servers SET issue=?,since=?,notice=? WHERE slot=?",
                   (issue,since,notice,row["slot"]))


def watch(db, now):
    if installed(db):
        for row in db.execute("SELECT * FROM org_servers").fetchall():
            _update(db, now, row)


def inventory(db,now):
    if not installed(db):
        return []
    result=[]
    for row in db.execute("""SELECT s.*,h.seen AS offered FROM org_servers s
                LEFT JOIN org_compute_hosts h ON h.slot=s.slot AND h.revision=s.revision
                ORDER BY s.label,s.slot"""):
        recent=now-90 < row["seen"] <= now
        info=dict(label=row["label"],slot=row["slot"],recent=recent,
                  available=bool(recent and row["offered"] and now-90 < row["offered"] <= now),
                  issue=_issue(row,now))
        if recent:
            if row["service"]:
                info["service"]=row["service"]
            info.update(json.loads(row["metrics"]))
        result.append(info)
    return result
