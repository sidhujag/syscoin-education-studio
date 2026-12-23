"""Owner's on-demand view of one member. Project receipts, never private content.

The caller checks the session around a single workspace read. Opening a profile
must not create schemas, grant access, run a tool, wake a worker or dispatch a call.
"""
import re

from . import agent_tools, cloud_learning, org_capacity, org_decisions, org_dispatch, org_grants
from . import org_enrollment_signup, org_expenses, org_outcome_costs, org_pods, org_reviews
from . import org_peer_methods, org_routes, org_runtime, org_sessions, org_store


def _inference(db, swarm, actor, now):
    plan = org_routes.inspect_primary(db, swarm, actor, now)
    model = {k: plan[k] for k in ("route", "available", "effort", "context", "reason", "tools")}
    # A selection is prospective. Receipts can cover earlier Starts, a child
    # check or an interrupted call. Never use the current model for those.
    recent = []
    for receipt in plan["recent"]:
        recent.append({k: receipt[k] for k in ("turn", "route", "status", "effort", "elapsed_ms",
                                               "input_tokens", "output_tokens", "cost_micros")})
    if recent:
        ids = org_store.compact([r["turn"] for r in recent])
        times = dict(db.execute("""SELECT id,sent_at FROM org_turns WHERE member_id=?
                                    AND id IN (SELECT value FROM json_each(?))""", (actor, ids)))
        steps = {}
        if org_expenses.installed(db):
            steps = dict(db.execute("""SELECT usage_ref,CASE WHEN kind='helper' THEN 'child'
                    WHEN parent_ref!='' THEN 'continuation' ELSE 'primary' END
                FROM org_cost_usage WHERE actor=? AND state='native'
                   AND usage_ref IN (SELECT 'turn:'||value FROM json_each(?))""", (actor, ids)))
        for item in recent:
            item["at"] = times[item["turn"]]
            if step := steps.get("turn:" + str(item["turn"])):
                item["step"] = step
    budget = org_store.settings(db)["budget"]
    if budget:
        model["shared"] = dict(calls=org_runtime.allowance(db, now)["calls"], limit=budget)
    capacity = org_capacity.status(db, now, getattr(swarm, "org_parallelism", 1))
    if capacity["retry_at"]:
        model["retry_at"] = capacity["retry_at"]
    model["recent"] = recent
    model["choices"] = [r["route"] for r in plan["options"] if r["route"] != plan["route"]]
    model["checks"] = [{k: r[k] for k in ("route", "task", "effort", "passed", "checked")}
                       for r in plan["measurements"] if r["checked"]]
    return model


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
    for reviewing, rows in ((False, agent_tools.versions(db, actor, now=now)),
                            (True, org_peer_methods.reviews(db, actor, now))):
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
    for row in agent_tools.discover(db, actor, shared_only=True, now=now):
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


def _permissions(db, actor, now):
    """Show grant IDs from Learning. Never echo grant prose or account targets."""
    if not org_grants.installed(db):
        return
    rows = db.execute("""SELECT g.id,g.action,g.target FROM org_grant_members a
        JOIN org_grants g ON g.id=a.grant_id
        WHERE a.member=? AND g.status='active' AND g.created_at<=? AND g.expires_at>?
        ORDER BY g.id DESC""", (actor, now, now)).fetchall()
    if not rows:
        return
    targets = {(t["action"], t["target"]): t for t, _ in cloud_learning._targets(db, now)}
    managed = org_grants.managed(db)
    for key, action, target in rows:
        # Recheck the saved reporting path and the live operator. Team access
        # cannot confer use of another member's dedicated connection.
        grant = org_grants.find(db, now, actor, action, target)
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
        if not offer:
            status = "unavailable"
        elif not left:
            status = "daily_limit"
        elif (min(remaining, grant["max_micros"]) < offer["minimum_micros"]
              or action in org_grants.EMAIL_ACTIONS and remaining < grant["max_micros"]):
            status = "budget_limit"
        else:
            status = "active"
        yield dict(id=key, action=action, team=bool(grant["team"]), managed=key in managed,
                   expires_at=grant["expires_at"], status=status, calls_left=left,
                   remaining_micros=remaining, max_micros=grant["max_micros"])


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
    if not view["model"]["available"]:
        yield "Model unavailable. Check the provider and model permissions in Settings."
    shared = view["model"].get("shared")
    if shared and shared["calls"] >= shared["limit"]:
        yield "Shared call limit reached. Wait for older calls to leave the 24-hour window."
    if view["mode"] == "restart":
        yield "The worker configuration changed. Review the model and limits in Settings before restarting."
    for item in org_dispatch.held(db, now):
        if item["member_id"] == actor:
            yield f"Turn #{item['turn_id']} is unconfirmed. Check the provider receipt before using Resume in Settings."
    if org_grants.installed(db):
        for state, count in db.execute("""SELECT outcome,count(*) FROM org_grant_claims
                WHERE actor=? AND outcome IN ('pending','unknown') GROUP BY outcome""", (actor,)):
            if state == "unknown":
                yield f"Unconfirmed operations · {count}. Check provider records before retrying."
            else:
                yield f"Operations in progress · {count}. Wait for a receipt before repeating."
    if any(p["status"] != "active" for p in view["permissions"]):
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
    if org_sessions.policy(db) and db.execute("""SELECT 1 FROM org_sessions
            WHERE actor=? AND state IN ('unknown','unresolved')""", (actor,)).fetchone():
        yield "Task status unconfirmed. Check the session receipt before starting a replacement."


def view(db, swarm, member, now):
    if not isinstance(member, str) or not re.fullmatch(r"[a-z0-9_-]{1,100}", member):
        raise ValueError("Choose one member.")
    prefs = org_pods.preferences(db, member)
    if prefs is None:
        raise org_store.Conflict("Choose a current member.")
    mode = ("stopped" if not org_store.settings(db)["enabled"] else
            "running" if org_runtime.api_authorized(db, swarm) else "restart")
    result = dict(member=member, as_of=now, mode=mode, model=_inference(db, swarm, member, now),
                  settings=dict(voice=prefs.speaker, recall=prefs.recall), decisions=_decisions(db, member),
                  tools=_tools(db, member, now), permissions=list(_permissions(db, member, now)),
                  usage=list(_usage(db, member, now)))
    plan = org_sessions.policy(db)
    if mode == "running" and plan and plan["daily"]:
        who = org_store.member(db, member)
        if org_sessions.member_current(db, who, plan):
            result["managed_cents"] = max(0, org_sessions.remaining(db, now, plan, who["sector"]))
    result["attention"] = list(_attention(db, member, now, result))
    return result
