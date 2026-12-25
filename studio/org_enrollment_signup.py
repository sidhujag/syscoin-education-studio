"""A single named first registration. The owner permits it, a member chooses it.

This local ledger never stores a credential, verification code or human address.
The portal and worker use the same invite, reporting chain and one-shot claim.
"""
from hashlib import sha256
import time

from . import org_signup_returns
from . import org_capacity, org_inboxes, org_roster, org_store as store


OPEN = ("allowed","queued")
IN_FLIGHT = ("registering","attaching","verifying")
RESERVED = (*OPEN,*IN_FLIGHT,"receive_only","pending","held","unknown")
_FIELDS = ("id","created_at","name","parent_id","rank","role","region","sector")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_agent_signup(
        actor TEXT PRIMARY KEY REFERENCES org_members(id), revision INTEGER NOT NULL,
        status TEXT NOT NULL, username TEXT NOT NULL, path TEXT NOT NULL,
        requester TEXT NOT NULL DEFAULT '', approved_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        epoch INTEGER NOT NULL, deployment TEXT NOT NULL, deadline INTEGER, sent_at INTEGER,
        receipt TEXT NOT NULL DEFAULT '', organization_id TEXT NOT NULL DEFAULT '',
        inbox_id TEXT NOT NULL DEFAULT '', seal TEXT NOT NULL DEFAULT '')""")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_agent_signup'").fetchone())


def _hash(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def record(db,actor):
    if installed(db):
        return db.execute("SELECT * FROM org_agent_signup WHERE actor=?",(actor,)).fetchone()


def reserved(db,slot):
    """Keep a pending actor key isolated from generic resource operations."""
    if org_inboxes.provider_name(slot)=="agentmail" and ":" in slot:
        r=record(db,slot.partition(":")[2])
        return bool(r and _state(db,r,int(time.time())) in RESERVED)
    return False


def run(db):
    ctl=store.settings(db)
    pool=org_capacity._row(db)
    if ctl["enabled"] and pool and pool["deployment"]:
        return ctl["epoch"],pool["deployment"]


def _path(db,actor):
    try:
        path=org_roster._lineage(db,actor)
    except ValueError:
        return None,()
    ids=tuple(r["id"] for r in path)
    if not org_inboxes.provider_name("agentmail:"+actor) or any(
            db.execute("SELECT 1 FROM org_reading WHERE member_id=?",(key,)).fetchone() for key in ids):
        return None,()
    return _hash([[r[k] for k in _FIELDS] for r in path]),ids


def _fresh(db,actor):
    """Existing links, grants, paused provisioning and earlier decisions all take precedence."""
    return not db.execute("""SELECT 1 FROM org_accounts WHERE member_id=:id AND channel='email'
       UNION ALL SELECT 1 FROM org_connections WHERE member_id=:id AND channel='email'
       UNION ALL SELECT 1 FROM org_enrollment WHERE member_id=:id
       UNION ALL SELECT 1 FROM org_mail_requests WHERE member_id=:id
       UNION ALL SELECT 1 FROM org_mail_pool WHERE provider IN ('agentmail:'||:id,'botsinbox:'||:id)
             OR (provider IN ('agentmail','botsinbox') AND enabled=1)
       LIMIT 1""",{"id":actor}).fetchone()


def current(db,row,now):
    """Hold after a stop, a deployment change, a changed person, or a changed reporting line."""
    pin,path=_path(db,row["actor"])
    return bool(pin and pin==row["path"] and (not row["requester"] or row["requester"] in path)
        and _fresh(db,row["actor"]) and run(db)==(row["epoch"],row["deployment"])
        and row["approved_at"]<=now and (row["status"] not in (*OPEN,"registering") or now<row["expires_at"]))


def _state(db,row,now):
    if row["status"] in OPEN and not current(db,row,now):
        return "expired"
    if row["status"] in IN_FLIGHT and row["deadline"]<=now:
        if row["sent_at"] is not None:
            return "unknown"
        return "expired" if row["status"]=="registering" else "held"
    return row["status"]


def view(db,now,providers,*,only=None):
    """Fresh owner-only metadata. Never return the enrollment receipt's native IDs."""
    records={r["actor"]:r for r in db.execute("SELECT * FROM org_agent_signup")} if installed(db) else {}
    states={actor:_state(db,row,now) for actor,row in records.items()}
    active=run(db)
    if not active and not records:
        return {}
    busy=any(status in RESERVED for status in states.values())
    result={}
    people=db.execute("SELECT id,name,active FROM org_members WHERE (? IS NULL OR id=?)",(only,only))
    for actor,name,enabled in people:
        r=records.get(actor)
        if not r and (not enabled or not active):
            continue
        status=states.get(actor,"available")
        pin,_=_path(db,actor)
        if status in ("receive_only","pending"):
            saved=providers.get("agentmail:"+actor)
            other=providers.get("botsinbox:"+actor)
            if (pin!=r["path"] or not _fresh(db,actor) or not saved
                    or saved["revision"]!=1 or not saved["configured"]
                    or other and (other["revision"] or other["configured"])):
                status="held"
        clean=bool(pin and _fresh(db,actor) and all(
            (not (meta:=providers.get(provider+":"+actor)) or
             not meta["configured"] and meta["revision"]==0) for provider in ("agentmail","botsinbox")))
        can=bool(active and clean and not busy and status in ("available","expired","revoked"))
        if not r and not can:
            continue
        revision=r["revision"] if r else 0
        scope=_hash(actor,pin,active,status,revision)
        result[actor]=dict(actor=actor,name=name,status=status,revision=revision,scope=scope,can_approve=can,
                           username=r["username"] if r else "",expires_at=r["expires_at"] if r else 0)
    return result


def move(db,row,state,*,now=None,**values):
    fields="".join(", "+k+"=?" for k in values)
    if not db.execute("UPDATE org_agent_signup SET revision=revision+1,status=?"+fields+
        " WHERE actor=? AND revision=? AND status=?",
        (state,*values.values(),row["actor"],row["revision"],row["status"])).rowcount:
        raise store.Conflict("The registration changed. Refresh Resources.")
    changed=record(db,row["actor"])
    if now is not None:
        org_signup_returns.receipt(db,now,changed,_path(db,row["actor"])[0]==row["path"])
    return changed


def expire(db,now):
    if installed(db):
        for row in list(db.execute("SELECT * FROM org_agent_signup")):
            status=_state(db,row,now)
            if status!=row["status"]:
                move(db,row,status,now=now)
