"""Approved provider jobs for reviewed appearance revisions. No provider network in Studio."""
import json
import os
import re
from . import agent_arrival as wire, org_store as store
from .agent_store import digest, encode, identifier

MODELS=("cara-4","cara-4.1-express","cara-4-latest")
POLL=30
BUSY=5
MAX_BUSY=3
MAX_POLLS=30


def grants():
    """Public, operator-supplied standing capability. No credential in this map."""
    try:
        value=json.loads(os.getenv("STUDIO_ANAM_CREATION_GRANTS","[]"),object_pairs_hook=_unique)
        if not isinstance(value,list) or len(value)>16:
            raise ValueError()
        ids=set()
        for row in value:
            if (set(row)!={"id","operator","organization","voices","models","limit","expires","scope"}
                    or identifier(row["id"]) in ids or not wire._hex(row["operator"],64)
                    or not _id(row["organization"]) or row["scope"] not in ("shared","worker")
                    or type(row["limit"]) is not int or not 1<=row["limit"]<=1000
                    or type(row["expires"]) is not int or row["expires"]<=0
                    or not isinstance(row["voices"],list) or not 1<=len(row["voices"])<=16
                    or any(not _id(v) for v in row["voices"]) or len(set(row["voices"]))!=len(row["voices"])
                    or not isinstance(row["models"],list) or not set(row["models"]) or not set(row["models"])<=set(MODELS)):
                raise ValueError()
            ids.add(row["id"])
        return value
    except (ValueError,TypeError,KeyError,RecursionError):
        return []


def _unique(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError()
    return result


def _id(v):
    return isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}",v)


def _avatar(v):
    return isinstance(v,str) and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",v)


def option(grant,voice,model):
    return dict(provider="anam",grant=grant["id"],operator=grant["operator"],organization=grant["organization"],
                voice_id=voice,avatar_model=model,scope=grant["scope"],limit=grant["limit"],expires=grant["expires"],terms=digest(grant))


def _grant(choice,now=None):
    for row in grants():
        if (choice.get("grant")==row["id"] and choice.get("operator")==row["operator"]
                and choice.get("organization")==row["organization"] and choice.get("voice_id") in row["voices"]
                and choice.get("avatar_model") in row["models"] and choice.get("provider")=="anam"
                and choice.get("scope")==row["scope"]
                and (now is None or choice==option(row,choice["voice_id"],choice["avatar_model"]) and now<row["expires"])):
            return row


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_arrival_render_jobs'").fetchone()


def install(db):
    # A durable charge reservation survives replacement/retirement of an appearance.
    # No cascading delete can restore the provider allowance.
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_render_jobs(
        applicant INTEGER NOT NULL, revision INTEGER NOT NULL, asset TEXT NOT NULL, sha256 TEXT NOT NULL,
        grant_id TEXT NOT NULL, request TEXT NOT NULL, name TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, charged INTEGER NOT NULL DEFAULT 0,
        polls INTEGER NOT NULL DEFAULT 0,
        avatar TEXT NOT NULL DEFAULT '', pixels TEXT NOT NULL DEFAULT '', next_at INTEGER NOT NULL,
        PRIMARY KEY(applicant,revision))""")


def job(db,row):
    if row and installed(db):
        return db.execute("SELECT * FROM org_arrival_render_jobs WHERE applicant=? AND revision=?",
                          (row["applicant"],row["revision"])).fetchone()


def media(db,row):
    found=job(db,row)
    if found and found["state"]=="ready":
        selected=json.loads(found["request"])
        return dict(avatar_id=found["avatar"],voice_id=selected["voice_id"],avatar_model=selected["avatar_model"])


def _worker_mode(db,applicant):
    from . import org_voice_access
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_voice_grants'").fetchone():
        return ""
    grant=db.execute("SELECT seat FROM org_voice_grants WHERE applicant=?",(applicant,)).fetchone()
    return org_voice_access._mode(grant[0]) if grant else ""


def _compatible(db,choice,target,founder=None):
    # The configured Studio-hosted renderer must actually be in the creating
    # Anam organization. A worker-owned renderer uses that worker's own grant.
    # A separately paired Live host is not silently assumed to own the same key.
    worker=_worker_mode(db,target["id"])
    if choice["scope"]=="shared":
        from . import org_voice_access
        shared=(not worker and not os.getenv("STUDIO_LIVE_OPERATOR") or
                org_voice_access.explicit_studio(db,target))
        return (shared and choice["organization"]==os.getenv("STUDIO_ANAM_RENDER_ORG")
                and (founder is None or choice["operator"]==founder["public_key"]))
    return bool(worker=="worker" and choice["operator"]==target["public_key"])


def approved_media(db,row):
    found=job(db,row)
    if found and found["state"]=="ready":
        choice=json.loads(found["request"])
        target=db.execute("SELECT * FROM org_arrivals WHERE id=?",(row["applicant"],)).fetchone()
        if target and _grant(choice) and _compatible(db,choice,target):
            return dict(media(db,row),appearance_digest=row["sha256"],appearance_revision=str(row["revision"]))


def view(db,row,now=None):
    if found:=job(db,row):
        selected=json.loads(found["request"])
        state=found["state"]
        target=db.execute("SELECT * FROM org_arrivals WHERE id=?",(row["applicant"],)).fetchone()
        if not target or not _grant(selected) or not _compatible(db,selected,target) or state in ("unknown","pending") and found["polls"]>=MAX_POLLS:
            state="blocked"
        elif state in ("requested","busy"):
            grant=_grant(selected,now)
            if not grant or found["attempts"]>=MAX_BUSY or _spent(db,selected["grant"])>=grant["limit"]:
                state="blocked"
        return dict(request=selected,state=state,name=found["name"],avatar=found["avatar"],
                    next_at=found["next_at"],attempt=found["attempts"])


def _spent(db,key):
    return db.execute("SELECT coalesce(sum(charged),0) FROM org_arrival_render_jobs WHERE grant_id=?",
                      (key,)).fetchone()[0] if installed(db) else 0


def _reserved(db,target):
    from . import org_appearance
    if org_appearance._installed(db):
        yield from db.execute("""SELECT p.* FROM org_arrival_appearance p
            JOIN org_arrivals a ON a.id=p.applicant LEFT JOIN org_members m ON m.id=a.member
            WHERE a.batch=? AND p.applicant!=? AND p.state IN ('active','accepted')
            AND (a.state='submitted' OR a.state='placed' AND m.active)""",(target["batch"],target["id"]))


def _duplicate(db,target,row):
    return bool(row and any(other["sha256"]==row["sha256"] for other in _reserved(db,target)))


def _reserved_media(db,target):
    for row in _reserved(db,target):
        pair=media(db,row) or json.loads(row["media"])
        if pair:
            yield pair
        elif pending:=job(db,row):
            yield json.loads(pending["request"])


def _media_conflict(db,target,pair):
    return bool(pair and any(pair.get(k) and pair[k]==other.get(k)
                            for other in _reserved_media(db,target) for k in ("avatar_id","voice_id")))


def options(db,now,founder,target,candidate=None):
    if _duplicate(db,target,candidate):
        return []
    used={pair["voice_id"] for pair in _reserved_media(db,target)}
    return [option(grant,voice,model) for grant in grants()
            if grant["operator"] in (founder["public_key"],target["public_key"])
            and _compatible(db,grant,target,founder)
            and now<grant["expires"] and _spent(db,grant["id"])<grant["limit"]
            for voice in grant["voices"] if voice not in used for model in grant["models"]][:16]


def request(db,now,founder,target,row,choice):
    if json.loads(row["media"]) or choice not in options(db,now,founder,target,row):
        raise store.Conflict("Choose an available approved appearance provider.")
    install(db)
    from . import org_arrivals
    workspace=wire._public(org_arrivals._signer(db))
    # No names or prompt text transmitted to the provider; enough entropy to
    # recover one exact operation without repeating a billed creation.
    name="Studio-"+digest([workspace,target["reference"],row["revision"],row["asset"],choice])[:36]
    db.execute("""INSERT INTO org_arrival_render_jobs(applicant,revision,asset,sha256,grant_id,request,name,state,next_at)
                  VALUES(?,?,?,?,?,?,?,'requested',?)""",
               (target["id"],row["revision"],row["asset"],row["sha256"],choice["grant"],encode(choice),name,now))


def exchange(db,now,caller,target,row,action,data):
    found=job(db,row)
    if not found or row["state"] not in ("accepted","active"):
        raise store.Conflict("Review the exact image before provisioning.")
    choice=json.loads(found["request"])
    if caller["public_key"]!=choice["operator"]:
        raise PermissionError()
    if found["asset"]!=row["asset"] or found["sha256"]!=row["sha256"]:
        raise store.Conflict("The reviewed source changed.")
    state=found["state"]
    key=(target["id"],row["revision"])
    if action in ("render-next","render-inspect"):
        allowed=_grant(choice) if action=="render-inspect" else _grant(choice,now)
        if target["state"]!="placed" or not allowed or not _compatible(db,choice,target):
            return dict(action="hold",render=view(db,row,now))
        if state in ("requested","busy") and action=="render-next":
            grant=_grant(choice,now)
            if _media_conflict(db,target,choice):
                return dict(action="hold",render=view(db,row,now))
            if (_duplicate(db,target,row) or found["attempts"]>=MAX_BUSY
                    or _spent(db,choice["grant"])>=grant["limit"]):
                return dict(action="hold",render=view(db,row,now))
            if found["next_at"]<=now:
                # Commit uncertainty BEFORE sending the one create permission.
                # A lost answer or worker restart never gives out a new one.
                db.execute("""UPDATE org_arrival_render_jobs SET state='unknown',charged=1,
                           attempts=attempts+1,next_at=? WHERE applicant=? AND revision=?""",(now+POLL,*key))
                return dict(action="create",render=view(db,row,now))
        elif state in ("unknown","pending") and found["next_at"]<=now and (found["polls"]<MAX_POLLS or action=="render-inspect"):
            # An idempotent read may recover lost provider replies. No create.
            delay=min(120,POLL*(1+found["polls"]//4))
            db.execute("UPDATE org_arrival_render_jobs SET next_at=?,polls=polls+1 WHERE applicant=? AND revision=?",
                       (now+delay,*key))
            return dict(action="inspect",render=view(db,row,now))
        return dict(action="hold",render=view(db,row,now))
    if action!="render-result":
        raise store.Conflict("The paying provider approval changed.")
    # Settlement of an already reserved operation can survive grant withdrawal.
    # The current rendering and dispatch checks still refuse new work/activation.
    if (type(data.get("attempt")) is not int or data.get("attempt")!=found["attempts"] or not found["attempts"]
            or data.get("name")!=found["name"] or data.get("sha256")!=found["sha256"]):
        raise store.Conflict("Use the original reserved appearance operation.")
    result=data.get("result")
    avatar=data.get("avatar","")
    pixels=data.get("pixels","")
    if result=="busy":
        if avatar or pixels or found["avatar"] or state not in ("unknown","busy") or found["next_at"]<=now:
            raise store.Conflict("Only a definitive no-job response can release a reservation.")
        if state=="unknown":
            db.execute("""UPDATE org_arrival_render_jobs SET state='busy',charged=0,next_at=?
                       WHERE applicant=? AND revision=?""",(now+BUSY,*key))
    elif result=="unknown":
        if avatar or pixels or state not in ("unknown","pending"):
            raise store.Conflict("Keep the original uncertain provider operation.")
    elif result in ("pending","ready","blocked"):
        if ((avatar and not _avatar(avatar)) or result in ("pending","ready") and not avatar
                or found["avatar"] and avatar!=found["avatar"]
                or state not in ("unknown","pending",result)
                or (result=="ready")!=bool(pixels) or pixels and not wire._hex(pixels,64)
                or found["pixels"] and pixels!=found["pixels"]):
            raise store.Conflict("Keep the exact confirmed provider identity.")
        if state!=result:
            db.execute("""UPDATE org_arrival_render_jobs SET state=?,avatar=?,pixels=?,next_at=?
                          WHERE applicant=? AND revision=?""",(result,avatar,pixels,now+POLL,*key))
    else:
        raise ValueError("Choose the exact provider result.")
    return view(db,row,now)
