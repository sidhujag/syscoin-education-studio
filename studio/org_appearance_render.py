"""Approved provider jobs for reviewed appearance revisions. No provider network in Studio."""
import json
import os
import re
from . import agent_arrival as wire, client_live, org_store as store
from .agent_store import digest, encode, identifier

POLL=30
BUSY=5
MAX_BUSY=3
MAX_POLLS=30


def _policy(value,actor):
    """A target's signed public offer, never a credential or local payer grant."""
    if value is None:
        return
    if (not isinstance(value,dict)
            or set(value)!={"id","operator","organization","voices","models","limit","expires","scope"}
            or not identifier(value["id"]) or value["operator"]!=actor
            or not _id(value["organization"]) or value["scope"]!="worker"
            or type(value["limit"]) is not int or not 1<=value["limit"]<=1000
            or type(value["expires"]) is not int or value["expires"]<=0
            or not isinstance(value["voices"],list) or not 1<=len(value["voices"])<=16
            or any(not _id(v) for v in value["voices"]) or len(set(value["voices"]))!=len(value["voices"])
            or not isinstance(value["models"],list) or not 1<=len(value["models"])<=16
            or any(not _id(v) for v in value["models"]) or len(set(value["models"]))!=len(value["models"])):
        raise ValueError("Use bounded worker-owned public renderer terms.")


def _declared(db,target):
    if db.table_exists("org_arrival_render_policy"):
        return db.execute("SELECT * FROM org_arrival_render_policy WHERE applicant=%s",
                          (target["id"],)).fetchone()


def declaration(db,target):
    if row:=_declared(db,target):
        return dict(revision=row["revision"],policy_revision=row["policy_revision"],policy=json.loads(row["policy"]),
                    inventory=json.loads(row["inventory"]))
    return dict(revision=0,policy_revision=0,policy=None,inventory=[])


def capability_pin(db,target,candidate,media):
    # Adding an unrelated future face must not withdraw the current call.
    # Removing and re-adding this exact pair does require fresh readiness.
    row=_declared(db,target)
    if row:
        if job(db,candidate):
            return row["policy_revision"]
        return json.loads(row["inventory_pins"]).get(digest(media))


def declare(db,caller,target,data):
    """Current agent may announce, replace or withdraw its own public capability."""
    from . import client_live
    if caller["id"]!=target["id"] or target["state"]!="placed":
        raise PermissionError()
    current=declaration(db,target)
    if set(data)=={"action"}:
        return current
    if (set(data)!={"action","previous","policy","inventory"} or type(data["previous"]) is not int
            or not 0<=data["previous"]<2**53-1 or not isinstance(data["inventory"],list)
            or len(data["inventory"])>16):
        raise ValueError("Review your current renderer capability.")
    _policy(data["policy"],target["public_key"])
    for pair in data["inventory"]:
        if (not isinstance(pair,dict) or not {"appearance_digest","appearance_revision"}<=pair.keys()
                or client_live.profiles(encode({"assigned":pair}))!={"assigned":pair}):
            raise ValueError("Use public rendering identities only.")
    if len({client_live.media_id(pair) for pair in data["inventory"]})!=len(data["inventory"]):
        raise ValueError("Choose distinct inventory identities.")
    same=(current["policy"],current["inventory"])==(data["policy"],data["inventory"])
    if same and data["previous"]==current["revision"]-1 and current["revision"]:
        return current  # Exact replay after a lost signed reply.
    if data["previous"]!=current["revision"]:
        raise store.Conflict("Review your current renderer capability.")
    if same:
        return current
    next_value=dict(policy=data["policy"],inventory=data["inventory"],revision=current["revision"]+1,
                    policy_revision=current["policy_revision"]+int(current["policy"]!=data["policy"]))
    old=_declared(db,target)
    previous_pins=json.loads(old["inventory_pins"]) if old else {}
    pins={key:previous_pins.get(key,next_value["revision"])
          for key in (digest(pair) for pair in next_value["inventory"])}
    db.execute("""INSERT INTO org_arrival_render_policy VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(applicant)
               DO UPDATE SET revision=excluded.revision,policy_revision=excluded.policy_revision,
               policy=excluded.policy,inventory=excluded.inventory,inventory_pins=excluded.inventory_pins""",
               (target["id"],next_value["revision"],next_value["policy_revision"],
                encode(next_value["policy"]),encode(next_value["inventory"]),encode(pins)))
    return next_value


def inventory(db,target,revision):
    return [pair for pair in declaration(db,target)["inventory"]
            if pair["appearance_revision"]==str(revision)]


def _id(v):
    return isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}",v)


def _avatar(v):
    return isinstance(v,str) and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",v)


def option(grant,voice,model,revision):
    return dict(provider="anam",grant=grant["id"],operator=grant["operator"],organization=grant["organization"],
                voice_id=voice,avatar_model=model,scope=grant["scope"],limit=grant["limit"],expires=grant["expires"],
                terms=digest(grant),capability_revision=revision)


def _grant(db,target,choice,now=None):
    current=declaration(db,target)
    row=current["policy"]
    if (row and choice.get("grant")==row["id"] and choice.get("operator")==row["operator"]
            and choice.get("organization")==row["organization"] and choice.get("voice_id") in row["voices"]
            and choice.get("avatar_model") in row["models"] and choice.get("provider")=="anam"
            and choice.get("scope")==row["scope"]
            and (now is None or (choice==option(row,choice["voice_id"],choice["avatar_model"],current["policy_revision"])
                                 and now<row["expires"]))):
        return row


def installed(db):
    return db.table_exists("org_arrival_render_jobs")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_render_policy(
               applicant BIGINT PRIMARY KEY REFERENCES org_arrivals(id),revision BIGINT NOT NULL,
               policy_revision BIGINT NOT NULL,policy TEXT NOT NULL,inventory TEXT NOT NULL,
               inventory_pins TEXT NOT NULL)""")
    # A durable charge reservation survives replacement/retirement of an appearance.
    # No cascading delete can restore the provider allowance.
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_render_jobs(
        applicant BIGINT NOT NULL, revision BIGINT NOT NULL, asset TEXT NOT NULL, sha256 TEXT NOT NULL,
        grant_id TEXT NOT NULL, request TEXT NOT NULL, name TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL, attempts BIGINT NOT NULL DEFAULT 0, charged INTEGER NOT NULL DEFAULT 0,
        polls BIGINT NOT NULL DEFAULT 0,
        avatar TEXT NOT NULL DEFAULT '', pixels TEXT NOT NULL DEFAULT '', next_at BIGINT NOT NULL,
        PRIMARY KEY(applicant,revision))""")


def job(db,row):
    if row and installed(db):
        return db.execute("SELECT * FROM org_arrival_render_jobs WHERE applicant=%s AND revision=%s",
                          (row["applicant"],row["revision"])).fetchone()


def _job_media(found):
    if found and found["state"]=="ready":
        selected=json.loads(found["request"])
        return dict(avatar_id=found["avatar"],voice_id=selected["voice_id"],avatar_model=selected["avatar_model"])


def media(db,row):
    return _job_media(job(db,row))


def _worker_mode(db,applicant):
    from . import org_voice_access
    if os.getenv("STUDIO_SHARED_VOICE")!="1" or not db.table_exists("org_voice_grants"):
        return ""
    grant=db.execute("SELECT seat FROM org_voice_grants WHERE applicant=%s",(applicant,)).fetchone()
    if grant:
        mode=org_voice_access._mode(grant[0])
        target=db.execute("SELECT * FROM org_arrivals WHERE id=%s",(applicant,)).fetchone()
        if mode in org_voice_access._WORKER_MODES:
            route=org_voice_access._connection(mode)
            if route!="unavailable" and target and grant[0]==org_voice_access._seat(db,target,route,mode):
                return mode
    return ""


def _compatible(db,choice,target,founder=None):
    # Studio approves the exact rendering operation; only the target's
    # own worker may reserve it against its locally configured provider.
    return bool(choice["scope"]=="worker" and choice["operator"]==target["public_key"]
                and _worker_mode(db,target["id"]))


def approved_media(db,row):
    found=job(db,row)
    if found and found["state"]=="ready":
        choice=json.loads(found["request"])
        target=db.execute("SELECT * FROM org_arrivals WHERE id=%s",(row["applicant"],)).fetchone()
        if target and _grant(db,target,choice) and _compatible(db,choice,target):
            return dict(media(db,row),appearance_digest=row["sha256"],appearance_revision=str(row["revision"]))


def view(db,row,now=None):
    if found:=job(db,row):
        selected=json.loads(found["request"])
        state=found["state"]
        target=db.execute("SELECT * FROM org_arrivals WHERE id=%s",(row["applicant"],)).fetchone()
        if not target or not _grant(db,target,selected) or not _compatible(db,selected,target) or state in ("unknown","pending") and found["polls"]>=MAX_POLLS:
            state="blocked"
        elif state in ("requested","busy"):
            grant=_grant(db,target,selected,now)
            if not grant or found["attempts"]>=MAX_BUSY or _spent(db,target,selected["grant"])>=grant["limit"]:
                state="blocked"
        return dict(request=selected,state=state,name=found["name"],avatar=found["avatar"],
                    next_at=found["next_at"],attempt=found["attempts"])


def _spent(db,target,key):
    # Agent-local policy IDs need not be globally unique. Never let another
    # worker consume this actor's allowance by choosing the same ID.
    return db.execute("""SELECT coalesce(sum(j.charged),0)::bigint FROM org_arrival_render_jobs j
        JOIN org_arrivals a ON a.id=j.applicant WHERE a.public_key=%s AND j.grant_id=%s""",
        (target["public_key"],key)).fetchone()[0] if installed(db) else 0


def _reserved(db,target,*,jobs=False):
    from . import org_appearance
    if org_appearance._installed(db):
        columns,join = "p.*",""
        if jobs:
            if installed(db):
                columns="p.media,j.state,j.request,j.avatar"
                join=" LEFT JOIN org_arrival_render_jobs j ON j.applicant=p.applicant AND j.revision=p.revision"
            else:
                columns="p.media,NULL::text AS state,NULL::text AS request,NULL::text AS avatar"
        yield from db.execute(f"""SELECT {columns} FROM org_arrival_appearance p
            JOIN org_arrivals a ON a.id=p.applicant LEFT JOIN org_members m ON m.id=a.member{join}
            WHERE a.batch=%s AND p.applicant!=%s AND p.state IN ('active','accepted')
            AND (a.state='submitted' OR a.state='placed' AND m.active=1)""",(target["batch"],target["id"]))


def _duplicate(db,target,row):
    return bool(row and any(other["sha256"]==row["sha256"] for other in _reserved(db,target)))


def _reserved_media(db,target):
    # The signed renderer paths use exclusive admission. A repeatable reader
    # can use the same exact revision join; scoped callers keep fresh reads.
    joined = db.repeatable_snapshot or db.write and not db.scoped
    for row in _reserved(db,target,jobs=joined):
        pair=(_job_media(row) if joined else media(db,row)) or json.loads(row["media"])
        if pair:
            yield pair
        elif joined:
            if row["request"] is not None:
                yield json.loads(row["request"])
        elif pending:=job(db,row):
            yield json.loads(pending["request"])


def _media_conflict(db,target,pair):
    return bool(pair and any(client_live.provider(pair)==client_live.provider(other) and pair.get(k) and pair[k]==other.get(k)
                            for other in _reserved_media(db,target) for k in ("avatar_id","voice_id")))


def options(db,now,founder,target,candidate=None):
    if _duplicate(db,target,candidate):
        return []
    declared=declaration(db,target)
    grant=declared["policy"]
    if not grant or not _compatible(db,grant,target,founder) or now>=grant["expires"] or _spent(db,target,grant["id"])>=grant["limit"]:
        return []
    used={pair["voice_id"] for pair in _reserved_media(db,target) if client_live.provider(pair)=="anam"}
    return [option(grant,voice,model,declared["policy_revision"]) for voice in grant["voices"] if voice not in used
            for model in grant["models"]][:16]

def request(db,now,founder,target,row,choice):
    if json.loads(row["media"]) or choice not in options(db,now,founder,target,row):
        raise store.Conflict("Choose an available approved appearance provider.")
    from . import org_arrivals
    workspace=wire._public(org_arrivals._signer(db))
    # No names or prompt text transmitted to the provider; enough entropy to
    # recover one exact operation without repeating a billed creation.
    name="Studio-"+digest([workspace,target["reference"],row["revision"],row["asset"],choice])[:36]
    db.execute("""INSERT INTO org_arrival_render_jobs(applicant,revision,asset,sha256,grant_id,request,name,state,next_at)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,'requested',%s)""",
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
        allowed=_grant(db,target,choice) if action=="render-inspect" else _grant(db,target,choice,now)
        if target["state"]!="placed" or not allowed or not _compatible(db,choice,target):
            return dict(action="hold",render=view(db,row,now))
        if state in ("requested","busy") and action=="render-next":
            grant=_grant(db,target,choice,now)
            if _media_conflict(db,target,choice):
                return dict(action="hold",render=view(db,row,now))
            if (_duplicate(db,target,row) or found["attempts"]>=MAX_BUSY
                    or _spent(db,target,choice["grant"])>=grant["limit"]):
                return dict(action="hold",render=view(db,row,now))
            if found["next_at"]<=now:
                # Commit uncertainty BEFORE sending the one create permission.
                # A lost answer or worker restart never gives out a new one.
                db.execute("""UPDATE org_arrival_render_jobs SET state='unknown',charged=1,
                           attempts=attempts+1,next_at=%s WHERE applicant=%s AND revision=%s""",(now+POLL,*key))
                return dict(action="create",render=view(db,row,now))
        elif state in ("unknown","pending") and found["next_at"]<=now and (found["polls"]<MAX_POLLS or action=="render-inspect"):
            # An idempotent read may recover lost provider replies. No create.
            delay=min(120,POLL*(1+found["polls"]//4))
            db.execute("UPDATE org_arrival_render_jobs SET next_at=%s,polls=polls+1 WHERE applicant=%s AND revision=%s",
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
        # The original attempt and no-job result are the receipt, not
        # the scheduling deadline. A lost acknowledgement can arrive late.
        if avatar or pixels or found["avatar"] or state not in ("unknown","busy"):
            raise store.Conflict("Only a definitive no-job response can release a reservation.")
        if state=="unknown":
            db.execute("""UPDATE org_arrival_render_jobs SET state='busy',charged=0,next_at=%s
                       WHERE applicant=%s AND revision=%s""",(now+BUSY,*key))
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
            db.execute("""UPDATE org_arrival_render_jobs SET state=%s,avatar=%s,pixels=%s,next_at=%s
                          WHERE applicant=%s AND revision=%s""",(result,avatar,pixels,now+POLL,*key))
    else:
        raise ValueError("Choose the exact provider result.")
    return view(db,row,now)
