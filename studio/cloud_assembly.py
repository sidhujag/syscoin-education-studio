"""Signed independent team admission, shared access and scoped resource exchange."""
from hashlib import sha256
import hmac
import json
import time

from . import cloud_vault, org_arrivals, org_shared_work, org_store as store
from .pg_store import controls

_CHANGED = "The roster, worker or approval changed. Refresh the team before trying again."
_TABLE = """CREATE TABLE IF NOT EXISTS org_assembly(
    batch TEXT PRIMARY KEY, state TEXT NOT NULL, created INTEGER NOT NULL, version INTEGER NOT NULL,
    roster TEXT NOT NULL, build TEXT NOT NULL, model TEXT NOT NULL, revision INTEGER NOT NULL,
    cap INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, turn INTEGER, lease TEXT NOT NULL DEFAULT '',
    deadline INTEGER NOT NULL DEFAULT 0, issue TEXT NOT NULL DEFAULT '', plan TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '', reorganize INTEGER NOT NULL DEFAULT 0,
    considered INTEGER NOT NULL DEFAULT 0, synced INTEGER NOT NULL DEFAULT 0,
    activity TEXT NOT NULL DEFAULT '')"""


def current(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_assembly'").fetchone():
        return db.execute("SELECT * FROM org_assembly ORDER BY created DESC,rowid DESC LIMIT 1").fetchone()


def _people(db):
    # Transfer public biographies alone. The applicant identity controls its
    # own keys, instructions and memories in a separate personal store.
    return [dict(member=key,name=name,role=role,region=region or "Global",
                 qualifications=interests or role,introduction=style or interests or name)
            for key,name,role,region,style,interests in db.execute("""SELECT id,name,role,region,personality,interests
            FROM org_members m WHERE active AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)
            ORDER BY id""")]


def _sharing(service,db,row):
    ctl=store.settings(db)
    state=org_shared_work.summary(db,ctl)
    editable=not ctl["enabled"] and not db.execute(
        "SELECT 1 FROM org_turns WHERE status IN ('preparing','working')").fetchone()
    available=bool(row and row["state"]=="active")
    # No model account, replacement roster or paid call is needed for
    # owner-authorized exchange. Pending formation has its own consent.
    path=service.swarm.db_path
    namespace=path.record_namespace if hasattr(path,"record_namespace") else str(path)
    data=store.compact(["access",namespace,
                        row["batch"] if row else "",ctl["version"],state])
    preview=hmac.new(cloud_vault._material(service.config.encryption),data.encode(),sha256).hexdigest()
    return dict(state,can_change=available,can_edit_goal=bool(available and editable),
                preview=preview if available else "")


def _access(service,db,now,old,data):
    access=old["access"]
    if (set(data)!={"action","preview","enabled","goal"} or type(data["enabled"]) is not bool
            or not access["can_change"] or not isinstance(data["preview"],str)
            or not data["preview"].isascii() or not hmac.compare_digest(data["preview"],access["preview"])):
        raise store.Conflict("Refresh shared work before changing it.")
    goal=store.clean(data["goal"],1200,"shared goal")
    if goal!=access["goal"] and (not data["enabled"] or not access["can_edit_goal"]):
        raise store.Conflict("Open shared work before changing its goal.")
    if (access["explicit"] and data["enabled"]==access["enabled"] and goal==access["goal"]):
        return old
    org_shared_work.change(db,now,goal,data["enabled"])
    return _status(service,db,now)

def _status(service,db,now):
    from . import cloud_email_invites, org_founder, org_peer_compute
    row=current(db)
    if not row or row["state"]!="active":
        raise store.Conflict("This Studio requires its signed independent founder.")
    batch=row["batch"]
    counts=db.execute("""SELECT count(*) FILTER(WHERE submitted>0),
        count(*) FILTER(WHERE state='placed'),count(*) FILTER(WHERE state='declined'),
        count(*) FILTER(WHERE state='submitted') FROM org_arrivals WHERE batch=?""",(batch,)).fetchone()
    result=dict(state="active",batch=batch,independent=True,placed=len(_people(db)),
                access=_sharing(service,db,row),invite=bool(store.settings(db)["staffing"]),
                email=cloud_email_invites.status(service,db,now,batch),
                compute=org_peer_compute.owner(db,now,deployment=service.config.deployment))
    result.update(zip(("submitted","placed","declined","pending"),counts))
    result["placed"]=len(_people(db))
    org_founder.status(db,now,result)
    return result


def status(service):
    with store.database(service.swarm.db_path) as db:
        return _status(service,db,int(time.time()))


def change(service,data,*,authorize,authorize_commit=None):
    """Only the signed founder/team access, invitations and scoped resources."""
    with controls(service.pool) as pg:
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(time.time())
            if authorize() is not True:
                raise PermissionError()
            result = _change(service, db, now, data)
            # A logout, rotation or expired freshness during an invitation,
            # succession or control edit must not commit the staged grants.
            # All work below is local transactional state; SMTP runs later.
            if authorize() is not True:
                raise PermissionError()
        # On the hosted store, serialization and block persistence have
        # finished but controls still owns the outer PostgreSQL transaction.
        # Serialize the exact owner session with that durable commit.
        if authorize_commit is not None and authorize_commit(pg) is not True:
            raise PermissionError()
        return result


def _change(service, db, now, data):
    from . import app_resources
    action=data.get("action")
    if action in app_resources.SETTINGS:
        receipt=app_resources.control(db,now,data,deployment=service.config.deployment)
        extra={"inspection":receipt} if action=="compute_inspect" else {}
        return dict(_status(service,db,now),**extra)
    old=_status(service,db,now)
    if old.get("founder_pending"):
        from . import org_founder
        result=org_founder.change(service,db,now,old,data)
        return dict(_status(service,db,now),**result)
    if action in ("succession_invite","succession_revoke"):
        from . import org_founder
        result=org_founder.succession_change(db,now,old,data)
        return dict(_status(service,db,now),**result)
    if "founder" in data or "founder_revision" in data:
        raise store.Conflict(_CHANGED)
    if action=="access":
        return _access(service,db,now,old,data)
    from . import cloud_email_invites
    if action in cloud_email_invites.ACTIONS:
        return cloud_email_invites.change(service,db,now,old,data)
    if action=="invite" and set(data)=={"action","batch"}:
        if not old["invite"] or data["batch"]!=old["batch"]:
            raise store.Conflict(_CHANGED)
        return dict(invitation=org_arrivals.invite(db,now,batch=old["batch"]),expires=now+org_arrivals.TTL)
    raise ValueError("Choose a shared access or invitation action.")

def _shared_topic(db, now, request, *, media=None):
    """A read-only preflight. The final exchange must still verify the signed request."""
    from . import agent_history, org_agent_library, org_arrival_mail, org_peer_dialogue, org_peer_resources
    fields, _, _ = org_arrivals._verified(db, request)
    team = current(db)
    if not team or team["state"] != "active":
        return ""
    row = db.execute("""SELECT * FROM org_arrivals WHERE reference=? AND batch=?
        AND identity=? AND public_key=? AND serial<? AND sponsor='' AND state='placed'""",
        (fields["reference"], team["batch"], fields["identity"], fields["public_key"], fields["serial"])).fetchone()
    if not row or org_arrivals._state(db, row) != "placed":
        return ""
    actor, action, data = row["member"], fields["action"], fields["data"]
    scope, grants = org_agent_library._access(db, now, actor)
    permit = grants["knowledge"]
    if not permit or scope._arrivals.get(actor) != (fields["identity"], fields["reference"], "placed"):
        return ""
    query = agent_history.topic(action, data)
    if query.startswith("@") or not org_peer_dialogue.reference_safe(query):
        return ""
    if action == "resource":
        if (set(data) != {"action", "grant", "purpose", "query", "ids"}
                or data["grant"] != permit or data["ids"] != []):
            return ""
        org_peer_resources._purpose(data["purpose"])
    elif db.execute("""SELECT 1 FROM org_turns WHERE member_id=? AND deadline>?
            AND status IN ('preparing','working')""", (actor, now)).fetchone():
        return ""
    if action in ("history", "poll"):
        data, _ = agent_history.verify_intent(request)
    if action in ("poll", "deliver"):
        expected = {"event", "source", "lookup"}
        if action == "deliver":
            expected.update(("body", "check"))
            if "recall" in data:
                expected.update(("recall", "recall_check"))
        if set(data) != expected:
            return ""
        if action == "deliver":
            if not org_arrivals._hex(data["check"], 64):
                return ""
            body = org_arrival_mail._text(data["body"], 1200, optional=True)
        who = store.member(db, actor)
        event = store.integer(data["event"], 1, 2**63-1, "a message")
        msg = org_arrival_mail._question(db, now, who, row, org_shared_work.access(db), event, data, media=media)
        context = dict(you={"id":actor}, messages=[msg])
        if (msg["sender"] != "owner" or msg["kind"] != "message"
                or org_peer_dialogue._scope(db, who, context, now) != "owner"):
            return ""
        if action == "deliver" and "recall" in data:
            from . import org_arrival_context
            org_arrival_context.check_recall(db, now, who, row, msg, data, body, media=media)
    return query


def _query_vector(service, request):
    from . import agent_history, org_agent_library, org_arrival_media
    try:
        if request.get("action")=="voice" and set(request.get("data",{}))=={"ticket","tool"}:
            from . import cloud_voice, cloud_provider, client_dialogue
            data=request["data"]
            if data["tool"].get("name")!="search_studio":
                return None
            query=json.loads(data["tool"]["arguments"],object_pairs_hook=cloud_provider._unique)["query"]
            if not isinstance(query,str) or not client_dialogue._safe(query) or client_dialogue.confidential(query):
                return None
            query=store.clean(query,300,"search terms")
            with store.database(service.swarm.db_path) as db:
                applicant,_,_,_=org_arrivals.application(db,request)
                cloud_voice.worker_call(db,service,applicant,int(time.time()),data["ticket"])
            index=getattr(service.swarm,"org_index",None) or cloud_voice._voice_index()
            return index.query(query) if index is not None else None
        # Ordinary mail, filters and exact references need no extra transaction.
        topic = agent_history.topic(request.get("action"), request.get("data"))
        if not topic or org_agent_library.citation(topic.removeprefix("@guides:").strip()):
            return None
        with store.database(service.swarm.db_path) as db:
            query = _shared_topic(db, int(time.time()), request,
                                  media=org_arrival_media.Previews(service.swarm.db_path, request.get("data")))
    except (ValueError,TypeError,KeyError,AttributeError):
        # Let the normal exchange handle denials and committed receipt retries.
        return None
    if not query:
        return None
    try:
        # Loading and encoding must never hold a workspace connection or lock.
        index = getattr(service.swarm, "org_index", None)
        if index is None:
            from . import cloud_voice
            index = cloud_voice._voice_index()
        return index.query(query) if index is not None else None
    except Exception:
        return None  # Local encoding is optional. Keep lexical search available.


def exchange(service,request):
    from functools import partial
    from . import cloud_email_invites, org_arrival_mail, org_arrival_media
    if not isinstance(request,dict):
        raise ValueError()
    if request.get("action") == "apps":
        from . import cloud_apps
        return cloud_apps.signed(service, request)
    vector = _query_vector(service, request)
    with store.database(service.swarm.db_path,write=not org_arrivals.read_only(request)) as db:
        row=current(db)
        if not row or row["state"]!="active":
            raise ValueError()
        media = org_arrival_media.Previews(service.swarm.db_path, request.get("data"))
        return cloud_email_invites.exchange(service,db,int(time.time()),row["batch"],request,
                                            handler=partial(org_arrival_mail.handle,media=media,service=service),
                                            vector=vector)


async def endpoint(request,get_service):
    """Server-to-server, signed by the applying identity. Never authorize via a portal session."""
    from starlette.concurrency import run_in_threadpool
    from .cloud import _invalid, _unique, error, response
    header=request.headers
    if (request.method!="POST" or request.query_params.multi_items()!=[("op","arrival")]
            or len(header.getlist("host"))!=1 or any(name in header for name in
                ("cookie","authorization","origin","x-studio-request","sec-fetch-site"))):
        return error(403,"Use the agent client.")
    if (header.getlist("content-encoding") not in ([],["identity"])
            or len(header.getlist("content-type"))!=1
            or header["content-type"].split(";")[0].lower().strip()!="application/json"):
        return error(415,"Use an uncompressed JSON request.")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>32768:
            return error(413,"Request too large.")
        raw.extend(chunk)
    try:
        packet=json.loads(raw.decode("utf-8"),parse_constant=_invalid,object_pairs_hook=_unique)
        if not isinstance(packet,dict):
            raise ValueError()
    except (ValueError,RecursionError):
        return error(400,"Invalid request.")
    try:
        service=await run_in_threadpool(get_service)
        if "https://"+header["host"].lower() not in (service.config.origin,service.config.alias):
            return error(403,"Use the original Studio address.")
        return response(await run_in_threadpool(exchange,service,packet))
    except store.Conflict:
        return error(409,"Check your current Studio placement.")
    except (ValueError,RecursionError,PermissionError,TypeError):
        return error(403,"Check the signed request and original application.")
    except Exception:
        return error(503,"Studio is unavailable.")
