"""Owner's on-demand view of one member. Project receipts, never private content.

The caller checks the session around a single workspace read. Opening a profile
must not create schemas, grant access, run a tool, wake a worker or dispatch a call.
"""
import re

from . import agent_tools, cloud_learning, org_decisions, org_dispatch, org_grants
from . import org_enrollment_signup, org_expenses, org_outcome_costs, org_pods, org_reviews
from . import org_peer_methods, org_store


def _inference(db, actor):
    # Only already recorded hosted receipts, never a reference worker's
    # credentials, private inference history or prospective model choice.
    tables={row[0] for row in db.execute("""SELECT name FROM sqlite_master WHERE name IN
                          ('org_primary_uses','org_cost_receipts','org_route_uses')""")}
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
        WHERE t.member_id=? AND t.charged ORDER BY t.id DESC LIMIT 8""",(actor,))]
    return dict(source="agent",route="Agent-managed",
                reason="Model selection and credentials stay on the worker.",
                recent=recent,tools=[],choices=[],checks=[])


def _decisions(db, actor):
    """Only typed choices. Reasons, questions, evidence and answers can be private."""
    decisions = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_primary_preferences'").fetchone():
        decisions.extend(dict(row) for row in db.execute("""SELECT at,'model' kind,scope action,route
            FROM org_primary_preferences WHERE actor=? AND scope IN ('next','objective','measured')
            ORDER BY id DESC LIMIT 6""", (actor,)))
    if agent_tools.installed(db):
        decisions.extend(dict(row) for row in db.execute("""SELECT created at,'tool' kind,decision action,
            substr(tool,1,8) tool,version FROM agent_tool_decisions WHERE actor=?
            AND decision IN ('submit','checked','rejected','reject','endorse','approve','rollback','withdraw')
            ORDER BY id DESC LIMIT 6""", (actor,)))
    if org_reviews.installed(db):
        decisions.extend(dict(row) for row in db.execute("""SELECT at,'assessment' kind,outcome action
            FROM org_assessments WHERE manager=? AND outcome IN ('continue','waiting','support','escalate','advance')
            ORDER BY at DESC,id DESC LIMIT 6""", (actor,)))
    return sorted(decisions, key=lambda d: d["at"], reverse=True)[:6]


def _tools(db, actor, now):
    """Keep an approved release distinct from author tests and a proposed fallback."""
    cards = []
    if not agent_tools.installed(db):
        return cards
    for reviewing, rows in ((False, agent_tools.versions(db, actor, now=now, reader_metadata=False)),
                            (True, org_peer_methods.reviews(db, actor, now, reader_metadata=False))):
        for row in rows:
            item = {k: row[k] for k in ("id", "version", "name", "state", "tested", "passed", "shared") if k in row}
            item["scope"] = "review" if reviewing else "author"
            for key in ("awaiting", "reviews_left", "review_changed", "review_closed"):
                if key in row:
                    item[key] = row[key]
            if "awaiting" in row:
                item["reviewer_name"] = org_store.member(db, row["awaiting"])["name"]
            item["personal"] = not reviewing and row["personal"]
            if trial := row.get("evaluation"):
                item["independent"] = dict(passed=trial["passed"], tested=trial["total"])
            if prior := (trial or {}).get("regression", row.get("regression")):
                item["regression"] = dict(passed=prior["passed"], tested=prior["total"])
            if row["state"] == "rolled_back":
                # A later withdrawal can change the set of usable predecessors.
                # Report the actual rollback decision, not the proposal's fallback.
                decision = db.execute("""SELECT fallback FROM agent_tool_decisions
                    WHERE tool=? AND version=? AND digest=? AND decision='rollback'
                    ORDER BY id DESC LIMIT 1""", (row["id"], row["version"], row["digest"])).fetchone()
                if decision:
                    item["restored"] = decision[0]
            cards.append(item)
    for row in agent_tools.discover(db, actor, shared_only=True, now=now, reader_metadata=False):
        if row["author"] != actor:
            # discover already checked the exact current approval. Only read
            # counts for that release, never another author's private versions.
            metrics = db.execute("""SELECT json_extract(v.validation,'$.passed'),
                json_extract(v.validation,'$.total'),json_extract(r.result,'$.passed'),
                json_extract(r.result,'$.total') FROM agent_tool_versions v
                JOIN agent_tool_runs r ON r.ref=v.evidence AND r.tool=v.tool AND r.version=v.version
                WHERE v.tool=? AND v.version=? AND v.digest=?""",
                (row["id"], row["version"], row["digest"])).fetchone()
            if metrics:
                cards.append(dict(id=row["id"], version=row["version"], name=row["name"],
                                  scope="shared", state="approved", shared=True, passed=metrics[0],
                                  tested=metrics[1], independent=dict(passed=metrics[2], tested=metrics[3])))
    return cards


def _permissions(db, actor, now, *, deployment=""):
    """Show grant IDs from Learning. Never echo grant prose or account targets."""
    if not org_grants.installed(db):
        return []
    rows = db.execute("""SELECT g.id,g.action,g.target FROM org_grant_members a
        JOIN org_grants g ON g.id=a.grant_id
        WHERE a.member=? AND g.status='active' AND g.created_at<=? AND g.expires_at>?
        ORDER BY g.id DESC""", (actor, now, now)).fetchall()
    if not rows:
        return []
    targets = {(t["action"], t["target"]): t for t, _ in cloud_learning._targets(db, now)}
    managed = org_grants.managed(db)
    from . import org_peer_services
    stale = org_peer_services.stale_approvals(db,now,deployment,[r["id"] for r in rows],actor=actor)
    # Complete the projection inside this caller's transaction. Reuse only
    # its verified reporting path; every grant still has its own exact check.
    permissions, path = [], None
    reuse = db.in_transaction and type(now) is int
    for key, action, target in rows:
        if reuse and action in org_grants.ACTIONS and isinstance(target, str):
            if path is None:
                try:
                    path = org_grants._path(db, actor)
                except ValueError:
                    return []
            grant = org_grants._find_on_path(db, now, actor, action, target, path)
        else:
            grant = org_grants.find(db, now, actor, action, target)
        # Team access cannot confer another member's dedicated connection.
        offer = targets.get((action, target))
        if not grant or grant["id"] != key or (offer and offer.get("operator", actor) != actor):
            continue
        if action == "draft_pr" and target.startswith("private-patch:"):
            from . import org_initiative
            action = "private_patch"
            if not org_initiative.installed(db) or not db.execute("""SELECT 1 FROM org_patch_scopes
                    WHERE grant_id=? AND retired=0 AND epoch=(SELECT epoch FROM org_control)""", (key,)).fetchone():
                continue
        spent, held, used = org_grants._usage(db, now, key)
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
    for item in org_dispatch.held(db, now):
        if item["member_id"] == actor:
            yield f"Turn #{item['turn_id']} is unconfirmed. Check the original provider receipt before repeating."
    if org_grants.installed(db):
        for state, count in db.execute("""SELECT outcome,count(*) FROM org_grant_claims
                WHERE actor=? AND outcome IN ('pending','unknown') GROUP BY outcome""", (actor,)):
            if state == "unknown":
                yield f"Unconfirmed operations · {count}. Check provider records before retrying."
            else:
                yield f"Operations in progress · {count}. Wait for a receipt before repeating."
    if any(p["status"] == "paused" for p in view["permissions"]):
        yield "A permission needs a new approval. Review it in Learning."
    if any(p["status"] not in ("active","paused") for p in view["permissions"]):
        yield "A permission is limited. Check its target and remaining allowance in Learning."
    if record := org_enrollment_signup.record(db, actor):
        status = org_enrollment_signup._state(db, record, now)
        if status in ("unknown", "held"):
            yield "Inbox registration unconfirmed. Check the provider and Resources before retrying."
        elif status == "pending":
            yield "Inbox verification pending. Complete verification in Resources."
    if any(t["scope"] == "review" for t in view["tools"]):
        yield "A tool needs review. Check its implementation and test results before signing off."
    requests = sum(item["lead_id"] == actor for item in org_decisions.owner_requests(db, now))
    if requests:
        yield f"Owner decisions · {requests}. Open Work to review and answer."
    if org_reviews.installed(db) and org_reviews._reassess(db, actor):
        yield "An award needs reassessment. Ask the manager to verify current evidence."
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_sessions'").fetchone() and db.execute("""
            SELECT 1 FROM org_sessions WHERE actor=? AND state IN ('unknown','unresolved')""", (actor,)).fetchone():
        yield "Task status unconfirmed. Check the session receipt before starting a replacement."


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
