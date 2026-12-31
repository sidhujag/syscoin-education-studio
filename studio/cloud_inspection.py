"""Owner's on-demand view of one member. Project receipts, never private content.

The caller checks the session around a single workspace read. Opening a profile
must not create schemas, grant access, run a tool, wake a worker or dispatch a call.
"""
import re

from . import cloud_learning, org_decisions, org_grants
from . import org_outcome_costs, org_pods
from . import org_peer_methods, org_store


def _inference(db, actor):
    # Only already recorded hosted receipts, never a reference worker's
    # credentials, private inference history or prospective model choice.
    tables={name for name in ("org_primary_uses","org_cost_receipts","org_route_uses") if db.table_exists(name)}
    route,joins=[],[]
    if "org_primary_uses" in tables:
        joins.append("LEFT JOIN org_primary_uses p ON p.turn=t.id")
        route.append("p.route")
    if "org_route_uses" in tables:
        joins.append("LEFT JOIN org_route_uses c ON c.turn=t.id")
        route.append("c.route")
    cost="NULL"
    if "org_cost_receipts" in tables:
        joins.append("LEFT JOIN org_cost_receipts e ON e.charge_ref='turn:'||t.id")
        cost="e.cost_micros"
    display="'openai:'||t.model"
    if route:
        display=f"coalesce({','.join(route)},{display})"
    recent=[dict(row) for row in db.execute(f"""SELECT t.id AS turn,{display} AS route,
        r.effort,t.status,t.sent_at AS at,t.input_tokens,t.output_tokens,
        (t.finished_at-t.sent_at)*1000 AS elapsed_ms,{cost} AS cost_micros
        FROM org_turns t JOIN org_reasoning r ON r.turn_id=t.id {' '.join(joins)}
        WHERE t.member_id=%s AND t.charged=1 ORDER BY t.id DESC LIMIT 8""",(actor,))]
    return dict(source="agent",route="Agent-managed",
                reason="Model selection and credentials stay on the worker.",
                recent=recent,tools=[],choices=[],checks=[])


def _decisions(db, actor):
    """Only typed choices. Reasons, questions, evidence and answers can be private."""
    decisions = []
    if db.table_exists("org_primary_preferences"):
        decisions.extend(dict(row) for row in db.execute("""SELECT at,'model' kind,scope action,route
            FROM org_primary_preferences WHERE actor=%s AND scope IN ('next','objective','measured')
            ORDER BY id DESC LIMIT 6""", (actor,)))
    if db.table_exists("agent_tool_decisions"):
        decisions.extend(dict(row) for row in db.execute("""SELECT created at,'tool' kind,decision action,
            tool,version FROM agent_tool_decisions WHERE actor=%s
            AND decision IN ('checked','rejected','reject','endorse','approve')
            ORDER BY id DESC LIMIT 6""", (actor,)))
    return sorted(decisions, key=lambda d: d["at"], reverse=True)[:6]


def _tools(db, actor, now):
    """Only assigned reviews, without source, private cases or material from the author."""
    rows = org_peer_methods.reviews(db, actor, now)
    if not rows:
        return []
    reviewer = org_store.member(db, actor)["name"]
    cards = []
    for row in rows:
        item = {k: row[k] for k in ("id", "version", "name", "state", "awaiting", "reviews_left", "skill")
                if k in row}
        item.update(scope="review", reviewer_name=reviewer)
        trial = row.get("evaluation") or {}
        if "passed" in trial and "total" in trial:
            item["independent"] = dict(passed=trial["passed"], tested=trial["total"])
            if trial.get("assessment") == "examples":
                item["independent"]["assessment"] = "examples"
        cards.append(item)
    return cards


def _permissions(db, actor, now, *, deployment=""):
    """Show grant IDs from Learning. Never echo grant prose or account targets."""
    if not org_grants.installed(db):
        return []
    snapshot=db.repeatable_snapshot and type(now) is int
    fields="g.id,g.action,g.target"
    if snapshot:
        fields+=",g.team,g.expires_at,g.day_limit,g.limit_micros,g.max_micros"
    rows = db.execute(f"""SELECT {fields} FROM org_grant_members a
        JOIN org_grants g ON g.id=a.grant_id
        WHERE a.member=%s AND g.status='active' AND g.created_at<=%s AND g.expires_at>%s
        ORDER BY g.id DESC""", (actor, now, now)).fetchall()
    if not rows:
        return []
    targets = {(t["action"], t["target"]): t for t, _ in cloud_learning._targets(db, now)}
    managed = org_grants.managed(db)
    from . import org_peer_services
    stale = org_peer_services.stale_approvals(db,now,deployment,[r["id"] for r in rows],actor=actor)
    # Complete the projection inside this caller's transaction. Reuse only
    # its verified reporting path; every grant still has its own exact check.
    reuse = db.in_transaction and type(now) is int

    def current():
        path,batch,ambiguous=None,None,set()
        for row in rows:
            key,action,target=row["id"],row["action"],row["target"]
            if reuse and action in org_grants.ACTIONS and isinstance(target, str):
                if path is None:
                    try:
                        path=org_grants._path(db,actor)
                    except ValueError:
                        return
                    if snapshot:
                        keys=sorted({(actor,path,r["action"],r["target"]) for r in rows
                            if r["action"] in org_grants.ACTIONS and r["action"] not in org_grants.EMAIL_ACTIONS
                            and isinstance(r["target"],str)})
                        if len(keys)>1:
                            batch,ambiguous=org_grants._find_on_paths(db,now,keys)
                ref=(actor,path,action,target)
                if batch is not None and action not in org_grants.EMAIL_ACTIONS and ref not in ambiguous:
                    # The same snapshot proves this exact current row. Do
                    # not project a different grant sharing the target.
                    valid=batch.get(ref)
                    grant=row if valid and valid["id"]==key else None
                else:
                    grant=org_grants._find_on_path(db,now,actor,action,target,path)
            else:
                grant=org_grants.find(db,now,actor,action,target)
            # Team access cannot confer another member's dedicated connection.
            offer=targets.get((action,target))
            if not grant or grant["id"]!=key or (offer and offer.get("operator",actor)!=actor):
                continue
            if action=="draft_pr" and target.startswith("private-patch:"):
                continue
            yield key,action,grant,offer

    permissions,usages=[],{}
    selected=current()
    if snapshot:
        selected=list(selected)
        if len(selected)>1:
            usages=org_grants._usages(db,now,[key for key,_,_,_ in selected])
    for key,action,grant,offer in selected:
        spent,held,used=usages[key] if key in usages else org_grants._usage(db,now,key)
        remaining = max(0, grant["limit_micros"] - spent - held)
        left = max(0, grant["day_limit"] - used)
        if key in stale:
            status = "paused"
        elif not offer:
            status = "unavailable"
        elif not left:
            status = "daily_limit"
        elif (min(remaining, grant["max_micros"]) < offer["minimum_micros"]
              or action in org_grants.EMAIL_ACTIONS and remaining < grant["max_micros"]):
            status = "budget_limit"
        else:
            status = "active"
        permissions.append(dict(id=key, action=action, team=bool(grant["team"]), managed=key in managed,
            expires_at=grant["expires_at"], status=status, calls_left=left,
            remaining_micros=remaining, max_micros=grant["max_micros"]))
    return permissions


def _usage(db, actor, now):
    # Reuse the accounting view, including withdrawals, partial charges,
    # human verification and delayed prices. Never sum across categories.
    _, categories = org_outcome_costs.snapshot(db, now, members=True)
    for kind, values in categories.items():
        for item in values["members"]:
            if item["member"] == actor:
                fields = ("attempts", "outcomes", "failed", "pending", "unknown", "reported_micros",
                          "per_outcome_micros", "held_micros", "missing_usage", "inputs", "outputs",
                          "seconds", "negative", "adopted", "unallocated_attempts")
                yield dict(kind=kind, **{k: item[k] for k in fields if k in item})


def _attention(db, actor, now, view):
    if org_grants.installed(db):
        for state, count in db.execute("""SELECT outcome,count(*) FROM org_grant_claims
                WHERE actor=%s AND outcome IN ('pending','unknown') GROUP BY outcome""", (actor,)):
            if state == "unknown":
                yield f"Unconfirmed operations · {count}. Check provider records before retrying."
            else:
                yield f"Operations in progress · {count}. Wait for a receipt before repeating."
    if any(p["status"] == "paused" for p in view["permissions"]):
        yield "A permission needs a new approval. Review it in Learning."
    if any(p["status"] not in ("active","paused") for p in view["permissions"]):
        yield "A permission is limited. Check its target and remaining allowance in Learning."
    if view["tools"]:
        yield "This member has a tool or skill awaiting review."
    requests = sum(1 for _ in org_decisions.owner_requests(db, now, member=actor))
    if requests:
        yield f"Owner decisions · {requests}. Open Work to review and answer."


def view(db, swarm, member, now):
    if not isinstance(member, str) or not re.fullmatch(r"[a-z0-9_-]{1,100}", member):
        raise ValueError("Choose one member.")
    prefs = org_pods.preferences(db, member)
    if prefs is None:
        raise org_store.Conflict("Choose a current member.")
    result = dict(member=member, as_of=now, mode="independent", model=_inference(db,member),
                  settings=dict(voice=prefs.speaker, recall=prefs.recall), decisions=_decisions(db, member),
                  tools=_tools(db, member, now), permissions=_permissions(db, member, now,
                      deployment=getattr(swarm,"org_deployment","")),
                  usage=list(_usage(db, member, now)))
    result["attention"] = list(_attention(db, member, now, result))
    return result
