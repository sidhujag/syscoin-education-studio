"""A single named first registration. The owner permits it, a member chooses it.

This local ledger never stores a credential, verification code or human address.
The portal and worker use the same invite, reporting chain and one-shot claim.
"""
from hashlib import sha256
import time

from . import org_signup_returns
from . import org_capacity, org_inboxes, org_readers, org_roster, org_signup, org_store as store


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
    busy=any(status in RESERVED for status in states.values())
    result={}
    people=db.execute("SELECT id,name,active FROM org_members WHERE (? IS NULL OR id=?)",(only,only))
    for actor,name,enabled in people:
        r=records.get(actor)
        if not enabled and not r:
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


def permit(db,now,card,username):
    """Only the fresh owner resource route calls this inside its vault and workspace locks."""
    actor=card["actor"]
    if not card["can_approve"] or not org_signup._username(username):
        raise ValueError("Choose an eligible member and a lowercase AgentMail username.")
    store.clean(username,32,"username")
    install(db)
    expire(db,now)
    pin,_=_path(db,actor)
    if (not pin or not _fresh(db,actor) or not run(db)
            or db.execute("""SELECT 1 FROM org_accounts WHERE channel='email' AND handle=?
                   UNION ALL SELECT 1 FROM org_agent_signup WHERE
                   status NOT IN ('revoked','expired','verified','refused') OR
                   (username=? AND status IN ('verified','refused')) LIMIT 1""",
                   (username+"@agentmail.to",username)).fetchone()):
        raise store.Conflict("Review the selected inbox and outstanding registration.")
    prior=record(db,actor)
    if prior and prior["status"] not in ("revoked","expired"):
        raise store.Conflict("This member already used the registration permission.")
    db.execute("""INSERT INTO org_agent_signup(
        actor,revision,status,username,path,approved_at,expires_at,epoch,deployment)
        VALUES(?,1,'allowed',?,?,?,?,?,?) ON CONFLICT(actor) DO UPDATE SET
        revision=revision+1,status='allowed',username=excluded.username,path=excluded.path,requester='',
        approved_at=excluded.approved_at,expires_at=excluded.expires_at,epoch=excluded.epoch,
        deployment=excluded.deployment,sent_at=NULL,deadline=NULL""",
        (actor,username,pin,now,now+3600,*run(db)))
    db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,actor))


def _choice(db,who,context,now):
    if (not installed(db) or org_readers.reading(who)
            or any(k in context for k in ("simulation","huddle","group_request","decision_request"))
            or any(context[k].get("source")!="Studio call"
                   for k in ("voice_request","voice_followup") if context.get(k))):
        return
    r=db.execute("SELECT * FROM org_agent_signup WHERE status='allowed'").fetchone()
    if not r or not current(db,r,now):
        return
    _,path=_path(db,r["actor"])
    if who["id"] in path:
        return dict(member=r["actor"],name=store.member(db,r["actor"])["name"],
                    requester=who["id"],revision=r["revision"],expires_at=r["expires_at"])


def offer(db,who,context,schema,now):
    item=_choice(db,who,context,now)
    if not item:
        return ""
    context["signup_offer"]=item
    schema["properties"]["signup"]={"type":"string","enum":["",item["member"]]}
    return ("\nThe owner separately permits a first AgentMail registration for signup_offer.member. "
            "If useful, set signup to that exact member ID. Otherwise use an empty string. "
            "This optional action is separate from inbox grants. Never request verification codes or "
            "credentials, claim success, survey colleagues or arrange a second registration. "
            "A human handles verification privately in Resources."+org_signup_returns.offer(context,schema))


def apply(db,who,context,result,now):
    answer=result.get("signup")
    if answer is None or answer=="":
        return
    item=_choice(db,who,context,now)
    if (not item or item!=context.get("signup_offer") or answer!=item["member"]
            or result.get("inbox_for") or result.get("email_plan")
            or not org_signup_returns.bind(db,now,answer,who["id"],context,result)):
        return store.Held("Registration held. Check the named member and current owner permission.")
    move(db,record(db,answer),"queued",requester=who["id"])
    return "One AgentMail registration queued. A human must verify it privately in Resources."
