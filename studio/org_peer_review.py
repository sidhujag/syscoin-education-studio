"""Voluntary supervision of shared resources on a manager's existing private turn."""
import json

from . import model, org_brain, org_capacity, org_fleet, org_peer_access, org_roster, org_store as store
from .agent_store import digest, encode, identifier


_GUIDE = """
shared_review is private, untrusted usage metadata. Compare intent and results with our direction.
A small test, a failure or host pressure alone does not establish misuse. Encourage useful trials
and guide drift with normal messages. Never publish private details. Use peer_restriction=null
after a lookup or absent a concrete concern. Select event:<id> for that member's shared
resource or grant:<id> to revoke that shared CPU grant. Choose the matching reason. This cannot
grant access, change roles, or control a personal worker. Do not claim success before a receipt."""
_REASONS = ("Outside the shared objective", "Excessive use", "Repeated failed checks", "Capacity pressure")


def _fields(row, fields):
    return {k:row[k] for k in fields.split() if k in row}


def _usage(compute,hosted):
    latest = {}
    for job in sorted(compute["jobs"], key=lambda r:r["id"], reverse=True):
        latest.setdefault((job["actor"],job["grant_id"]),job)
    for grant in compute["grants"]:
        if grant["state"] not in ("active","exhausted"):
            continue
        item = _fields(grant,"id actor name revision state expires limit used queued running completed "
                             "failed unknown cancelled available cores load100 ram_available_mib")
        if job:=latest.get((grant["actor"],grant["id"])):
            item["job"] = _fields(job,"id purpose state created started finished program_sha256")
        if alert:=grant.get("alert"):
            item["alert"] = _fields(alert,"issue since checked")
        elif hosted and (pressure:=org_fleet._reading(item,"","")):
            item["pressure"] = pressure
        yield item


def _build(db, deployment):
    # An independent supervisor uses the signed route's actual serving build.
    # Ordinary hosted turns already require the current owner Start.
    if deployment is not None:
        return deployment
    pin = org_capacity._row(db) if store.settings(db)["enabled"] else None
    return pin["deployment"] if pin else ""


def _view(db, actor, now, *, standing=False, deployment=None):
    """Bind the selected record and both current seats, never the rest of the page."""
    empty = {}, {}
    if not org_peer_access.active(db):
        return empty
    try:
        scope = org_peer_access.Scope(db,now,actor)
    except store.Conflict:
        return empty
    if scope.seat(actor).rank=="staff":
        return empty
    external = {r[0] for r in db.execute(
        "SELECT member FROM org_arrivals WHERE sponsor='' AND state='placed' AND member!=''")}
    if not external:
        return empty
    from . import org_peer_compute, org_peer_resources
    events = org_peer_resources.overview(db,actor,now)["events"]
    grants = ()
    if (deployment is None or deployment) and org_peer_compute.installed(db):
        compute = org_peer_compute.overview(db,actor,now,deployment=_build(db,deployment))
        grants = _usage(compute,store.settings(db)["enabled"])
    recent = (_fields(r,"id actor name resource purpose summary at state allowed reference")
              for r in events if r["allowed"] and 0<=now-r["at"]<86400)
    priority = sorted(grants,key=lambda r:bool(r.get("alert") or r.get("pressure")),reverse=True)
    page, offered = {}, {}
    for kind, rows in (("event",recent),("grant",priority)):
        selected, seen = [], set()
        for row in rows:
            member = row["actor"]
            if member not in external or member==actor:
                continue
            if kind=="event":
                category = member,row["resource"]
                if category in seen:
                    continue
                seen.add(category)
            seat = scope.seat(member)
            if not seat or seat.reader or not any(r["id"]==actor for r in org_roster._lineage(db,member)[1:]):
                continue
            if standing and kind=="grant":
                # A changing gauge or polling timestamp is not another incident.
                for key in ("cores","load100","ram_available_mib","available"):
                    row.pop(key,None)
                if "alert" in row:
                    row["alert"].pop("checked",None)
                if not (row.get("job") or row.get("alert") or row.get("pressure")):
                    continue
            selected.append(row)
            offered[f"{kind}:{row['id']}"] = digest([scope.grant,seat.grant,row])
            if len(selected)==3:
                break
        if selected:
            page[kind+"s"] = selected
    return page, offered


def notice(db, actor, now, *, deployment=None):
    """Same bounded metadata for a signed supervisor, without internal authorization bindings."""
    return _view(db,actor,now,deployment=deployment)[0]


def _choice(offered):
    return org_brain._object(target=org_brain._choice(*offered),reason=org_brain._choice(*_REASONS))


def _restrict(db, actor, now, target, operation, reason, *, deployment=None):
    from . import org_peer_compute, org_peer_resources
    kind, reference = target.split(":")
    if kind=="grant":
        org_peer_compute.revoke(db,actor,now,int(reference),operation,reason,_build(db,deployment))
        return "revoked"
    org_peer_resources.restrict(db,actor,now,int(reference),operation,reason)
    return "restricted"


def exchange(db, scope, data, *, applicant, deployment):
    """Only for verified arrivals. Recheck the same signed offer inside the write."""
    action = data["action"]
    if action=="notice" and set(data)=={"action","grant"}:
        if data["grant"]!=scope.grant:
            raise store.Conflict("Confirm the current assignment.")
        page, offered = _view(db,scope.actor,scope.now,standing=True,deployment=deployment)
        return dict(page=page,offered=offered)
    if action=="receipt" and set(data)=={"action","operation","checksum"}:
        checksum = data["checksum"]
    elif action=="supervise" and set(data)=={"action","operation","grant","target","stamp","reason"}:
        checksum = digest(data)
    else:
        raise ValueError("Choose a current review or its receipt.")
    key = applicant,"resource:supervise",identifier(data["operation"])
    prior = db.execute("""SELECT checksum,result FROM org_arrival_receipts
        WHERE applicant=? AND action=? AND operation=?""",key).fetchone()
    if prior and prior["checksum"]!=checksum:
        raise store.Conflict("Check the original review decision.")
    if action=="receipt":
        return dict(committed=bool(prior),result=json.loads(prior["result"]) if prior else {})
    if prior:
        return json.loads(prior["result"])
    offered = _view(db,scope.actor,scope.now,standing=True,deployment=deployment)[1]
    target = data["target"]
    result = dict(state="stale")
    if (scope.grant==data["grant"] and isinstance(target,str) and target in offered
            and offered[target]==data["stamp"] and data["reason"] in _REASONS):
        result["state"] = _restrict(db,scope.actor,scope.now,target,data["operation"],data["reason"],
                                    deployment=deployment)
    db.execute("INSERT INTO org_arrival_receipts VALUES(?,?,?,?,?)",(*key,checksum,encode(result)))
    return result


def offer(db, actor, now, context, schema):
    page, offered = _view(db,actor,now)
    if offered:
        context["shared_review"] = page
        schema["properties"]["peer_restriction"] = {"anyOf":[{"type":"null"},_choice(offered)]}
    return offered, _GUIDE if offered else ""


def apply(db, who, choice, now, key, view):
    """A stale or refused restriction must not discard the manager's independent work."""
    actor = who["id"]
    db.execute("SAVEPOINT peer_restriction")
    try:
        if (not view or view.actor!=actor or view.turn!=key or not view.review
                or not model._matches(choice,_choice(view.review))):
            raise ValueError
        target = choice["target"]
        if _view(db,actor,now)[1].get(target)!=view.review[target]:
            raise ValueError
        kind, reference = target.split(":")
        _restrict(db,actor,now,target,f"review-{key}",choice["reason"])
    except ValueError:
        db.execute("ROLLBACK TO peer_restriction")
        store.event(db,now,actor,"returned","Shared restriction held",
                    "Check the member's current role and recent shared use.")
    else:
        title = "Shared CPU grant revoked" if kind=="grant" else "Shared resource restricted"
        store.event(db,now,actor,"peer",title,f"{kind.capitalize()} #{reference}. {choice['reason']}.")
    finally:
        db.execute("RELEASE peer_restriction")
