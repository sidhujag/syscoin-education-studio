"""Owner-authorized agent invitations. SMTP runs only in the background worker."""
from dataclasses import dataclass
import hmac
import os
import re
import smtplib
import ssl
import time

from . import org_store as store
from .client_invites import GUIDE, NOTE_PREFIX, _message


ACTIONS=("email_invite","email_reissue","email_revoke","email_dismiss")
_CHANGED="Refresh the current team and its invitation status."
_FIELDS={"action","batch","request_id"}


@dataclass(frozen=True,repr=False)
class _Sender:
    host: str
    user: str
    password: str
    address: str


def _sender():
    """No personal mailbox or provider fallback. One dedicated transactional identity."""
    host,user,password,address=(os.getenv("CLOUD_INVITE_SMTP_"+name,"")
                                for name in ("HOST","USER","PASSWORD","FROM"))
    if not all((host,user,password,address)):
        return None
    from . import cloud_identity
    address=cloud_identity._email(address)
    if (not address or address.endswith("-") or not host.isascii() or len(host)>253 or host.endswith("-")
            or not cloud_identity._DOMAIN.fullmatch(host.lower())
            or not all(x.isascii() and x.isprintable() and x.strip() for x in (user,password))):
        return None
    return _Sender(host.lower(),user,password,address)


def _key(service):
    from . import cloud_vault
    return cloud_vault._material(service.config.encryption)


def _active(db):
    from . import cloud_assembly
    row=cloud_assembly.current(db)
    return row["batch"] if row and row["state"]=="active" else None


def _proposals(db,batch):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_invite_proposals'").fetchone():
        return []
    return [dict(r) for r in db.execute("""SELECT id,role,reason,created FROM org_invite_proposals
                           WHERE batch=? AND resolved='' ORDER BY id""",(batch,))]


def _eligible(db,who,context):
    if who["id"]!="coordinator" or who["rank"]!="coordinator" or not _sender():
        return None
    from . import org_access, org_assembly_review
    if not org_access.private(context):
        return None
    row=org_assembly_review._active(db)
    if row:
        return row["batch"]


def offer(db,who,now,context,schema):
    """An ordinary turn can identify a role. Only the owner chooses and contacts an inbox."""
    batch=_eligible(db,who,context)
    if not batch:
        return ""
    roles=[p["role"] for p in _proposals(db,batch)]
    if len(roles)>=8:
        return ""
    context["email_invitation"]={"batch":batch,"pending_roles":roles}
    schema["properties"]["propose_invitation"]={"anyOf":[{"type":"null"},{"type":"object",
        "properties":{"role":{"type":"string"},"reason":{"type":"string"}},
        "required":["role","reason"],"additionalProperties":False}]}
    return ("\nOptional propose_invitation for the owner, null to skip. Describe an unfilled role "
            "(80 characters) and reason (240). No names, addresses, links or private information. "
            "Only the owner chooses a recipient and sends an invitation.")


def propose(db,who,now,context,result):
    proposal=result.get("propose_invitation")
    if not proposal:
        return ""
    batch=_eligible(db,who,context)
    blocked=store.Held("No invitation was proposed or sent.")
    if (not batch or context.get("email_invitation",{}).get("batch")!=batch or
            not isinstance(proposal,dict) or set(proposal)!={"role","reason"}):
        return blocked
    try:
        role=store.clean(proposal["role"],80)
        reason=store.clean(proposal["reason"],240)
    except ValueError:
        return blocked
    if re.search(r"[@＠\r\n]|://|www\.|join1_|[a-z0-9_-]{32,}",role+" "+reason,re.I):
        return blocked
    pending=_proposals(db,batch)
    if len(pending)>=8 or any(p["role"].casefold()==role.casefold() for p in pending):
        return blocked
    db.execute("""CREATE TABLE IF NOT EXISTS org_invite_proposals(
        id INTEGER PRIMARY KEY, batch TEXT NOT NULL, role TEXT NOT NULL, reason TEXT NOT NULL,
        created INTEGER NOT NULL, resolved TEXT NOT NULL DEFAULT '')""")
    db.execute("INSERT INTO org_invite_proposals(batch,role,reason,created) VALUES(?,?,?,?)",
               (batch,role,reason,now))
    return "Proposed the role to the owner. No invitation was sent."


def status(service,db,now,batch):
    from . import org_email_invites as invites
    return {"enabled":bool(_sender()),"proposals":_proposals(db,batch),
            "invites":invites.status(db,now,batch=batch)}


def change(service,db,now,old,data):
    """Called inside the owner's freshly authorized assembly transaction. No external I/O."""
    from . import org_email_invites as invites
    batch=_active(db)
    action=data.get("action")
    request=data.get("request_id")
    if not batch or batch!=data.get("batch") or old["batch"]!=batch:
        raise store.Conflict(_CHANGED)
    if action not in ACTIONS or not isinstance(request,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}",request):
        raise ValueError("Use the original request ID.")
    fields={"email"} if action=="email_invite" else {"proposal"} if action=="email_dismiss" else {"ref","revision"}
    if action=="email_invite":
        fields.update({"proposal","note"} & data.keys())
    if set(data)!=_FIELDS|fields:
        raise ValueError("Invalid invitation fields.")
    key=_key(service)
    # Bind a retry without copying the address or its unsalted hash into the receipt.
    def digest(value):
        return hmac.digest(key,store.compact(["email-request-v1",value]).encode(),"sha256")
    receipt=digest(request)
    body=digest(sorted(data.items()))
    db.execute("""CREATE TABLE IF NOT EXISTS org_invite_receipts(
               request BLOB PRIMARY KEY, body BLOB NOT NULL)""")
    previous=db.execute("SELECT body FROM org_invite_receipts WHERE request=?",(receipt,)).fetchone()
    if previous:
        if not hmac.compare_digest(previous[0],body):
            raise store.Conflict(_CHANGED)
        return {"email":status(service,db,now,batch)}
    if action in ("email_invite","email_reissue") and (
            not old["invite"] or not store.settings(db)["staffing"] or not _sender()):
        raise store.Conflict(_CHANGED)
    if "proposal" in fields:
        item=store.integer(data["proposal"],1,2**63-1,"proposal")
        if not any(p["id"]==item for p in _proposals(db,batch)):
            raise store.Conflict(_CHANGED)
    if action=="email_invite":
        invites.invite(db,now,data["email"],batch=batch,key=key,note=data.get("note",""))
    elif action in ("email_reissue","email_revoke"):
        ref=data["ref"]
        if not isinstance(ref,str) or not re.fullmatch(r"[0-9a-f]{32}",ref):
            raise ValueError("Invalid invitation.")
        revision=store.integer(data["revision"],1,2**63-1,"revision")
        if action=="email_reissue":
            invites.reissue(db,now,ref,batch=batch,key=key,revision=revision)
        else:
            invites.revoke(db,now,ref,batch=batch,revision=revision)
    if "proposal" in fields:
        db.execute("UPDATE org_invite_proposals SET resolved=? WHERE batch=? AND id=?",
                   (action,batch,item))
    db.execute("INSERT INTO org_invite_receipts VALUES(?,?)",(receipt,body))
    return {"email":status(service,db,now,batch)}


def exchange(service,db,now,batch,request,*,handler,vector=None):
    """Keep the same signed, server-to-server endpoint for manual and email applications."""
    from . import org_email_invites as invites, org_arrivals
    if not invites.is_email(db,request):
        return org_arrivals.exchange(db,now,request,handler=handler,deployment=service.config.deployment,
                                     recruit_key=lambda: _key(service) if _sender() else None,
                                     vector=vector,orientation=invites.orientation(db,now,batch,lambda:_key(service)))
    if not store.settings(db)["staffing"] or not _sender():
        raise ValueError("Email invitations are unavailable.")
    return invites.exchange(db,now,request,batch=batch,key=_key(service),handler=handler)


def _permitted(db,service):
    from . import cloud_service_authority as authority
    return store.settings(db)["staffing"] and not authority.shutdown(service.swarm)


def due(db,service,now):
    if not _sender():
        return False
    from . import org_email_invites as invites
    batch=_active(db)
    return bool(batch and _permitted(db,service) and invites.due(db,now,batch=batch))


def _send(sender,origin,item,clock,current):
    smtp=None
    outcome="failed"
    try:
        payload=_message(sender,origin,item,int(clock()))
        smtp=smtplib.SMTP_SSL(sender.host,465,timeout=12,context=ssl.create_default_context(),
                             local_hostname=sender.address.partition("@")[2])
        smtp.login(sender.user,sender.password)
        if not current() or smtp.mail(sender.address)[0]!=250 or smtp.rcpt(item.address)[0] not in (250,251):
            return "failed"
        if not current():
            return "failed"
        # From this point the relay may have accepted DATA even if the response is lost.
        outcome="unknown"
        code=smtp.data(payload)[0]
        return "sent" if code==250 else "failed" if 400<=code<600 else "unknown"
    except smtplib.SMTPDataError:
        return "failed"
    except Exception:
        # Provider diagnostics may contain the recipient, credentials or the message.
        return outcome
    finally:
        if smtp is not None:
            try:
                smtp.close()
            except OSError:
                pass  # A close failure does not reverse the final DATA receipt.


def tick(service,*,clock=time.time):
    """Reserve one attempt durably before SMTP. Never hold a workspace lock across I/O."""
    sender=_sender()
    if not sender:
        return
    from . import org_email_invites as invites
    path=service.swarm.db_path
    with store.database(path,write=True) as db:
        batch=_active(db)
        if not batch or not _permitted(db,service):
            return
        item=invites.take(db,int(clock()),batch=batch,key=_key(service))
    if item is None:
        return
    def current():
        with store.database(path) as db:
            return (batch==_active(db) and _permitted(db,service) and sender==_sender()
                    and invites.current(db,int(clock()),item))
    outcome=_send(sender,service.config.origin,item,clock,current)
    with store.database(path,write=True) as db:
        invites.settle(db,int(clock()),item,outcome)
