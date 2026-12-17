"""Single-use AgentMail signup and fresh-owner-only verification.

The resource lock always precedes the workspace lock. No transaction spans
network I/O. A possibly submitted step is never replayed, even after a crash.
"""
from hashlib import sha256
import re
import time

from . import cloud_resources as vault, org_capacity, org_enrollment_signup as ledger
from . import org_mail, org_runtime, org_signup as adapter, org_store as store

_ACTIONS={"approve_registration":"username","revoke_registration":"",
          "attach_registration":"human_email","verify_registration":"otp_code"}
ACTIONS=tuple(_ACTIONS)
_STEPS={"registering":"receive_only","attaching":"pending","verifying":"verified"}
_LEASE=90
_CHANGED="Registration changed. Refresh Resources and check the selected member."


def _enabled(db,swarm):
    return not swarm.org_shutdown.is_set() and org_runtime.api_authorized(db,swarm)


def _slots(pg,actor):
    return {r[0]:r for r in pg.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
        WHERE slot IN (%s,%s) FOR UPDATE""",("agentmail:"+actor,"botsinbox:"+actor))}


def _empty(slots,cipher):
    return all(r[1]==0 and not vault._open(cipher,r) for r in slots.values())


def _seal(row):
    return sha256(bytes(row[3])+bytes(row[4])).hexdigest()


def _matches(slots,row):
    saved=slots.get("agentmail:"+row["actor"])
    other=slots.get("botsinbox:"+row["actor"])
    return bool(saved and saved[1]==1 and _seal(saved)==row["seal"]
                and (not other or other[1]==0))


def _same(db,claim):
    r=ledger.record(db,claim["actor"])
    if r and r["revision"]==claim["revision"] and r["status"]==claim["status"]:
        return r


def _vacant(db,username,inbox=""):
    return not db.execute("""SELECT 1 FROM org_accounts WHERE channel='email' AND
        (handle=? OR (account_id=? AND (provider='agentmail' OR provider LIKE 'agentmail:%')))""",
        (username+"@agentmail.to",inbox)).fetchone()


def _authorized(db,swarm,r,now):
    return bool(_enabled(db,swarm) and now<r["deadline"] and r["requester"]
                and (r["sent_at"] is None or r["sent_at"]<=now)
                and ledger.current(db,r,now) and _vacant(db,r["username"],r["inbox_id"]))


def _read_allowed(service,claim,clock):
    """Recheck the sealed slot and the live claim before each identity read."""
    with vault._database(service) as (pg,_):
        slots=_slots(pg,claim["actor"])
        with store.database(service.swarm.db_path) as db:
            r=_same(db,claim)
            return bool(r and _matches(slots,r)
                        and (r["sent_at"] is not None)==(r["status"]=="registering")
                        and _authorized(db,service.swarm,r,int(clock())))


def _begin(service,claim,clock):
    """Last permission and vacancy check. Commit the one write permit before dispatch."""
    with vault._database(service) as (pg,cipher):
        slots=_slots(pg,claim["actor"])
        with store.database(service.swarm.db_path,write=True) as db:
            r=_same(db,claim)
            now=int(clock())
            if (not r or r["sent_at"] is not None or not _authorized(db,service.swarm,r,now)
                    or not (_empty(slots,cipher) if r["status"]=="registering" else _matches(slots,r))):
                return False
            db.execute("UPDATE org_agent_signup SET sent_at=? WHERE actor=?",(now,r["actor"]))
    return True


def _submitted(db,claim):
    """Match the dispatched signup, allowing only a sibling's deadline expiry."""
    row=ledger.record(db,claim["actor"])
    if (not row or claim["status"]!="registering" or row["sent_at"] is None
            or row["seal"] or row["receipt"]
            or not claim["approved_at"]<=row["sent_at"]<claim["deadline"]):
        return
    expected=dict(claim,sent_at=row["sent_at"])
    # A sibling's durable expiry wins even if our clock lags. Only expiry
    # retains the original deadline, and this exception permits storage only.
    if row["status"]=="unknown":
        expected.update(status="unknown",revision=claim["revision"]+1)
    if dict(row)==expected:
        return row


def _store(service,claim,key,receipt,clock):
    """Quarantine the one-time key. The inbox is still inactive, even if a readback fails."""
    if (not isinstance(key,str) or not adapter._KEY.fullmatch(key)
            or receipt.get("address")!=claim["username"]+"@agentmail.to" or receipt.get("status")!="receive_only"):
        return False
    public=adapter.public(receipt)
    actor=claim["actor"]
    slot="agentmail:"+actor
    with vault._database(service) as (pg,cipher):
        slots=_slots(pg,actor)
        if not _empty(slots,cipher):
            return False
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(clock())
            r=_submitted(db,claim)
            if not r:
                return False
            nonce,sealed=vault._seal(cipher,slot,1,now,key.encode("ascii"))
            if not pg.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                    VALUES(%s,1,%s,%s,%s) ON CONFLICT(slot) DO UPDATE SET revision=1,
                    updated_at=excluded.updated_at,nonce=excluded.nonce,sealed=excluded.sealed
                    WHERE studio_resources.revision=0""",(slot,now,nonce,sealed)).rowcount:
                return False
            db.execute("""UPDATE org_agent_signup SET receipt=?,organization_id=?,inbox_id=?,seal=?
                WHERE actor=?""",(public["receipt"],receipt["organization_id"],receipt["inbox_id"],
                                   sha256(nonce+sealed).hexdigest(),actor))
            # A stop while a POST was in flight does not lose the secret, nor permit further I/O.
            ready=r["status"]=="registering" and _authorized(db,service.swarm,r,now)
    return ready


def _finish(service,claim,outcome,receipt,clock):
    with vault._database(service) as (pg,cipher):
        slots=_slots(pg,claim["actor"])
        with store.database(service.swarm.db_path,write=True) as db:
            r=_same(db,claim)
            if not r:
                return
            now=int(clock())
            if r["sent_at"] is None:
                outcome="expired" if r["status"]=="registering" else "held"
            elif outcome in _STEPS.values():
                if (not receipt or r["receipt"]!=receipt or not _matches(slots,r)
                        or not _authorized(db,service.swarm,r,now)):
                    outcome="held"
            if outcome=="verified":
                # Link only this already-verified inbox. Never call provider provisioning,
                # enroll a teammate or expose mail from before the human confirmation.
                slot="agentmail:"+r["actor"]
                db.execute("INSERT INTO org_mail_pool VALUES(?,1,1,0)",(slot,))
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,
                   handle,key_ref,checked_at,cursor,next_at) VALUES(?,'email',?,?,?,?,?,?,?)""",
                   (r["actor"],slot,r["inbox_id"],r["username"]+"@agentmail.to",slot,now,now+1,now+1))
            ledger.move(db,r,outcome,now=now,deadline=None)


def _execute(service,claim,clock,*,key=None,value=None):
    state=claim["status"]
    def permit():
        return _begin(service,claim,clock)
    def read():
        return _read_allowed(service,claim,clock)
    token=""
    try:
        if state=="registering":
            result=adapter.sign_up(claim["username"],before_send=permit,before_read=read,
                store_key=lambda secret,row:_store(service,claim,secret,row,clock))
        else:
            previous="receive_only" if state=="attaching" else "pending"
            expected=dict(status=previous,address=claim["username"]+"@agentmail.to",
                          organization_id=claim["organization_id"],inbox_id=claim["inbox_id"])
            if adapter.public(expected)["receipt"]!=claim["receipt"]:
                raise adapter.Refused()
            method=adapter.attach_human if state=="attaching" else adapter.verify
            result=method(key,value,expected=expected,before_send=permit,before_read=read)
        actual=adapter.public(result)
        outcome=_STEPS[state] if actual["status"]==_STEPS[state] else "unknown"
        token=actual["receipt"]
    except adapter.Refused as error:
        outcome="refused" if error.dispatched and state=="registering" else "held"
    except Exception:
        outcome="unknown"
    _finish(service,claim,outcome,token,clock)


def _validate(data):
    action=data.get("action") if isinstance(data,dict) else None
    if not isinstance(action,str) or action not in ACTIONS:
        raise ValueError("Choose a registration action.")
    field=_ACTIONS[action]
    actor=data.get("actor")
    if (set(data)!={"action","actor","revision","scope","confirm"} | ({field} if field else set())
            or data.get("confirm") is not True or type(data.get("revision")) is not int
            or not isinstance(actor,str) or not re.fullmatch(r"[a-z0-9_.-]{1,128}",actor)
            or not isinstance(data.get("scope"),str)):
        raise ValueError("Confirm one member and one registration action.")
    value=data.get(field)
    if action=="verify_registration" and (not isinstance(value,str) or not re.fullmatch("[0-9]{6}",value)):
        raise ValueError("Enter the six digits from the human verification email.")
    if action=="attach_registration":
        try:
            address=org_mail._address(value)
        except ValueError:
            address=""
        if not address or ("."+address.lower().partition("@")[2]).endswith((".agentmail.to",".botsinbox.com")):
            raise ValueError("Choose the consenting human's own external email address.")
    return action,actor,value


def manage(service,data):
    """The existing resource route requires a fresh owner. Never persist form payloads."""
    action,actor,value=_validate(data)
    swarm=service.swarm
    claim=key=None
    with vault._database(service) as (pg,cipher):
        slots=_slots(pg,actor)
        providers={slot:dict(configured=bool(r[1] or vault._open(cipher,r)),revision=r[1])
                   for slot,r in slots.items()}
        with store.database(swarm.db_path,write=True) as db:
            now=int(time.time())
            card=ledger.view(db,now,providers,only=actor).get(actor)
            if (not card or card["scope"]!=data["scope"] or card["revision"]!=data["revision"]):
                raise store.Conflict(_CHANGED)
            row=ledger.record(db,actor)
            if action=="revoke_registration":
                if card["status"] not in ledger.OPEN:
                    raise store.Conflict(_CHANGED)
                ledger.move(db,row,"revoked",now=now)
            elif not _enabled(db,swarm):
                raise store.Conflict("Start Studio and review the current permission.")
            elif action=="approve_registration":
                ledger.permit(db,now,card,value)
            else:
                expected,state=(("receive_only","attaching") if action=="attach_registration"
                                else ("pending","verifying"))
                if card["status"]!=expected or not _matches(slots,row):
                    raise store.Conflict(_CHANGED)
                # A fresh human decision may resume after a restart, never inherit a new actor.
                epoch,deployment=ledger.run(db)
                claim=ledger.move(db,row,state,sent_at=None,deadline=now+_LEASE,
                                  epoch=epoch,deployment=deployment)
                if not _authorized(db,swarm,claim,now):
                    raise store.Conflict(_CHANGED)
                key=vault._open(cipher,slots["agentmail:"+actor]).decode("ascii")
    if claim:
        _execute(service,claim,time.time,key=key,value=value)
    return vault.read(service)


def due(db,swarm,now):
    if (swarm.org_shutdown.is_set() or not ledger.installed(db) or not org_capacity.matches(db,swarm)
            or not org_runtime.maintenance_allowed(db,swarm)):
        return False
    return bool(db.execute("""SELECT 1 FROM org_agent_signup WHERE status='queued'
         OR (status='allowed' AND expires_at<=?)
         OR (status IN ('registering','attaching','verifying') AND deadline<=?) LIMIT 1""",(now,now)).fetchone())


def tick(service,clock=time.time):
    """One queued registration, never a human step. No secret or email data in return values."""
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with vault._database(service) as (pg,cipher):
        with store.database(swarm.db_path,write=True) as db:
            now=int(clock())
            if not due(db,swarm,now):
                return False
            ledger.expire(db,now)
            row=db.execute("SELECT * FROM org_agent_signup WHERE status='queued'").fetchone()
            if not row:
                return True
            if (not _enabled(db,swarm) or not _empty(_slots(pg,row["actor"]),cipher)
                    or not _vacant(db,row["username"])):
                ledger.move(db,row,"expired",now=now)
                return True
            claim=ledger.move(db,row,"registering",deadline=min(now+_LEASE,row["expires_at"]))
    _execute(service,claim,clock)
    return True
