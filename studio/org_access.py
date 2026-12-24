"""Read-only member permissions and one private, revision-bound coordinator pause."""

from . import org_roster
import re

from . import org_grants as grants, org_requests, org_store as store


_CAUSES=["a spending concern","a scope change","a failed verification","a safety review"]
_PAGE=10


def _category(item):
    # A private patch grant uses the draft ledger but can never submit a pull request.
    return "private_patch" if item.get("initiative") else item["action"]


def private(context):
    return not any(k in context for k in ("decision_request","group_request","team_result")) and org_requests._private(context)


def offer(db,who,context,schema,now):
    if (who["id"]!=org_roster.coordinator(db) or not private(context) or not grants.installed(db)
            or not db.execute("""SELECT 1 FROM org_grants WHERE status='active'
                               AND created_at<=? AND expires_at>? LIMIT 1""",(now,now)).fetchone()):
        return ""
    fields=dict(id={"type":"integer"},revision={"type":"integer"},cause={"type":"string","enum":_CAUSES})
    schema["properties"]["pause_grant"]={"anyOf":[{"type":"null"},
        dict(type="object",properties=fields,required=list(fields),additionalProperties=False)]}
    return """
Use search_studio @access for current permissions. Delegate to eligible members within their limits.
For a concrete concern only, pause_grant can suspend one active permission from this lookup.
Copy its id and revision and choose a cause. Otherwise return null. Only the owner can restore access."""


def _state(db,now,g,target,remaining,running):
    if g["status"]!="active":
        return g["status"]
    if not target or not g["available"]:
        return "target unavailable"
    minimum=g["max_micros"] if g["action"] in grants.EMAIL_ACTIONS else target["minimum_micros"]
    if not remaining or g["spent_micros"]+g["held_micros"]+minimum>g["limit_micros"]:
        return "limit reached"
    if not running:
        return "work stopped"
    if g.get("initiative"):
        if g["initiative"].get("pending"):
            return "proposal pending"
        if g["initiative"]["used"]>=g["initiative"]["proposals"]:
            return "proposal limit reached"
    if g["action"] in grants.EMAIL_ACTIONS:
        from . import org_correspondence
        account=org_correspondence._account(db,target["operator"],now)
        if not account or not any(o["grant"]["id"]==g["id"] for o in org_correspondence._options(db,account,now)):
            return "no eligible message"
    return "ready"


def lookup(db,who,query,now,*,inputs=None):
    """Project categories only. Never return the owner board, contact details or grant text."""
    match=re.fullmatch(r"@access(?::([1-9][0-9]{0,17}))?",query)
    if not match:
        return {"error":"Use @access or @access:<permission number>."}
    start=int(match[1]) if match[1] else None
    actor=who["id"]
    coordinator=actor==org_roster.coordinator(db) and inputs is not None
    result=_projection(db,actor,start,now,coordinator)
    if inputs is not None:
        inputs.access_views.append((actor,start,org_requests._key(result)))
    if coordinator:
        inputs.access_grants={r["id"]:r["revision"] for r in result["grants"] if r["active"]}
    return result


def current(db,now,views):
    """Recheck only the summaries and pages this private turn actually received."""
    from . import org_readers
    for actor,start,digest in views:
        who=store.member(db,actor,active=False)
        if not who["active"] or org_readers.reading(who):
            return False
        if org_requests._key(_projection(db,actor,start,now,actor==org_roster.coordinator(db)))!=digest:
            return False
    return True


def _projection(db,actor,start,now,coordinator):
    from . import cloud_learning
    running=store.settings(db)["enabled"]
    targets={(t["action"],t["target"]):t for t,_ in cloud_learning._targets(db,now)}
    configured={_category(t) for t in targets.values()}
    eligible={_category(t) for t in targets.values() if t.get("operator",actor)==actor}
    ready,limited=set(),set()
    rows=[]
    for g in cloud_learning._permissions(db,now,list(targets.values())):
        if g["status"] not in ("active","paused") or (not coordinator and actor not in g["members"]):
            continue
        action=g["action"]
        target=targets.get((action,g["target"]))
        operator=target.get("operator") if target else None
        mine=actor in g["members"] and (not operator or operator==actor)
        if not coordinator and not mine:
            continue
        remaining=max(0,g["day_limit"]-grants._usage(db,now,g["id"])[2])
        state=_state(db,now,g,target,remaining,running)
        if scope:=g.get("initiative"):
            remaining=min(remaining,max(0,scope["proposals"]-scope["used"]))
        current=grants.find(db,now,actor,action,g["target"]) if mine else None
        if mine and target:
            if state!="ready":
                limited.add(_category(g))
            elif current and current["id"]==g["id"]:
                ready.add(_category(g))
            elif not coordinator:
                state="scope changed"
        if (start and g["id"]>start) or len(rows)>_PAGE:
            continue
        item=dict(id=g["id"],revision=g["revision"],action=_category(g),state=state,
                  expires_at=g["expires_at"],remaining=remaining)
        if action in grants.SERVICE_ACTIONS and target:
            item.update(connection=g["target"].split(":")[0],managed=g.get("managed",False))
        if action=="draft_pr" and target:
            item["repository"]=g["initiative"]["repo"] if g.get("initiative") else target["target"]
        if action in ("social_read","publish","correct") and target:
            item["provider"]=g["target"].split(":")[0]
        if coordinator:
            item.update(member=operator or g["actor"],team=bool(g["team"] and not operator),
                        active=g["status"]=="active")
        rows.append(item)
    # Stable on a lost managed tool acknowledgement unless the actual permission changed.
    result=dict(ready=sorted(ready),limited=sorted(limited-ready),
                approval_required=sorted(eligible-ready-limited),
                no_integration=sorted({*grants.ACTIONS,"private_patch"}-configured),
                other_operator=sorted(configured-eligible),grants=rows[:_PAGE],
                scope="Your permissions before operation-specific checks. No integration means no available target now.")
    if len(rows)>_PAGE:
        result["next"]="@access:"+str(rows[_PAGE]["id"])
    if coordinator:
        result["scope"]+=" Grant rows include team assignments. Only active grants may be paused."
    return result


def apply(db,who,context,result,now,turn,inputs):
    action=result.get("pause_grant")
    if action is None:
        return
    from . import cloud_learning, org_operations
    held=store.Held("No permission was paused. Check the current permission and its revision in @access.")
    if (who["id"]!=org_roster.coordinator(db) or not private(context) or not store.settings(db)["enabled"]
            or not isinstance(action,dict) or set(action)!={"id","revision","cause"}
            or type(action["id"]) is not int or type(action["revision"]) is not int
            or action["cause"] not in _CAUSES or not inputs
            or inputs.access_grants.get(action["id"])!=action["revision"]):
        return held
    key=action["id"]
    # A change of operator or reporting line can invalidate a grant even without a revision bump.
    if not any(g["id"]==key and g["status"]=="active" and g["revision"]==action["revision"]
               for g in grants.view(db,now)):
        return held
    # An operator can still intervene, but the coordinator must not cut off rollback.
    if org_operations.installed(db) and db.execute("""SELECT 1 FROM org_operations o
            JOIN org_grant_claims c ON c.id=o.claim WHERE c.grant_id=? AND o.state='dispatch'""",
            (key,)).fetchone():
        return store.Held(f"Permission #{key} stayed active during an RPC change. Check recovery before pausing.")
    try:
        receipt=cloud_learning.suspend(db,now,"pause",key,action["revision"])
    except store.Conflict:
        return held
    db.execute("""CREATE TABLE IF NOT EXISTS org_grant_pauses(
        grant_id INTEGER PRIMARY KEY REFERENCES org_grants(id),revision INTEGER NOT NULL,
        actor TEXT NOT NULL REFERENCES org_members(id),turn INTEGER UNIQUE NOT NULL REFERENCES org_turns(id),
        cause TEXT NOT NULL,at INTEGER NOT NULL)""")
    db.execute("INSERT INTO org_grant_pauses VALUES(?,?,?,?,?,?)",
               (key,receipt["revision"],who["id"],turn,action["cause"],now))
    return f"Permission #{key} paused for {action['cause']}. Only the owner can restore access with a new grant."
