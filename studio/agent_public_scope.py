"""A temporary releasable context within the same bounded personal turn.

An entry selects a registered public capability, not text from the private
model. Only public source pins and results produced inside the scope carry
forward. A proposal is a signed upload for founder review; it does not
activate an appearance or provision a renderer.
"""
import json
import re

from . import agent_inference as ai, agent_local, agent_owned_actions
from .agent_store import digest, encode

# A host-reviewed capability contract determines its needed owned adapter,
# releasable source and signed action. No generic model-supplied endpoint.
REQUIREMENTS={"appearance_propose":"image_edit"}
ACTIONS=tuple(REQUIREMENTS)


def compatible(public,owned):
    return all(REQUIREMENTS.get(action) in owned for action in public)


def owned_sources(public):
    return {REQUIREMENTS[public["kind"]]:public["source"]}


def history(db,goal):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_scopes'").fetchone():
        row=db.execute("SELECT * FROM agent_public_scopes WHERE goal=?",(goal,)).fetchone()
        if row:
            return dict(kind=row["kind"],begin=row["begin"],source=json.loads(row["source"]),
                        end=row["end"],result=json.loads(row["result"]) if row["result"] else None)


def scope(db,goal):
    record=history(db,goal)
    return {k:record[k] for k in ("kind","begin","source")} if record and record["end"] is None else None


def leave(db,goal,step,result):
    saved=db.execute("SELECT return_route,return_effort FROM agent_public_scopes WHERE goal=? AND end IS NULL",(goal,)).fetchone()
    if not saved or not db.execute("""UPDATE agent_public_scopes SET end=?,result=?,preview=X''
            WHERE goal=? AND end IS NULL""",(step,encode(result),goal)).rowcount:
        raise ValueError("Check the current public scope.")
    # Public model routing does not change which private provider was selected
    # for the original objective before this temporary capability detour.
    db.execute("UPDATE agent_goal_loops SET route=?,effort=? WHERE goal=?",(*saved,goal))


def edit_compatible(capability):
    from .appearance_bytes import SIDE
    return capability.get("size")==f"{SIDE}x{SIDE}"


def allows_owned(public,item):
    return (item.get("owned")==REQUIREMENTS[public["kind"]] and edit_compatible(item["capability"]))


def source_current(db,actor,public):
    from . import agent_image
    return agent_image._source_current(db,actor,public["source"])


def visuals_allowed(db,actor,route):
    row=db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=? AND private=1",(actor,route)).fetchone()
    return bool(row and route.startswith("openai:") and "public_visuals" in json.loads(row["tools"]) and ai._ready(db,row))


def entry(db,actor,config,route,sources,remaining,remaining_money,*,after=(0,0)):
    # Entry, one model/edit pair, model/reviewed proposal pair and final model.
    source=(sources or {}).get("public:image_edit")
    caps=agent_owned_actions.capabilities(db,actor,config,available=True,selected_route=route,after=after)
    if (remaining<6 or "appearance_propose" not in config.get("public_actions",[]) or not source
            or not visuals_allowed(db,actor,route) or not any(c["reserve_micros"]<=remaining_money and edit_compatible(c) for c in caps)):
        return {}
    grant=db.execute("SELECT calls FROM agent_model_grants WHERE actor=? AND route=?",(actor,route)).fetchone()
    used,_,_=ai._window(db,config["payer"],agent_local.now())
    if not grant or grant["calls"] is not None and grant["calls"]-used-after[0]<5:
        return {}
    return {"scope:1":dict(public_scope="appearance_propose",source=source)}


def review_sources(offer):
    return {"public:"+REQUIREMENTS[item["public_scope"]]:item["source"]
            for item in offer["methods"].values() if item.get("public_scope") in REQUIREMENTS}


def verify_entry(db,actor,config,route,item):
    from . import agent_image
    return (item.get("public_scope")=="appearance_propose" and "appearance_propose" in config.get("public_actions",[])
            and visuals_allowed(db,actor,route)
            and item["source"]["kind"]=="appearance" and agent_image._source_current(db,actor,item["source"]))


def start(db,goal,step,item,return_route,return_effort):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_public_scopes(
        goal TEXT PRIMARY KEY REFERENCES goals(id), kind TEXT NOT NULL, begin INTEGER NOT NULL, source TEXT NOT NULL,
        preview BLOB NOT NULL DEFAULT X'', end INTEGER, result TEXT NOT NULL DEFAULT '',
        return_route TEXT NOT NULL,return_effort TEXT NOT NULL)""")
    db.execute("""INSERT INTO agent_public_scopes(goal,kind,begin,source,return_route,return_effort)
        VALUES(?,?,?,?,?,?)""",(goal,item["public_scope"],step+1,encode(item["source"]),return_route,return_effort))


def describe_entry(item):
    return dict(name="public_appearance",kind="public_scope",source="own canonical appearance",
                purpose="Consider your own appearance in an isolated public context. No private text crosses; you choose a useful variation or stop. No edit or submission has occurred.")


def objective(public):
    if public["kind"]!="appearance_propose":
        raise ValueError("Use an approved public scope.")
    return "Consider a likeness-preserving variation of your own approved appearance if useful. Decide whether to keep it, refine it, or submit it for the founder's review."


def prepare_preview(agent,goal,public,*,current,fresh):
    """Verify the exact current public source; distinguish proof from outage."""
    from . import agent_image, agent_appearance, agent_arrival
    source=public["source"]
    with agent.store() as db:
        row=db.execute("SELECT preview FROM agent_public_scopes WHERE goal=?",(goal,)).fetchone()
        if not row or not current(db):
            return "held"
        link=agent_arrival._link(db)
        if not link:
            return "held"
        # A locally confirmed signed leave or replacement cannot restore an
        # old scope. Unconfirmed status still requires a fresh observation.
        if (link["state"] in ("left","declined") or (link["workspace"],link["reference"],link["id"])!=
                (source["workspace"],source["reference"],source["application"])):
            return "superseded"
        if link["state"]!="placed":
            return "held"
        cached=bool(row["preview"])
        if cached and not fresh:
            return "ready"  # Exact existing decision receipt, no new model send.
    try:
        transport=agent_owned_actions.ADAPTERS["image_edit"].transport(agent)
        if not transport:
            return "held"
        transport=agent_arrival._bound(transport,source)
        client=agent_appearance.Client(agent,transport)
        try:
            candidate=agent_image._canonical_status(client)
        except (ValueError,OSError,KeyError,TypeError):
            # A denied or missing appearance response is NOT evidence that
            # it was retired. An exact signed own application status can prove it.
            verified=agent_arrival._send(agent,"status",{},transport,observe=True)
            if verified["id"]==source["application"] and verified["state"] in ("left","declined"):
                return "superseded"
            return "held"
        if candidate is None:
            return "superseded"
        if not isinstance(candidate.get("proposed_media"),dict):
            return "held"  # The signed server cannot prove the public CAS contract.
        if any(candidate[k]!=source[k] for k in ("revision","sha256","rights","source")):
            return "superseded"
        if cached:
            # Same verified canonical pin; no pixel fetch needed.
            with agent.store() as db:
                return "ready" if current(db) and source_current(db,agent.actor,public) else "held"
        if not fresh:
            return "held"
        raw=client.read(candidate,observe=True)
        preview=agent_appearance.visual(raw,source["sha256"])
    except (ValueError,OSError,KeyError,TypeError,ImportError):
        return "held"
    with agent.store(write=True) as db:
        if scope(db,goal)!=public or not current(db) or not source_current(db,agent.actor,public):
            return "held"
        db.execute("UPDATE agent_public_scopes SET preview=? WHERE goal=? AND length(preview)=0",(preview.jpeg,goal))
        return "ready"


def proposal(db,actor,goal,config,public,route,assets,remaining,*,review_shape=None):
    # Only an exact same-scope image shown to this deciding model can be
    # proposed. No arbitrary image reference, text, URL or previous private asset.
    from . import agent_image, agent_appearance, client_media
    if not visuals_allowed(db,actor,route):
        raise ValueError("Check the public visual approval.")
    row=db.execute("SELECT preview FROM agent_public_scopes WHERE goal=?",(goal,)).fetchone()
    if not row or not row["preview"]:
        raise ValueError("The original canonical visual is unavailable.")
    original=client_media.PublicVisual(public["source"]["sha256"],row["preview"])
    if review_shape is not None:
        # A prospective quote prices the optional new result preview and
        # proposal contract, never a fabricated asset or actual publication.
        item=dict(public_proposal=public["kind"],asset=dict(sha256=review_shape),
                  source=public["source"],review_route=route,review_generation=config["routes"][route])
        return ({"publish:1":item} if remaining>=3 else {}),(original,)
    if not assets:
        return {},(original,)
    candidate=assets[-1]
    if candidate["sha256"]==public["source"]["sha256"]:
        return {},(original,)
    raw=agent_image._asset(db,actor,candidate["usage_ref"],candidate["sha256"])
    preview=agent_appearance.visual(raw,candidate["sha256"])
    if remaining<3:
        return {},(original,preview)
    item=dict(public_proposal=public["kind"],asset=candidate,source=public["source"],size=len(raw),
              review_route=route,review_generation=config["routes"][route])
    return {"publish:1":item},(original,preview)


def describe_proposal(item):
    return dict(name="appearance_propose",kind="signed_public_candidate",asset=item["asset"]["sha256"],
                purpose="Submit this exact reviewed image for founder review. It will not activate or register a renderer. Your text is not published.")


def verify_proposal(db,actor,config,public,item,assets):
    from . import agent_image
    grant=db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",(actor,item["review_route"])).fetchone()
    return (public and item["public_proposal"]==public["kind"] and public["kind"] in config.get("public_actions",[])
            and grant and grant["generation"]==item["review_generation"]==config["routes"].get(item["review_route"])
            and visuals_allowed(db,actor,item["review_route"])
            and item["source"]==public["source"] and item["asset"] in assets
            and item["asset"]["sha256"]!=item["source"]["sha256"]
            and agent_image._source_current(db,actor,item["source"])
            and len(agent_image._asset(db,actor,item["asset"]["usage_ref"],item["asset"]["sha256"]))==item["size"])


def _row(db,operation):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_operations'").fetchone():
        return db.execute("SELECT * FROM agent_public_operations WHERE operation=?",(operation,)).fetchone()


def expected(db,goal,operation):
    row=_row(db,operation)
    if not row or row["goal"]!=goal or row["state"] not in ("confirmed","superseded"):
        raise ValueError("Check the original signed proposal receipt.")
    value=json.loads(row["result"])
    public=scope(db,goal)
    if not public:
        raise ValueError("The original public scope is unavailable.")
    return value,dict(public_proposal=public["kind"],operation=operation,pin=row["pin"])


def publish(agent,goal,operation,item,*,current):
    """Reserve one exact signed CAS. Recovery only resumes that same upload."""
    from . import agent_appearance, agent_arrival, agent_image
    pin=digest([agent.identity,goal,operation,item])
    with agent.store(write=True) as db:
        if not current(db):
            return dict(state="held",reason="The original public proposal approval changed.")
        db.execute("""CREATE TABLE IF NOT EXISTS agent_public_operations(
            operation TEXT PRIMARY KEY, goal TEXT NOT NULL, pin TEXT NOT NULL, state TEXT NOT NULL, result TEXT NOT NULL)""")
        row=_row(db,operation)
        if row:
            if row["goal"]!=goal or row["pin"]!=pin:
                raise ValueError("Use the original signed proposal.")
            if row["state"]!="unknown":
                return dict(state="completed")
        else:
            db.execute("INSERT INTO agent_public_operations VALUES(?,?,?,'unknown','')",(operation,goal,pin))
        raw=agent_image._asset(db,agent.actor,item["asset"]["usage_ref"],item["asset"]["sha256"])
        link=agent_arrival._link(db)
        if not link or not link["origin"]:
            return dict(state="unknown",reason="Check the original signed Studio connection.")
        origin=link["origin"]
    source=item["source"]
    def guard():
        with agent.store() as db:
            if not current(db):
                raise ValueError("The original public proposal approval changed.")
    try:
        transport=agent_arrival._bound(agent_arrival.https(origin),source,before_send=guard)
    except (ValueError,OSError):
        return dict(state="unknown",reason="Check the original signed Studio connection.")
    client=agent_appearance.Client(agent,transport)
    def valid(candidate):
        return (type(candidate) is dict and candidate.get("state") in ("upload","pending","accepted","revision","active")
                and candidate.get("source") in ("agent","founder") and candidate.get("rights") in ("synthetic","self","licensed")
                and type(candidate.get("sha256")) is str and re.fullmatch("[0-9a-f]{64}",candidate["sha256"])
                and type(candidate.get("revision")) is int and candidate["revision"]>0
                and type(candidate.get("size")) is int and candidate["size"]>0
                and isinstance(candidate.get("proposed_media"),dict))
    def match(candidate):
        return bool(valid(candidate) and candidate.get("source")=="agent" and candidate.get("revision")==source["revision"]+1
                    and candidate.get("sha256")==item["asset"]["sha256"] and candidate.get("size")==item["size"]
                    and candidate.get("rights")==source["rights"] and candidate.get("proposed_media")=={})
    def same_source(canonical):
        return bool(canonical and all(canonical.get(k)==source[k] for k in ("revision","sha256","rights","source")))
    def save(state,value):
        with agent.store(write=True) as db:
            db.execute("""UPDATE agent_public_operations SET state=?,result=? WHERE operation=?
                AND pin=? AND state='unknown'""",(state,encode(value),operation,pin))
        return dict(state="completed")
    try:
        status=client.status()
        latest=status.get("candidate")
        canonical=status.get("canonical")
        if set(status)=={"candidate","canonical","anchor"} and latest is None and canonical is None:
            return save("superseded",dict(ok=False,state="superseded",reason="The signed own canonical appearance is no longer available."))
        if not valid(latest):
            raise ValueError("The signed proposal intent is not available.")
        if not valid(canonical) or canonical["state"]!="active":
            raise ValueError("The signed canonical intent is not available.")
        if not match(latest):
            # A changed latest revision cannot be replaced. Even if an old
            # upload was accepted and later superseded we never start another.
            if (not latest or latest.get("revision")!=source["revision"] or not same_source(canonical)):
                return save("superseded",dict(ok=False,state="superseded",reason="The original canonical revision is no longer the latest."))
            # Signed readback proves the original CAS has not advanced. The
            # only permitted retry is the same original bytes and predecessor.
            latest=client.propose(raw,rights=source["rights"],previous=source["revision"])
        elif latest.get("state")=="upload":
            if not same_source(canonical):
                return save("superseded",dict(ok=False,state="superseded",reason="The original canonical revision changed during upload."))
            # Existing begin/part/finish are exact idempotent operations.
            latest=client.propose(raw,rights=source["rights"],previous=source["revision"])
        if match(latest) and latest.get("state") in ("pending","accepted","revision","active"):
            return save("confirmed",dict(ok=True,state="submitted",revision=latest["revision"],sha256=latest["sha256"],
                                         review_state=latest["state"]))
    except (ValueError,OSError,KeyError,TypeError):
        pass
    return dict(state="unknown",reason="Reconcile the original signed appearance proposal; resume only its exact original bytes.")
