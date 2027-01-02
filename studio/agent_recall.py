"""Extractive lookup for one private personal store, with no Studio access."""
import base64
import binascii
import heapq
import json
import re
import unicodedata

from . import agent_store, client_terms


_BUDGET = 9000
_FIELD = 1000
_RANKING = 7
# Authored response types that the decision drivers return without a completed answer.
_WORK_RESPONSE_TYPES = {
    "clarify": ("clarification", "Own clarification"),
    "decline": ("declined", "Own decline"),
    "propose": ("proposal", "Own proposal"),
}
_WORK_RESPONSE_TITLES = dict(_WORK_RESPONSE_TYPES.values())
_NOTE_STOPS = "。！？।॥؟"
_NOTE_TERMINATORS = re.compile(rf"[{_NOTE_STOPS}]+")
# Match explicit credential assignments, including those shorter than the
# general text validator's minimum. A discussion of private work is allowed.
_CREDENTIAL = re.compile(
    r"""\b(?:password|passphrase|api[ _-]?key|client[ _-]?secret|(?:access|auth|refresh)[ _-]?token)"""
    r"""["']?\s*[:=]\s*\S""", re.I)


def _local_goals(db, *, exact=False, within=None, include_assignments=False, withdrawal_links=False):
    # Only project eligible goal text out of SQLite. An ordinary operator retry
    # can have an operation ID. Mail before the reservation marker used mail:.
    exclusions = {
        "reserved_goals": ("NOT EXISTS (SELECT 1 FROM agent_goal_loops l WHERE l.goal=reserved_goals.goal "
                           "AND json_type(l.config,'$.assignment')='object')"
                           if include_assignments and db.execute(
                               "SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone() else ""),
        "goal_collaboration": "workspace!=''",
        "goal_operations": "operation LIKE 'mail:%'",
    }
    sources = [("originated","goal","")]
    if not withdrawal_links:
        sources.append(("selected","ref","kind='result' AND state IN ('withdrawing','withdrawn')"))
    for name, condition in exclusions.items():
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
            sources.append((name,"goal",condition))
    def operand(table, field, condition):
        where=[condition] if condition else []
        if exact:
            # Correlate each indexed operand, not the materialized EXCEPT
            # result. Exact ID sets may come from a JSON list rather than a
            # constant, so the planner cannot always push down an outer filter.
            where.append(f"{field}=g.id")
        elif within is not None:
            # Seek the same bounded IDs on each ledger, including unrelated
            # mail reservations and withdrawals that can grow indefinitely.
            where.append(f"{field} IN (SELECT id FROM local_candidates)")
        return f"SELECT {field} FROM {table}"+(" WHERE "+" AND ".join(where) if where else "")
    prefix = f"WITH local_candidates(id) AS ({within}) " if within is not None and not exact else ""
    return prefix + " EXCEPT ".join(operand(*source) for source in sources)


def _iteration(db, goal, *, evidence=False, experience=False, withdrawal_links=False):
    """Private reasoning, with the stricter ordinary-outcome boundary if requested."""
    from . import agent_iterative, agent_outcomes
    saved = agent_iterative.policy(db, goal)
    if not saved:
        return
    config = json.loads(saved["config"])
    assignment = bool(config.get("assignment"))
    if assignment:
        from . import agent_assignment
        if evidence or not agent_assignment.private_context(db, goal, experience=experience):
            return
    row = db.execute(f"""SELECT g.*,p.actor,p.identity FROM goals g CROSS JOIN person p
        WHERE g.id=? AND g.context='private' AND g.memories='[]'
        AND g.id IN ({_local_goals(db, exact=True, include_assignments=assignment,withdrawal_links=withdrawal_links)})""", (goal,)).fetchone()
    if not row:
        return
    if (config["identity"] != row["identity"] or config.get("local_attention")
            or agent_outcomes.installed(db) and db.execute(
                "SELECT 1 FROM agent_model_trials WHERE goal=?", (goal,)).fetchone()):
        return
    # Configured capabilities are choices, not sources or disclosure. Only
    # the actual isolated release excludes private reasoning. A selected
    # external capability still does not qualify as ordinary private work
    # evidence; its existing typed operation/result boundary is unchanged.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_scopes'").fetchone():
        public = "" if evidence else " AND end IS NULL"
        if db.execute("SELECT 1 FROM agent_public_scopes WHERE goal=?"+public, (goal,)).fetchone():
            return
    # _commit reduces external selections to an opaque plan pin; local pure
    # tools retain their ordinary typed tool plan instead.
    if evidence and db.execute("""SELECT 1 FROM checkpoints WHERE goal=? AND json_valid(value)
        AND json_extract(value,'$.tool_plan.pin') IS NOT NULL""", (goal,)).fetchone():
        return
    return row, saved, config


def iteration_current(db, goal, *, after_tool=False):
    """Offer optional memory on an eligible private model step."""
    item = _iteration(db, goal)
    return bool(item and (item[0]["phase"]=="iterate" or after_tool and item[0]["phase"]=="iterate_tool"))


def _merge_receipt_goals(memo,proof):
    """Reuse exact receipts without widening this caller's independent goal budget."""
    from . import agent_history
    def goal_key(key):
        return isinstance(key,str) or isinstance(key,tuple) and key[0] in ("learned-iteration","experience-iteration","experience-step")
    for key,result in proof.items():
        if result is not None and goal_key(key):
            memo.setdefault(key,result)
    goals={key if isinstance(key,str) else key[1] for key in memo if goal_key(key)}
    return len(goals)<=agent_history.MAX_REFERENCES


def iteration_receipt(db, goal, memo=None, *, learned=False, experience=False,step=None):
    """Pin the recorded private answer; ordinary outcome eligibility is separate."""
    from . import agent_history
    memo = {} if memo is None else memo
    key = (("experience-step",goal,step,learned) if step is not None else
           ("experience-iteration",goal,learned) if experience else
           ("learned-iteration",goal) if learned else goal)
    options=dict(learned=learned,experience=experience)
    if step is not None:
        options["step"]=step
    if key not in memo:
        # Current and historical checks can share an underlying goal. Other
        # cache entries describe its records, not additional paid decisions.
        if len(memo) >= agent_history.MAX_REFERENCES:
            goals = {k if isinstance(k, str) else k[1] for k in memo
                     if isinstance(k, str) or isinstance(k, tuple) and k[0] in ("learned-iteration","experience-iteration","experience-step")}
            if goal not in goals and len(goals) >= agent_history.MAX_REFERENCES:
                return None
        memo[key] = None  # Reject cycles and share validation of repeated sources.
        if isinstance(db,_RecallRead):
            qualified=isinstance(memo,_ContextMemo)
            mode=(memo.direct,memo.unqualified is not None) if qualified else ()
            cache_key=(key,mode)
            if cache_key in db.proofs:
                cached=db.proofs[cache_key]
            else:
                db.proofs[cache_key]=None
                proof=_ContextMemo(direct=memo.direct,reminders=memo.unqualified is not None) if qualified else {}
                pin=_iteration_receipt(db,goal,proof,**options)
                cached=(pin,proof) if pin and (not qualified or not proof.over_limit()) else None
                if cache_key in db.proofs:
                    db.proofs[cache_key]=cached
            if cached:
                pin,proof=cached
                if qualified:
                    memo.absorb(proof)
                # Retain the existing per-record goal/reference budget even
                # though immutable receipts are verified once per read.
                if _merge_receipt_goals(memo,proof) and (not qualified or not memo.over_limit()):
                    memo[key]=pin
        else:
            memo[key] = _iteration_receipt(db,goal,memo,**options)
    return memo[key]


def _iteration_receipt(db, goal, memo, *, learned=False, experience=False,step=None):
    from . import agent_local, agent_memory, agent_outcomes, client_expenses
    try:
        if not agent_outcomes.installed(db):
            return
        # An external operation's effect receipt is not a condition on what
        # the agent has already observed or written in its private work.
        # The same recorded private inference supports its internal learning.
        item = _iteration(db, goal, evidence=not experience, experience=experience)
        if not item:
            return
        row, saved, config = item
        explicit=step is not None
        if not explicit:
            if (row["state"] != "completed" or row["phase"] != "done" or not 1 <= row["step"] <= config["steps"]
                    or not _safe(goal, row["objective"], row["brief"], row["result"])):
                return
            step = row["step"] - 1
        elif (not experience or type(step) is not int or not 0<=step<row["step"]<=config["steps"]
                or not _safe(goal,row["objective"],row["brief"])):
            return
        key = agent_local.decision_key(row["identity"], goal, step)
        checkpoint = db.execute("""SELECT value,receipt FROM checkpoints
            WHERE goal=? AND step=? AND phase='iterate'""", (goal, step)).fetchone()
        if not checkpoint:
            return
        run = db.execute("""SELECT r.* FROM agent_model_runs r
            JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
            WHERE r.actor=? AND r.request_id=? AND s.goal=? AND s.task='iteration'""",
            (row["actor"], key, goal)).fetchone()
        if not run:
            return
        value, usage = json.loads(checkpoint["value"]), json.loads(checkpoint["receipt"])
        proposal = json.loads(run["proposed"] or "null")
        if isinstance(proposal,dict):
            proposal.pop("own_effects",None)
            proposal.pop("own_requests",None)
        if (run["state"] != "completed" or run["kind"] != "ordinary" or run["scope"] != "private"
                or run["delegate"] or run["check_id"] or run["plan_digest"] or run["payer"] != config["payer"]
                or run["objective"] != client_expenses.objective_id(row["objective"])
                or run["route"] not in config["routes"] or not isinstance(proposal,dict)
                or any(usage.get(k)!=run[k] for k in ("route","effort","usage_ref"))):
            return
        if explicit:
            # The private remember function belongs to this actual completed
            # model step. An unfinished goal or later route choice cannot
            # make the earlier recorded experience disappear.
            if (proposal.get("reflected") is not True or value.get("reflected") is not True
                    or value.get("action")!=proposal.get("action") or value.get("text")!=run["text"]):
                return
        else:
            expected_fields={"action","next"}
            if config.get("assignment") and "task_update" in proposal:
                from . import agent_assignment
                agent_assignment.selected_update(proposal["task_update"],config["assignment"]["deliveries"])
                expected_fields.add("task_update")
            if proposal.get("reflected") is True:
                expected_fields.add("reflected")
            if (run["route"] != saved["route"] or run["effort"] != saved["effort"]
                    or set(proposal) != expected_fields
                    or proposal["action"] != "answer" or value != dict(proposal,text=run["text"])
                    or run["text"] != row["result"] or not (run["text"] or proposal.get("task_update") or proposal.get("reflected") is True)):
                return
        supplied=usage.get("provided_inputs",{})
        # A committed learned conclusion keeps its immutable original
        # receipt. Live exact history/recovery still requires current sources.
        lineage=agent_memory.iteration_context(db,goal,step+1,memo=memo,_receipt_links=learned)
        if lineage is None:
            return
        # Billing can be reconciled later without rewriting the observation.
        # Keep the completed action, provider route and exact local content.
        return agent_store.digest([row["identity"],row["actor"],goal,step,
                    row["objective"],row["brief"],row["arguments"],value,key,run["digest"],run["usage_ref"],
                    run["route"],run["effort"],run["payer"],lineage["pins"],*([supplied] if supplied else [])])
    except (KeyError,IndexError,TypeError,ValueError):
        return


def _practice(db, local, args=()):
    # A practice note can repeat an assigned objective. Require the originating
    # personal exercise as well as its still-active private tool version.
    # An exact work open needs only the tools named by those plans. Avoid
    # loading the agent's entire toolbox for a single completed exercise.
    selected = "" if not args else """ AND t.id IN (
        SELECT json_extract(value,'$.tool.id') FROM checkpoints
        WHERE goal IN (SELECT value FROM json_each(?)) AND phase IN ('plan','decision')
        AND json_valid(value))"""
    live = {(key, version, digest) for key, version, digest in db.execute("""
        SELECT t.id,v.version,v.digest FROM agent_tools t JOIN agent_tool_versions v
        ON v.tool=t.id AND v.version=t.personal JOIN person p ON p.actor=t.author
        WHERE t.shared=0 AND v.origin IN ('authored','examples-v1')
        AND v.state IN ('private','pending','checked')"""+selected, args)}
    lessons, plans = set(), {}
    if live:
        for goal, phase, action, key, version, digest in db.execute(f"""
                SELECT goal,phase,coalesce(json_extract(value,'$.decision'),json_extract(value,'$.action')),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.id' ELSE '$.tool.id' END),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.version' ELSE '$.tool.version' END),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.digest' ELSE '$.tool.digest' END)
                FROM checkpoints WHERE phase IN ('learn','plan','decision') AND json_valid(value)
                AND goal IN ({local}) ORDER BY rowid""", args):
            current = (key, version, digest) in live
            if phase != "learn":
                plans[goal] = current
            if current and action in ("author", "revise"):
                lessons.add(agent_store.digest([key, version]))
    return lessons, plans


def _safe(key, *fields):
    try:
        agent_store.identifier(key)
        for value in fields:
            agent_store.text(value, 64000, empty=True)
    except ValueError:
        return False
    return not any("join1_" in part or _CREDENTIAL.search(part) for part in (key, *fields))


_CONVERSATION=("sender","thread","name","kind")


def observation_identity(body):
    """Use the screened original sender and conversation even on a short excerpt."""
    if body.get("source") not in ("studio_chat","studio_callbacks"):
        return {}
    return {k:body[k] for k in _CONVERSATION if k in body}


def observation_flow(body):
    """Keep the screened direction, timing and predecessor on every source view."""
    return {k:body[k] for k in ("direction","speech","timing","delivery","recipient","supersedes") if k in body}


def observation_text(item):
    """Only the same screened attribution and visible prose for lookup or recall."""
    body=item["body"]
    if body.get("withheld"):
        return ""
    label=body.get("name") or body.get("role") or ""
    if body.get("speech"):
        label+=f" [{body['speech']}]"
    line="\n".join(str(v) for v in (label,body.get("title"),body.get("subject") if body.get("subject")!=body.get("title") else "",body.get("text")) if v)
    if values:=body.get("coordination",{}).get("facts",{}).get("values"):
        line+="\n"+agent_store.encode(values)
    if "card_data" in body:
        line+="\n"+agent_store.encode(body["card_data"])
        if body.get("card_actions"):
            line+="\n"+agent_store.encode(body["card_actions"])
    elif body.get("attachment"):
        line+="\n"+agent_store.encode(body["attachment"])
    if body.get("files"):
        # The selected source is a reference, never the actual document bytes.
        line+="\nShared files: "+agent_store.encode(body["files"])
    return line if line and _safe("observation",line) else ""


def _attribution(record):
    """Rank the original correspondence labels separately from the author's words."""
    return "\n".join(filter(None,(record.get("claimed_sender"),record.get("recipient"))))


def observation_search_text(item, *, line=None):
    """Use only the screened source projection and its visible attribution."""
    body=item["body"]
    if body.get("withheld"):
        return ""
    if line is None:
        line=observation_text(item)
    return "\n".join(filter(None,(_attribution(body),line)))


def work_observation_id(goal, step):
    return f"work:{goal}:{step}"


def _work_observation_key(ident):
    match=re.fullmatch(r"work:([0-9a-f]{32}):(0|[1-9][0-9]{0,18})",ident)
    return (match[1],int(match[2])) if match and int(match[2])<2**63 else None


def _work_scope(db, goal):
    from . import agent_memory
    row=(db.execute("SELECT scope FROM agent_goal_scope WHERE goal=?",(goal,)).fetchone()
         if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_scope'").fetchone() else None)
    return (row[0] if row else "")==agent_memory.owner(db)


def _recorded_work_update(db, work, proposal):
    """An actual selected update remains experience; its delivery is separate."""
    from . import agent_assignment, agent_iterative
    try:
        config=json.loads(agent_iterative.policy(db,work["id"])["config"])
        selected=agent_assignment.selected_update(proposal["task_update"],config["assignment"]["deliveries"])
        operation,=db.execute("SELECT operation FROM goal_operations WHERE goal=?",(work["id"],)).fetchone()
    except (KeyError,TypeError,ValueError,AttributeError):
        return
    body=selected["body"]
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone():
        return body,"selected"
    rows=db.execute("SELECT checksum,payload,result FROM peer_outbox WHERE operation=?",(operation+"-output",)).fetchall()
    if len(rows)!=1:
        return body,"selected"
    try:
        row=rows[0]; request=json.loads(row["payload"]); result=json.loads(row["result"] or "null")
        target=json.loads(work["brief"])["id"]
        if (agent_store.digest(request)!=row["checksum"] or request.get("operation")!=operation+"-output"
                or request.get("action")!="task" or request.get("target")!=target
                or request.get("step")!=selected["step"] or request.get("body")!=body
                or request.get("member")!="" or request.get("progress")!=selected.get("progress")):
            return body,"selected"
        if (not isinstance(result,dict) or result.get("target")!=target or result.get("step")!=selected["step"]
                or type(result.get("id")) is not int or result["id"]<1):
            return body,"unconfirmed"
        return body,"confirmed"
    except (KeyError,TypeError,ValueError,AttributeError):
        return body,"selected"


def _work_response(db,current,work,row,value,usage,memo=None,*,_receipt_links=False):
    """An actual authored response, not an internal choice or computed help status."""
    from . import agent_local,agent_memory,client_expenses
    if not isinstance(value,dict) or not isinstance(usage,dict):
        return
    goal,step,phase=row["goal"],row["step"],row["phase"]
    run=db.execute("""SELECT r.* FROM agent_model_runs r
        JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
        WHERE r.actor=? AND r.request_id=? AND s.goal=? AND s.task=?""",
        (current.actor,agent_local.decision_key(current.identity,goal,step),goal,
         "iteration" if phase=="iterate" else "decision")).fetchone()
    if (not run or run["state"]!="completed" or run["kind"]!="ordinary" or run["scope"]!="private"
            or (run["delegate"] and phase!="decision") or run["check_id"] or run["plan_digest"]
            or run["objective"]!=client_expenses.objective_id(work["objective"])
            or any(usage.get(k)!=run[k] for k in ("route","effort","usage_ref"))):
        return
    proposal=json.loads(run["proposed"] or "null")
    if not isinstance(proposal,dict):
        return
    proposal.pop("own_requests",None)
    proposal.pop("own_effects",None)  # Actor-local observed facts are not checkpoint arguments.
    action=proposal.get("action")
    authored=proposal.get("assistant_text")
    authored=authored if isinstance(authored,str) and authored.strip() else None
    update=_recorded_work_update(db,work,proposal) if phase=="iterate" and proposal.get("task_update") else None
    if phase=="decision" and authored:
        if (value.get("assistant_text")!=authored or value.get("goal")!=goal
                or action in _WORK_RESPONSE_TYPES and (value.get("action")!=action or value.get("text")!=run["text"])):
            return
    elif value.get("action")!=action or value.get("text")!=run["text"]:
        return
    if not authored and not update and (action not in _WORK_RESPONSE_TYPES or not run["text"]):
        return
    if phase=="iterate":
        # The exact completed model text is already bound to this checkpoint.
        # Tool plans, opaque selectors and generated implementation pins are
        # separate host metadata; they cannot rewrite that actual own text.
        if (value.get("assistant_text")!=authored if authored else value!=dict(proposal,text=run["text"])):
            return
    elif not authored and (value.get("state")!="help" or value.get("goal")!=goal):
        return
    # Named checkpoint replay remains immutable. Reusing its text as a
    # current memory has the same source-withdrawal boundary as a finished
    # answer, including earlier decisions in the same iterative goal.
    links={}
    if phase=="iterate":
        lineage=agent_memory.iteration_context(db,goal,step+1,memo=memo,_receipt_links=_receipt_links)
        if lineage is None:
            return
        if _receipt_links:
            links=lineage
    elif usage.get("memory_context"):
        source=dict(id=goal,step=step,request_id=run["request_id"],digest=run["digest"],
                    usage_ref=run["usage_ref"],memory_context=usage["memory_context"])
        if _receipt_links:
            if (links:=agent_memory.work_context_links(db,source)) is None:
                return
        elif not agent_memory.work_context_current(db,source,memo):
            return
    elif db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone() and db.execute(
            "SELECT 1 FROM agent_iteration_context WHERE goal=? AND step=?",(goal,step)).fetchone():
        return  # Do not reopen a source-bound decision as source-free.
    if update:
        # Its private terminal answer already has the final goal's own ID.
        return "task_update",update[0],links,update[1],None
    if action in _WORK_RESPONSE_TYPES and run["text"]:
        return _WORK_RESPONSE_TYPES[action][0],run["text"],links,None,authored if authored!=run["text"] else None
    return "authored_text",authored,links,None,None


def _tool_fields(objective,name,result):
    return (objective,name,result if isinstance(result,str) and result else agent_store.encode(result))


def _work_observations(db, agent=None, *, only=None, recent=None, memo=None, _receipt_links=None, terms=()):
    """Project recorded work observations/responses, not another history store."""
    from . import agent_memory, agent_public_scope, agent_tools, agent_outcomes, agent_iterative, agent_studio_turn
    current=_actor(db)
    if agent and (agent.identity,agent.actor)!=(current.identity,current.actor):
        return
    if not agent_outcomes.installed(db) or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone():
        return
    source,where,args="checkpoints c",[],[]
    if only is not None:
        keys=[key for ident in only if (key:=_work_observation_key(ident))]
        if not keys:
            return
        # Seek each exact (goal,step) rather than scanning all history.
        source="json_each(?) k CROSS JOIN checkpoints c ON c.goal=json_extract(k.value,'$[0]') AND c.step=json_extract(k.value,'$[1]')"
        args.append(agent_store.encode(keys))
    elif recent is None:
        # Every work observation requires local origin, including attention.
        source="originated o CROSS JOIN checkpoints c ON c.goal=o.goal"
    actions=",".join("?" for _ in _WORK_RESPONSE_TYPES)
    args.extend(_WORK_RESPONSE_TYPES)
    if _receipt_links is not None:
        where.append("c.phase IN ('iterate','decision')")
    if recent is not None:
        if not agent_memory.settings(db):
            return
        # The ordinary bounded window shows a goal's final answer once it
        # exists; earlier observations/responses remain searchable and openable.
        # An ordinary exact tool delivery has no authored final answer.
        # Keep its original observation as the current work source instead.
        terminal=("NOT EXISTS (SELECT 1 FROM agent_iteration_context x WHERE x.goal=g.id AND x.step=g.step-1 AND x.retired=0)"
                  if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone() else "1")
        where.extend([f"(g.state!='completed' OR c.phase='failed' OR (c.phase='tool' AND {terminal}) OR (c.phase='iterate_tool' AND c.step=g.step-1 AND {terminal}) OR (c.phase IN ('iterate','decision') AND CASE WHEN json_valid(c.value) THEN (json_type(c.value,'$.assistant_text')='text' OR json_type(c.value,'$.task_update')='object') ELSE 0 END))",
                      "c.rowid IN (SELECT rowid FROM checkpoints ORDER BY recorded DESC,rowid DESC LIMIT ?)"])
        args.append(recent)
    extra=" AND "+" AND ".join(where) if where else ""
    goals={}
    search=""
    if terms:
        # An assigned update may take its wording from the original proposal.
        reserved="g.id IN (SELECT goal FROM reserved_goals)" if agent_store._reservations(db) else "0"
        search=f",g.objective,{reserved} AS reserved"
    for row in db.execute(f"""SELECT c.goal,c.step,c.phase,c.value,c.recorded,c.position,p.value AS choice{search}
        FROM {source} CROSS JOIN goals g ON g.id=c.goal
        LEFT JOIN checkpoints p ON c.phase IN ('iterate_tool','tool','failed') AND p.goal=c.goal AND p.step=c.step-1 AND p.phase IN ('iterate','plan','decision')
        WHERE (c.step<g.step OR (c.phase='failed' AND c.step=g.step AND g.phase='tool')) AND typeof(c.recorded)='integer' AND (
            c.phase IN ('iterate_tool','tool')
            OR (c.phase='failed' AND p.phase IN ('plan','decision') AND CASE WHEN json_valid(p.value)
                THEN json_type(p.value,'$.tool')='object' ELSE 0 END)
            OR (c.phase IN ('iterate','decision') AND CASE WHEN json_valid(c.value) THEN
                (json_extract(c.value,'$.action') IN ({actions}) OR (json_type(c.value,'$.assistant_text')='text' OR (c.phase='iterate' AND json_type(c.value,'$.task_update')='object'))) ELSE 0 END)){extra}""",args):
        goal,step=row["goal"],row["step"]
        ordinary=row["phase"] in ("decision","tool","failed")
        if not _work_observation_key(work_observation_id(goal,step)):
            continue
        value=None
        if terms and not row["reserved"] and row["phase"] in ("iterate","decision"):
            # Only rule out misses. Every hit still needs its exact receipt.
            try:
                value=json.loads(row["value"])
            except (TypeError,ValueError):
                continue
            if isinstance(value,dict):
                fields=(row["objective"],value.get("assistant_text",""),value.get("text",""))
                if all(isinstance(field,str) for field in fields) and not _score(fields,terms):
                    continue
        cache=(goal,ordinary)
        if cache not in goals:
            work=None
            if recent is None or _work_scope(db,goal):
                if ordinary:
                    work=db.execute(f"""SELECT g.objective FROM goals g WHERE g.id=? AND g.context='private' AND g.memories='[]'
                        AND g.id IN ({_local_goals(db,exact=True,withdrawal_links=_receipt_links is not None)}) AND NOT EXISTS (
                            SELECT 1 FROM agent_model_trials WHERE goal=g.id)""",(goal,)).fetchone()
                elif iteration:=_iteration(db,goal,experience=True,withdrawal_links=_receipt_links is not None):
                    work=iteration[0]
            goals[cache]=work
        work=goals[cache]
        attention_work=False
        if not work and row["phase"]=="iterate_tool":
            # A local-attention goal is not an ordinary work answer. Its
            # committed signed action can still be the actor's own experience.
            try:
                saved=agent_iterative.policy(db,goal)
                config=json.loads(saved["config"]) if saved else {}
            except (KeyError,ValueError,TypeError):
                continue
            if config.get("identity")==current.identity and config.get("local_attention"):
                work=db.execute("""SELECT g.* FROM goals g JOIN originated o ON o.goal=g.id
                    WHERE g.id=? AND g.context='private' AND g.memories='[]'""",(goal,)).fetchone()
                attention_work=bool(work)
        if not work:
            continue
        public=agent_public_scope.history(db,goal)
        if public and public["begin"]<=step and (public["end"] is None or step<=public["end"]):
            continue
        try:
            if value is None:
                value=json.loads(row["value"])
            choice=json.loads(row["choice"]) if row["phase"] in ("tool","failed","iterate_tool") else None
            # Reject unrelated ordinary tool rows before loading proof. The planned
            # name and checkpoint result can rule out a match, never establish one.
            if terms and row["phase"] in ("tool","failed"):
                fields=_tool_fields(work["objective"],choice["tool"]["name"],value)
                if not _score(fields,terms):
                    continue
            failed=row["phase"]=="failed"
            request=agent_store.digest([current.identity,goal,step]) if failed else None
            if failed and not db.execute("""SELECT 1 FROM agent_model_steps
                WHERE actor=? AND usage_ref=? AND goal=? AND task='tool'""",
                (current.actor,"wasm:"+agent_tools.wasm.digest([current.actor,request]),goal)).fetchone():
                continue
            receipt=db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND step=?",(goal,step)).fetchone()
            usage=json.loads(receipt[0])
            key=work_observation_id(goal,step)
            if failed:
                usage=usage["tool_receipt"]
            if row["phase"] not in ("iterate_tool","tool","failed"):
                if (response:=_work_response(db,current,work,row,value,usage,memo,
                                             _receipt_links=_receipt_links is not None)) and _safe(key,work["objective"],response[1]):
                    kind,result,links,status,private=response
                    if private and not _safe(key,private):
                        private=None
                    if _receipt_links is not None:
                        _receipt_links[key]=links  # Internal withdrawal ancestry only, never model context.
                    source_meta={}
                    if kind=="task_update":
                        card=json.loads(work["brief"])
                        source_meta=dict(direction="outgoing" if status=="confirmed" else "local_intent",source_status=status,target=card["id"],
                            **({"source_audience":card["audience"]} if "audience" in card else {}))
                    yield key,"work",row["recorded"],row["position"],(work["objective"],private or "",result),dict(
                        audience="agent_private",who="self",origin="internal",source_kind=kind,goal=goal,step=step,**source_meta)
                continue
            if row["phase"]=="iterate_tool" and "studio" in usage:
                saved=agent_iterative.policy(db,goal)
                config=json.loads(saved["config"])
                request=agent_store.digest([current.identity,goal,step])
                if config.get("identity")!=current.identity or usage.get("studio")!=request:
                    continue
                original=agent_studio_turn.load(db,goal,request)
                if not original or original["route"]!=saved["route"]:
                    continue
                actual,proof,record=agent_studio_turn.expected(db,goal,request,config)
                if (actual!=value or proof!=usage or
                        choice.get("tool_plan")!=dict(studio=record["kind"],pin=agent_store.digest(record["plan"]))):
                    continue
                # Same bounded local projection the original decision receives.
                # Do not expose the saved action plan or private arguments.
                visible,=agent_studio_turn.projection([record])
                result=agent_store.encode(visible["result"])
                name="Studio "+record["kind"]
                if _safe(key,work["objective"],name,result):
                    yield key,"work",row["recorded"],row["position"],(work["objective"],name,result),dict(
                        audience="agent_private",tool=name,who=name,origin="internal",source_kind="tool_result",
                        goal=goal,step=step,ok=actual["ok"])
                continue
            if attention_work:
                continue
            pin=usage["tool"]
            request=request or agent_store.digest([current.identity,goal,step])
            planned=choice["tool"] if ordinary else choice["tool_plan"]["tool"]
            if (not ordinary and set(usage)!={"tool","usage_ref"} or planned!=pin
                    or usage["usage_ref"]!="wasm:"+agent_tools.wasm.digest([current.actor,request])):
                continue
            tool,receipt=agent_tools._verified_run(db,current.actor,usage["usage_ref"])
            if any(tool[k]!=pin[k] for k in ("id","name","version","digest")):
                continue
            expected=dict(ok=True,value=receipt["value"]) if receipt["ok"] else dict(ok=False,error=receipt["error"])
            if ordinary:
                if (receipt["ok"] is not (not failed)
                        or value!=receipt["error" if failed else "value"] or any(
                        usage.get(k)!=receipt.get(k) for k in ("fuel","elapsed_ns","module_sha256"))):
                    continue
            elif value!=expected:
                continue
            result=receipt["value"] if receipt["ok"] else receipt["error"]
            fields=_tool_fields(work["objective"],tool["name"],result)
            if _safe(key,*fields):
                yield key,"work",row["recorded"],row["position"],fields,dict(
                    audience="agent_private",tool=tool["name"],who=tool["name"],origin="internal",source_kind="tool_result",
                    goal=goal,step=step,ok=receipt["ok"])
        except (ValueError,KeyError,TypeError,IndexError):
            continue


def model_observation_key(ident):
    if isinstance(ident,str) and ident.startswith("model:"):
        key=ident.removeprefix("model:")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_:.-]{0,99}",key):
            return key


def _model_observations(db,agent=None,*,only=None,recent=None,memo=None):
    """Own recorded natural text, read from its original completed private model request."""
    from . import agent_memory
    current=_actor(db)
    if agent and (agent.actor,agent.identity)!=(current.actor,current.identity):
        return
    if recent is not None and not agent_memory.settings(db):
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone():
        return
    args=[current.actor]
    material="text!=''" if only is None else "(text!='' OR json_type(proposed,'$.own_reply.id')='text')"
    where=f"""actor=? AND state='completed' AND {material} AND kind='ordinary' AND scope='private'
        AND NOT delegate AND check_id IS NULL AND plan_digest IS NULL
        AND json_type(proposed,'$.own_context')='object' AND coalesce(json_extract(proposed,'$.own_retired'),0)=0"""
    if only is not None:
        keys=[key for ident in only if (key:=model_observation_key(ident))]
        if not keys:
            return
        where+=" AND request_id IN (SELECT value FROM json_each(?))"
        args.append(agent_store.encode(keys))
    # Expose only the committed own text and its original private source
    # references, not the operation's arguments or other inference metadata.
    sql=("SELECT position,request_id,objective,started,text,"
         "json_extract(proposed,'$.own_context') AS source,json_extract(proposed,'$.own_reply') AS reply "
         "FROM agent_model_runs WHERE "+where)
    if recent is not None:
        sql+=" ORDER BY started DESC,position DESC"
    count=0
    for row in db.execute(sql,args):
        source=json.loads(row["source"])
        leaves={k:v for k,v in source.items() if k not in ("parents","recent")}
        text=row["text"]
        if row["reply"]:
            from .agent_mail_archive import reply_words
            if words:=reply_words(db,current,json.loads(row["reply"])):
                if not words[1] or only is None:
                    continue  # The canonical outgoing chat is already in the normal timeline.
                text=words[0]
        if not text or not _safe(row["request_id"],row["objective"],text) or not agent_memory._valid(db,leaves,memo):
            continue
        yield ("model:"+row["request_id"],"work",row["started"],row["position"],
               (row["objective"],"",text),dict(audience="agent_private",source_kind="authored_text"))
        count+=1
        if recent is not None and count>=recent:
            return


def effect_observation_key(ident):
    if isinstance(ident,str) and ident.startswith("effect:"):
        request,sep,index=ident.removeprefix("effect:").rpartition(":")
        if sep and model_observation_key("model:"+request) and re.fullmatch(r"0|[1-9][0-9]{0,9}",index):
            return request,int(index)


def _order_key(key):
    # A single receipt can settle many results in one second. Sort its
    # decimal ordinal at the full accepted width, keeping public IDs intact.
    if effect:=effect_observation_key(key):
        return f"effect:{effect[0]}:{effect[1]:010d}"
    return key


def _local_effect_observations(db,agent=None,*,only=None,recent=None,memo=None):
    """Actual local function outcomes, never provider prose or a proposed effect."""
    from . import agent_memory, agent_local_effects
    current=_actor(db)
    if agent and (agent.actor,agent.identity)!=(current.actor,current.identity):
        return
    if recent is not None and not agent_memory.settings(db):
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone():
        return
    args=[current.actor]
    where="""actor=? AND scope='private' AND kind IN ('ordinary','live')
        AND (json_type(proposed,'$.own_effects')='array' OR json_type(proposed,'$.own_requests')='array')"""
    if only is not None:
        keys={key[0] for ident in only if (key:=effect_observation_key(ident))}
        if not keys:
            return
        where+=" AND request_id IN (SELECT value FROM json_each(?))"
        args.append(agent_store.encode(sorted(keys)))
    # Native requests keep stable ordinals while a staged edit is pending.
    # A live session instead records each committed call, including repeats.
    sql="""SELECT json_extract(j.value,'$.position') AS position,r.request_id,j.key AS ordinal,j.value AS effect,
           CASE WHEN json_type(r.proposed,'$.own_requests')='array' THEN r.proposed END AS receipt
           FROM agent_model_runs r JOIN json_each(r.proposed,
             CASE WHEN json_type(r.proposed,'$.own_requests')='array' THEN '$.own_requests' ELSE '$.own_effects' END) j
           WHERE """+where
    if recent is not None:
        sql+=" ORDER BY json_extract(j.value,'$.at') DESC,position DESC"
    count=0
    for row in db.execute(sql,args):
        ident=f'effect:{row["request_id"]}:{row["ordinal"]}'
        if only is not None and ident not in only:
            continue
        item=json.loads(row["effect"])
        ok=True
        if row["receipt"] is not None:
            settled=agent_local_effects.settled(json.loads(row["receipt"]))
            if row["ordinal"] not in settled:
                continue  # Still pending its original work checkpoint.
            effect=settled[row["ordinal"]]
            ok=effect is not None
            item=effect if ok else dict(item,origins={},result=dict(ok=False))
        elif isinstance(item,dict) and item.get("result")==dict(ok=False):
            ok=False  # An admitted live tool's settled private failure.
        if (not isinstance(item,dict) or item.get("source") not in agent_local_effects.SOURCES
                or type(item.get("at")) is not int or not isinstance(item.get("origins"),dict)
                or not isinstance(item.get("name"),str) or not isinstance(item.get("result"),dict)):
            continue
        data=agent_local_effects.visible_result(item["result"])
        if item["name"]=="local_file":
            # Retain the fact and exact reference, not a second automatic
            # import of the explicitly requested file slice.
            data.pop("text",None)
            data.pop("matches",None)
        result=agent_store.encode(data)
        origins={k:v for k,v in item["origins"].items() if k not in ("parents","recent")}
        if not _safe(row["request_id"],item["name"],result) or not agent_memory._valid(db,origins,memo):
            continue
        yield ident,"work",item["at"],row["position"],(item["source"],item["name"],result),dict(
            audience="agent_private",source_kind="tool_result",tool=item["name"],who=item["name"],origin="internal",
            ok=ok,source_context=item["source"])
        count+=1
        if recent is not None and count>=recent:
            return


def previous_words(db,agent,*requests,packet):
    """Return the newest eligible prior view and whether any of it did not fit."""
    from . import agent_context
    ids=["model:"+key for key in requests]
    words={key:fields[-1] for key,_,_,_,fields,_ in _model_observations(db,agent,only=ids)}
    for key in reversed(ids):
        if key not in words:
            continue
        view=dict(speaker="you",basis="your past words only",text=words[key],source_id=key)
        def fits(value):
            return len(agent_store.encode(dict(packet,previous_action_text=value)).encode())<=63000
        if fits(view):
            return dict(previous_action_text=view),False
        short=agent_context._short(view)
        if short and fits(short):
            return dict(previous_action_text=short),True
        # An unexcerptable passage still has its exact local handle if it fits.
        omitted=dict(view,text="",excerpt=True)
        return (dict(previous_action_text=omitted) if fits(omitted) else {}),True
    return {},False


def _note_source(key,text,origin,at,order):
    """One typed local note projection for exact reads and their source receipts."""
    provided=re.fullmatch(r"goal-input:([a-f0-9]{32}):([0-9]+)",origin)
    if origin=="personal" or provided:
        source="note"
    elif origin=="local practice":
        source="practice"
    else:
        return None
    meta=dict(audience="agent_private")
    if provided:
        meta.update(source_kind="provided_input",origin="external",who="operator",
                    goal=provided[1],step=int(provided[2]))
    return key,source,at,order,(text,),meta


def _sources(db, agent=None, *, terms=(), include_observations=True, include_reflections=True,memo=None,only=None,current_work=False,work_filter=None):
    from . import agent_observation_turn as attention, agent_memory
    # A previously selected page names exact local IDs. Reopen only those
    # records, including any original note dependencies of a work result.
    native=None if only is None else sorted(key for key in only
        if key.partition(":")[0] not in {*attention.SOURCES,"reflection"})
    local = (_local_goals(db,within="SELECT value FROM json_each(?)" if native is not None else None,include_assignments=True)
             if native is None or native else None)
    practice = None
    def practices(*, plans=False):
        nonlocal practice
        if practice is None:
            # Notes are visited before completed work and may need provenance
            # from another goal. An exact plan alone needs only selected goals.
            exact = native is not None and plans
            practice = (_practice(db,_local_goals(db,within="SELECT value FROM json_each(?)" if exact else None),
                                  (agent_store.encode(native),) if exact else ())
                        if local is not None else (set(),{}))
        return practice
    notes = set()
    note_filter="" if native is None else """ AND (m.id IN (SELECT value FROM json_each(?))
        OR m.id IN (SELECT j.value FROM goals g,json_each(g.memories) j
                    WHERE g.id IN (SELECT value FROM json_each(?))))"""
    args=() if native is None else (agent_store.encode(native),)*2
    # For a history search, load the withdrawn memory IDs once rather than
    # scanning the selection ledger for every note. The stored refs are
    # non-null. Keep exact opens on their short-circuiting receipt lookup.
    withdrawn = "s.state IN ('withdrawing','withdrawn')"
    current = (f"m.id NOT IN (SELECT s.ref FROM selected s WHERE s.kind='memory' AND {withdrawn})"
               if native is None else
               f"NOT EXISTS (SELECT 1 FROM selected s WHERE s.kind='memory' AND s.ref=m.id AND {withdrawn})")
    for order, key, text, origin, at in db.execute("""
            SELECT position,id,text,provenance,created FROM memories m WHERE """+current+note_filter,args):
        if not _safe(key, text):
            continue
        record=_note_source(key,text,origin,at,order)
        if not record or record[1]=="practice" and key not in practices()[0]:
            continue
        notes.add(key)
        if only is None or key in only:
            yield record

    # One source-typed local timeline. The observation adapter rechecks
    # current placement/mailbox ownership and original source projection.
    # This explicit local read does not grant automatic model attention,
    # disposition, external reply or authority to reopen a private resource.
    from types import SimpleNamespace
    if agent is None:
        identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
        agent=SimpleNamespace(identity=identity,actor=actor,path=None)
    if include_observations:
        ids=[] if only is None else sorted(key for key in only if key.partition(":")[0] in attention.SOURCES)
        items=(attention.iter_observations(db,agent,list(attention.SOURCES),retained=None) if only is None
               else attention.open_ids(db,agent,ids,with_position=True) if ids else ())
        for item in items:
            body=item["body"]
            if not (line:=observation_text(item)):
                continue
            at=body.get("at",item["observed"])
            if type(at) is not int:
                continue
            meta=dict(pending=item["pending"],audience=body.get("audience","private"),**observation_identity(body))
            meta.update(observation_flow(body))
            meta.update({k:body[k] for k in ("claimed_sender","superseded","superseded_sources") if k in body})
            yield item["id"],item["source"],at,item["position"],(line,),meta

    # A reflection is a fallible interpretation, not a replay of the original.
    # Owner-response-specific memories stay in their own revalidated live
    # conversation context, never reopened as an offline fact.
    if include_reflections and agent_memory._present(db):
        views=agent_memory._perspectives(db,"personal")
        # Each independent ranked source has its own bounded lineage.
        # Preserve an explicit memo only for an exact nested source lookup.
        ids=[] if only is None else sorted(key.removeprefix("reflection:") for key in only if key.startswith("reflection:"))
        where="" if only is None else " AND id IN (SELECT value FROM json_each(?))"
        for row in db.execute("SELECT * FROM agent_insights WHERE scope='personal'"+where,
                              () if only is None else (agent_store.encode(ids),)):
            if record:=agent_memory._reflection_record(db,row,views,memo):
                id,source,at,line=(record.pop(k) for k in ("id","source","at","text"))
                yield id,source,at,row["position"],(line,),record

    yield from _work_observations(db,agent,only=only,memo=memo,terms=terms)
    yield from _model_observations(db,agent,only=only,memo=memo)
    yield from _local_effect_observations(db,agent,only=only,memo=memo)
    if local is None:
        return
    assignment = ("EXISTS (SELECT 1 FROM agent_goal_loops l WHERE l.goal=g.id "
                  "AND json_type(l.config,'$.assignment')='object')"
                  if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone() else "0")
    eligible=agent_memory.retired_work_clause(db) if current_work else ""
    context=("CASE WHEN json_valid(c.receipt) THEN json_extract(c.receipt,'$.memory_context') IS NOT NULL ELSE 1 END"
             if current_work else "0")
    # Traverse only originating goals. A transfer carries checkpoints, but
    # never the local origin of a goal. Order just rowids and times before
    # reading the full text. LIMIT -1 keeps SQLite from flattening the sort.
    work=f"""FROM ({local}) o CROSS JOIN goals g ON g.id=o.goal
             CROSS JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
             WHERE g.state='completed' AND g.phase='done'
             AND c.phase IN ('answer','decision','summarize','iterate'){eligible}"""
    if work_filter and native is None:
        work=f"""FROM (SELECT g.rowid gid,c.rowid cid {work}
                       ORDER BY c.recorded DESC,c.rowid DESC LIMIT -1) ranked
                 CROSS JOIN goals g ON g.rowid=ranked.gid
                 CROSS JOIN checkpoints c ON c.rowid=ranked.cid"""
    for order, key, question, brief, result, inputs, phase, at, assigned, bound in db.execute(f"""
            SELECT c.position,g.id,g.objective,g.brief,g.result,g.memories,c.phase,c.recorded,{assignment},{context}
            {work}""",
            () if native is None else (agent_store.encode(native),)):
        if not _safe(key, question, brief, result) or not set(json.loads(inputs)) <= notes:
            continue
        item=(key, "work", at, order, *_completed_work(question, brief, result, assigned))
        if work_filter and not work_filter(item):
            continue
        # Revalidate context-bound answers for model search, exact opens and
        # replay. Plain inputs keep their own checks. Exact tool deliveries
        # already appear as observations and require no authored summary.
        if current_work and (phase=="summarize" or phase in ("answer","decision") and bound):
            if (not isinstance(memo,_ContextMemo) or key not in memo.checked_work) and key not in _work_candidates(
                    db,agent,ident=key,authored=True,memo=memo):
                continue
        elif phase=="summarize" and not practices(plans=True)[1].get(key):
            continue
        if (assigned and phase != "iterate" or phase == "iterate" and not iteration_receipt(db,key,memo,experience=True)):
            continue
        yield item


def _completed_work(objective, brief, result, assigned):
    """Use the same completed result for current recall and historical withdrawal."""
    meta = dict(audience="agent_private")
    if assigned:
        meta["assignment"] = True
    return (objective, "" if brief == result else brief, result), meta


def _terms(text):
    return set(client_terms._terms(text))


def _score(fields, terms, identifiers=(), *, soft=(), attribution=""):
    return client_terms._match_score(" ".join((attribution, *fields)),terms,identifiers,soft)


def _note_sentences(text):
    """Keep each adjacent terminator and Unicode closing punctuation with its sentence."""
    start = 0
    for match in _NOTE_TERMINATORS.finditer(text):
        end = match.end()
        # ASCII neutral quotes are Po, unlike Unicode final/closing punctuation.
        while end < len(text) and (text[end] in "\"'" or unicodedata.category(text[end]) in ("Pe", "Pf")):
            end += 1
        yield text[start:end]
        start = end
    if start < len(text):
        yield text[start:]


def _snippet(text, terms, identifiers=(), *, soft=(), direct_note=False):
    if len(text.encode()) <= _FIELD:
        return text
    # Keep qualifications, abbreviations, signs and quantities intact. Include
    # adjacent sentences, especially short amendments following a matched fact.
    parts = [s.strip() for line in text.splitlines() for s in client_terms._sentences(line) if s.strip()]
    excerpt = _excerpt(parts, terms, identifiers, soft)
    if (direct_note and (not excerpt or identifiers or soft)
            and any(stop in text for stop in _NOTE_STOPS)):
        # Skipping an oversized paragraph can leave a weaker line. Compare
        # complete, readable excerpts and keep the original on ties.
        parts = [piece.strip() for part in parts for piece in _note_sentences(part) if piece.strip()]
        candidate = _excerpt(parts, terms, identifiers, soft)
        if not excerpt or (client_terms._match_score(candidate, terms, identifiers, soft)
                           > client_terms._match_score(excerpt, terms, identifiers, soft)):
            excerpt = candidate
    # A direct note may still contain readable, relevant complete sentences
    # when its ordinary strongest sentence exceeds the field bound.
    if not excerpt and direct_note and terms and not (identifiers or soft):
        candidate = _excerpt(parts, terms, readable=True)
        if client_terms._match_score(candidate, terms):
            return candidate
    return excerpt


def _excerpt(parts, terms, identifiers=(), soft=(), *, readable=False):
    if not parts:
        return ""
    # A spelling hint must not displace readable evidence with a sentence
    # that cannot fit. Older receipts keep their original sentence choice.
    candidates=(n for n,part in enumerate(parts) if not (identifiers or soft or readable) or len(part.encode())<=_FIELD)
    i = max(candidates, key=lambda n: (client_terms._match_score(parts[n],terms,identifiers,soft), n),default=None)
    if i is None:
        return ""
    excerpt = parts[i]
    if len(excerpt.encode()) > _FIELD:
        return ""
    for span in parts[i+1:]:
        if len((excerpt + " " + span).encode()) > _FIELD:
            break
        excerpt += " " + span
    for span in reversed(parts[:i]):
        if len((span + " " + excerpt).encode()) > _FIELD:
            break
        excerpt = span + " " + excerpt
    return excerpt


def _snippets(source, fields, terms, identifiers=(), *, soft=()):
    direct = source == "note"
    return tuple(_snippet(field, terms, identifiers=identifiers, soft=soft, direct_note=direct) for field in fields)


def _literal_window(text,terms):
    # An indivisible long sentence is still a memory. When sentence selection
    # cannot return usable evidence, keep a bounded literal window, labelled
    # as an excerpt; exact source continuation can recover the rest.
    if not terms:
        return text[:_FIELD].encode()[:_FIELD].decode(errors="ignore")
    # Ranking folds whole words. Walk the original only once, even when
    # expansion or combining marks give a match different source offsets.
    source=enumerate(text)
    position=folded=0
    def original(index):
        nonlocal position,folded
        if text.isascii():
            return index
        while folded<=index:
            position,char=next(source)
            folded+=len(client_terms._normalized(char))
        return position

    for match in client_terms._WORD.finditer(client_terms._normalized(text)):
        if match.group() not in terms:
            continue
        start=original(match.start())
        end=original(match.end()-1)+1
        # A trailing mark can belong to the word without producing any
        # folded characters. Include it in both the budget and the excerpt.
        while end<len(text) and not client_terms._normalized(text[end]):
            end+=1
        size=len(text[start:end].encode())
        if size>_FIELD:
            continue
        # Fit the whole source word before spending space on nearby text.
        lead=min((_FIELD+2)//3,_FIELD-size)
        left=text[max(0,start-lead):start].encode()[-lead:].decode(errors="ignore")
        return (left+text[start:start+_FIELD]).encode()[:_FIELD].decode(errors="ignore")
    return ""


def _ranked_parts(source,fields,terms,identifiers,soft,meta):
    parts=_snippets(source,fields,terms,identifiers,soft=soft)
    attribution=_attribution(meta) if terms else ""
    if any(parts) and (not terms or _score(parts,terms,identifiers,soft=soft,attribution=attribution)):
        return parts,False
    return _literal_parts(fields,terms,attribution=attribution),True


def _literal_parts(fields,terms,*,attribution=""):
    windows=tuple(_literal_window(field,terms) for field in fields)
    # The visible attribution can be the only match. Pair it with a bounded
    # excerpt without inserting the address into the author's own words.
    if terms and attribution and not any(windows) and _score((attribution,),terms):
        windows=tuple(_literal_window(field,()) for field in fields)
    return windows


def observation_excerpt(item,line,terms):
    """Keep readable reminders and use the same bounded fallback as lookup."""
    return _snippet(line,terms) or _literal_parts((line,),terms,attribution=_attribution(item["body"]))[0]


def _record(key, source, at, parts, meta):
    if source == "work":
        kind=meta.get("source_kind")
        labels = (("Work objective", "Tool", "Observed result") if kind=="tool_result"
                  else ("Work objective", "", "Own text") if kind=="authored_text"
                  else ("Work objective", "", "Own task update") if kind=="task_update"
                  else ("Work objective", "Own private text", _WORK_RESPONSE_TITLES[kind]) if kind in _WORK_RESPONSE_TITLES
                  else ("Work objective", "Assigned task (observed)", "Own answer") if meta.get("assignment")
                  else ("Question", "Evidence", "Answer"))
        text = "\n".join(f"{name}\n{part}" for name, part in zip(labels, parts) if part)
    else:
        text = parts[0]
    return dict(id=key, source=source, at=at, text=text, **meta)


def file_result(db,ident):
    """Exact already-authorized local tool result, without a new model prompt."""
    if not isinstance(ident,str) or not _work_observation_key(ident):
        raise ValueError("Choose an exact local work result.")
    for key,source,at,_,parts,meta in _work_observations(db,_actor(db),only={ident}):
        if (key==ident and meta.get("source_kind")=="tool_result" and meta.get("ok")
                and meta.get("audience")=="agent_private"):
            return parts[-1],_record_stamp(_record(key,source,at,parts,meta))
    raise ValueError("The original local work result is no longer available.")


def open_local_record(db,ident,memo=None,*,current_work=False):
    """Exact local record or built-in reference. No filesystem or remote selectors."""
    from . import agent_memory
    if not isinstance(ident,str):
        return None
    if ident.startswith("guide:"):
        from . import guide_sources
        if body:=guide_sources.reference(ident):
            return dict(id=ident,source="guide",origin="local",who="Studio worker",at=None,
                        audience="public",text=body)
        return None
    if ident.startswith("reflection:"):
        return agent_memory.open_reflection(db,ident,memo=memo)
    for key,source,at,_,parts,meta in _sources(db,include_observations=False,include_reflections=False,memo=memo,only={ident},current_work=current_work):
        if key==ident:
            return _record(key,source,at,parts,meta)


SELECTION_SCHEMA=dict(type="object",properties=dict(
    query=dict(type="string"),cursor=dict(type="string"),
    open=dict(type="array",items=dict(type="string"))),
    required=["query","cursor","open"],additionalProperties=False)
LOOKUP_GUIDE=(" Recent context may omit records. Empty fields for newest first. Search by query or put IDs "
              "in open with empty query and cursor. For orientation use guide:startup, guide:sdk or guide:index. "
              "Keep the same selection with a returned cursor. A range counts text characters then links.")
READ_GUIDE=(LOOKUP_GUIDE+" Private memory and built-in references only. No external reads or disclosure.")


def selection(value):
    """One read-only local history selector. Never a signed Studio request."""
    if (type(value)is not dict or set(value)!={"query","cursor","open"}
            or not isinstance(value["query"],str) or len(value["query"])>200
            or not isinstance(value["cursor"],str) or len(value["cursor"])>900
            or not isinstance(value["open"],list) or len(value["open"])>4
            or any(not isinstance(k,str) or not 0<len(k)<=128 for k in value["open"])
            or len(set(value["open"]))!=len(value["open"])
            or value["open"] and (value["query"] or value["cursor"] and not value["cursor"].startswith("record1_"))
            or not value["open"] and value["cursor"].startswith("record1_")):
        raise ValueError("Choose a local topic/page or distinct exact source links.")
    if not _safe("history",value["query"]):
        raise ValueError("Keep credentials out of history selectors.")
    return value


def _actor(db):
    from types import SimpleNamespace
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    return SimpleNamespace(identity=identity,actor=actor,path=None)


def exact_record(db,ident,agent=None,memo=None,*,current_work=False):
    """Exact currently authorized record, with no outbound mailbox reply authority."""
    from . import agent_observation_turn as attention
    if not agent:
        agent=_actor(db)
    if ident.partition(":")[0] not in attention.SOURCES:
        raw=open_local_record(db,ident,memo,current_work=current_work)
    else:
        items=attention.open_records(db,agent,[ident])["items"]
        raw=items[0] if items else None
    if not raw:
        return None
    return {k:v for k,v in raw.items() if k not in ("reply_allowed","reply_purpose")}


def _record_stamp(record):
    # Only these fields can change on the same retained source. A signed
    # history reread can supply a chat predecessor after the initial event.
    mutable={"pending"}
    if record.get("source")=="studio_chat":
        mutable.add("supersedes")
    if record.get("source_kind")=="task_update":
        mutable.update(("direction","source_status"))
    return agent_store.digest({k:v for k,v in record.items() if k not in mutable})


def _linked_rows(page):
    return [row["id"] for row in page["items"] if row["source"]=="studio_chat" and "supersedes" in row]


def record_evidence(db,ident,agent=None,memo=None,*,current_work=False):
    """The current exact record and its original source pin, in the same read."""
    # A malicious/corrupt circular pointer must not keep reopening itself.
    memo={("local-record",ident,current_work):None} if memo is None else memo
    try:
        if record:=exact_record(db,ident,agent,memo,current_work=current_work):
            return record,_record_stamp(record)
    except (ValueError,RecursionError):
        pass
    return None,None


class _ReadRows:
    """A separate cursor over rows already read in this exact snapshot."""
    def __init__(self, rows):
        self.rows=iter(rows)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.rows)

    def fetchone(self):
        return next(self.rows,None)

    def fetchall(self):
        return list(self.rows)


class _RecallRead:
    """Read-local SQL memo; no validated authority or reference budget is shared."""
    def __init__(self, db):
        self.db=db
        self.rows={}
        self.proofs={}

    def __getattr__(self, name):
        return getattr(self.db,name)

    def execute(self, sql, args=()):
        # Only a transaction gives us a stable snapshot. Memoize read calls
        # and the existing bounded SELECT CTE, not arbitrary statements.
        prefix=sql.lstrip().upper()
        if self.db.in_transaction is not True or isinstance(args,dict) or not prefix.startswith(("SELECT","WITH WANTED AS (SELECT")):
            self.rows.clear()
            self.proofs.clear()
            return self.db.execute(sql,args)
        key=(sql,tuple((type(value),value) for value in args))
        if key not in self.rows:
            self.rows[key]=tuple(self.db.execute(sql,args))
        return _ReadRows(self.rows[key])


def _recall_read(db):
    return db if isinstance(db,_RecallRead) or db.in_transaction is not True else _RecallRead(db)


class _ContextMemo(dict):
    """Collect distinct local dependencies and shared observations during exact validation."""
    def __init__(self, *, direct=False, reminders=False):
        super().__init__()
        self.direct = direct
        self.observations = set()
        self.notes = {}
        self.records = {}
        self.studio_reads = {}
        self.unqualified = set() if reminders else None
        self.checked_work = set()

    def absorb(self, other):
        self.observations.update(other.observations)
        self.notes.update(other.notes)
        self.records.update(other.records)
        self.studio_reads.update(other.studio_reads)
        self.checked_work.update(other.checked_work)
        if self.unqualified is not None:
            self.unqualified.update(other.unqualified or ())

    def references(self, *extra):
        reads = (("studio_reads", goal) for goal in self.studio_reads)
        return self.observations.union(self.notes, self.records, reads, self.unqualified or (), *extra)

    def over_limit(self, *extra):
        from . import agent_history
        return len(self.references(*extra)) > agent_history.MAX_REFERENCES


def record_pin(db,ident,agent=None,memo=None,*,current_work=False):
    memo={} if memo is None else memo
    current_work=current_work or isinstance(memo,_ContextMemo)
    key=("local-record",ident,current_work)
    if key in memo:
        return memo[key]
    memo[key]=None
    record,pin=record_evidence(db,ident,agent,memo,current_work=current_work)
    if record is not None:
        if isinstance(memo, _ContextMemo):
            from . import agent_observation_turn as attention
            if record["source"] in attention.SOURCES:
                memo.observations.add(ident)
            elif record["source"] in ("note", "practice", "guide") or record["source"]=="work" and record.get("source_kind")=="tool_result":
                memo.records[ident] = pin
        memo[key]=pin
        memo["local-record-source",ident]=record["source"]
    return memo[key]


def record_source(db,ident,expected,memo=None):
    """Return only the source kind of the same current exact local pin."""
    memo={} if memo is None else memo
    if expected and record_pin(db,ident,memo=memo,current_work=True)==expected:
        return memo.get(("local-record-source",ident))


def _work_candidates(db, agent, *, limit=None, ident=None, authored=False, memo=None):
    """Only this actor's private, unassisted work in the current placement."""
    from . import agent_memory, agent_outcomes
    if not agent_memory.settings(db):
        return set()
    current = _actor(db)
    if agent and (agent.identity, agent.actor) != (current.identity, current.actor):
        return set()
    scope = agent_memory.owner(db)
    # Seek the tail *before* testing eligibility. A long run of unrelated
    # checkpoints can age a result out of automatic recall, never out of an
    # exact receipt check or the agent's explicit history.
    if limit is None:
        where, args = "g.id=?", [ident]
    else:
        where = "c.rowid IN (SELECT rowid FROM checkpoints ORDER BY recorded DESC,rowid DESC LIMIT ?)"
        args = [limit]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_scope'").fetchone():
        where += " AND coalesce((SELECT scope FROM agent_goal_scope WHERE goal=g.id),'')=?"
        args.append(scope)
    elif scope:
        return set()
    if agent_outcomes.installed(db):
        where += " AND NOT EXISTS (SELECT 1 FROM agent_model_trials WHERE actor=? AND goal=g.id)"
        args.append(current.actor)
    elif authored:
        return set()
    # A loop's exact receipt is checked by the history reader. A missing
    # or replaced terminal step cannot turn it into an ordinary answer.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone():
        where += " AND (c.phase='iterate' OR NOT EXISTS (SELECT 1 FROM agent_goal_loops WHERE goal=g.id))"
    where += agent_memory.retired_work_clause(db)
    candidates = f"""FROM checkpoints c
        JOIN goals g ON g.id=c.goal AND c.step=g.step-1 WHERE {where}
        AND g.context='private' AND g.memories='[]' AND g.state='completed' AND g.phase='done'
        AND typeof(c.recorded)='integer' AND g.result!=''
        AND CASE WHEN NOT json_valid(c.value) THEN 0
                 WHEN c.phase IN ('answer','summarize') THEN json_extract(c.value,'$')=g.result
                 WHEN c.phase='decision' THEN json_extract(c.value,'$.action')='answer'
                      AND json_extract(c.value,'$.state')='completed' AND json_extract(c.value,'$.goal')=g.id
                      AND json_extract(c.value,'$.text')=g.result
                 ELSE c.phase='iterate' END"""
    if not authored:
        return {key for key, in db.execute("SELECT g.id " + candidates, args)}

    # The final checkpoint can be a verbatim passage or an exact tool
    # delivery. Seek its original model run from the bounded checkpoint
    # window. Starting at the actor's model ledger would scan every step.
    from . import agent_local, agent_models
    rows = db.execute(f"""SELECT w.id,w.step,w.phase,r.request_id,r.route,r.digest,r.usage_ref,
              json_extract(w.receipt,'$.memory_context') AS memory_context
        FROM (SELECT g.id,g.result,c.step,c.phase,
              CASE WHEN json_valid(c.receipt) THEN c.receipt END AS receipt {candidates}) w
        CROSS JOIN agent_model_runs r ON r.usage_ref=json_extract(w.receipt,'$.usage_ref')
        CROSS JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref AND s.goal=w.id
        WHERE r.actor=? AND r.kind='ordinary' AND r.scope='private' AND r.state='completed'
        AND s.task=CASE w.phase WHEN 'iterate' THEN 'iteration' ELSE w.phase END
        AND r.route=json_extract(w.receipt,'$.route') AND r.effort=json_extract(w.receipt,'$.effort')
        AND r.text=w.result""", [*args,current.actor])
    keys = set()
    for row in rows:
        request = (agent_local.decision_key(current.identity, row["id"], row["step"])
                   if row["phase"] == "decision" else agent_local._step(current.identity, row).key)
        try:
            if (request == row["request_id"] and agent_models.capabilities(row["route"])["structured"]
                    and (row["phase"] == "iterate" or agent_memory.work_context_current(db, row, memo))):
                keys.add(row["id"])
                if isinstance(memo, _ContextMemo):
                    memo.checked_work.add(row["id"])
        except ValueError:
            continue
    return keys


def work_text(fields, meta):
    """One recent view of both actual prose and its selected local effect."""
    answer=_snippet(fields[-1],set())
    result=dict(text=answer)
    reduced=answer!=fields[-1]
    if fields[1] and meta.get("source_kind") in _WORK_RESPONSE_TITLES:
        private=_snippet(fields[1],set())
        if private:
            result["own_private_text"]=private
        reduced|=private!=fields[1]
    if not answer and not result.get("own_private_text"):
        return {}
    # An objective is source metadata, independent of any authored prose.
    if meta.get("goal") and fields[0]:
        from .agent_context import objective_text
        result["objective"]=objective_text(fields[0])
        reduced|=result["objective"]!=fields[0]
    if reduced:
        result["excerpt"]=True
    return result


def recent_work(db, agent=None, *, limit=4, authored=False, skipped=None, exclude=(),positions=None):
    """Return readable work. Keep only IDs and stamps for any skipped previews."""
    from . import agent_history
    db=_recall_read(db)
    if type(limit) is not int or not 1 <= limit <= agent_history.MAX_REFERENCES:
        raise ValueError("Choose a bounded recent work count.")
    from .agent_context import source as context_source
    exclude=set(exclude)
    depth=min(agent_history.MAX_REFERENCES, 2*limit+sum(context_source(key)=="work" for key in exclude))
    keys = _work_candidates(db, agent, limit=depth, authored=authored)
    found = []
    # Use the same authorized source and whole-record stamp as record_pin.
    # Only the answer goes into context. Never split the formatted record
    # on a label that might also occur in an objective, brief or answer.
    from itertools import chain
    completed=_sources(db,agent,include_observations=False,include_reflections=False,only=keys,current_work=True) if keys else ()
    observations=_work_observations(db,agent,recent=depth)
    model_text=_model_observations(db,agent,recent=depth)
    local_effects=_local_effect_observations(db,agent,recent=depth)
    effect_order={}
    for key,source,at,order,fields,meta in chain(local_effects,completed,observations,model_text):
        if source != "work" or key in exclude:
            continue
        record = _record(key, source, at, fields, meta)
        pin = _record_stamp(record)
        if not (view := work_text(fields,meta)):
            if skipped is not None:
                skipped[key]=pin
            continue
        record.update(view)
        # A delayed checkpoint must not let a draft displace its own
        # visible result. Rank only the preview, never change recorded times.
        rank=(at,order,True)
        if effect:=effect_observation_key(key):
            effect_order[effect[0]]=(at,order)
        elif effect_order and meta.get("source_kind")=="authored_text":
            from . import agent_local
            request=model_observation_key(key)
            if "goal" in meta:
                request=agent_local.decision_key((agent or _actor(db)).identity,meta["goal"],meta["step"])
            if settled:=effect_order.get(request):
                rank=(*min((at,order),settled),False)
        found.append((rank, record, pin))
    found.sort(key=lambda item: (*item[0],_order_key(item[1]["id"])),reverse=True)
    if skipped is not None:
        skipped.update((record["id"],pin) for _,record,pin in found[limit:])
    if positions is not None:
        positions.update((record["id"],rank[1]) for rank,record,_ in found[:limit])
    return [(record, pin) for _, record, pin in found[:limit]]


def work_pin(db, ident, agent=None, memo=None, *, authored=False):
    """Recheck one answer under the same source rules, even outside the recent window."""
    if not isinstance(ident,str):
        return None
    if model_observation_key(ident) or effect_observation_key(ident):
        from . import agent_memory
        current=_actor(db)
        if not agent_memory.settings(db) or agent and (agent.actor,agent.identity)!=(current.actor,current.identity):
            return None
        return record_pin(db,ident,agent,memo)
    if key:=_work_observation_key(ident):
        from . import agent_memory
        current=_actor(db)
        if (not agent_memory.settings(db) or not _work_scope(db,key[0])
                or agent and (agent.identity,agent.actor)!=(current.identity,current.actor)):
            return None
        return record_pin(db,ident,agent,memo)
    if ident not in _work_candidates(db,agent,ident=ident,authored=authored,memo=memo):
        return None
    memo = {} if memo is None else memo
    pin = record_pin(db, ident, agent, memo,current_work=authored)
    return pin if memo.get(("local-record-source", ident)) == "work" else None


def context_evidence(db, ident, agent, *, authored=False, origins=None, studio_reads=None):
    """One exact local pin and all qualified observations the caller must reauthorize."""
    db=_recall_read(db)
    current = _actor(db)
    if not isinstance(ident, str) or (agent.identity, agent.actor) != (current.identity, current.actor):
        return None, ()
    memo = _ContextMemo()
    pin = (work_pin(db, ident, agent, memo, authored=True) if authored
           else record_pin(db, ident, agent, memo))
    if not pin or memo.over_limit():
        return None, ()
    if origins is not None:
        # Local planning only. Never put private note IDs on a shared read.
        origins[ident] = memo.references()
    if studio_reads is not None:
        studio_reads.update(memo.studio_reads)
    return pin, tuple(sorted(memo.observations))


def context_origins(db, pins):
    """Keep original, withdrawable inputs without making a chain of recent answers."""
    from . import agent_history
    db=_recall_read(db)
    if len(pins) > agent_history.MAX_REFERENCES:
        return None
    memo = _ContextMemo()
    for ident, expected in pins.items():
        pin = (work_pin(db,ident,memo=memo,authored=True) if ":" not in ident or _work_observation_key(ident)
               else record_pin(db,ident,memo=memo))
        if not pin or pin != expected or memo.over_limit():
            return None
    for key in memo.observations:
        stamp = record_pin(db, key, memo=memo)
        if not stamp:
            return None
        memo.records[key] = stamp
    return {k:v for k,v in (("notes", memo.notes), ("local_records", memo.records),
                             ("studio_reads", memo.studio_reads)) if v}


def _page_fits(page):
    return len(agent_store.encode(page).encode())<=_BUDGET


def _open_cursor(binding,index,offset,stamp):
    raw=agent_store.encode([binding,index,offset,stamp]).encode()
    return "record1_"+base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _open_before(binding,cursor,count):
    if not cursor:
        return 0,0,""
    try:
        if not re.fullmatch(r"record1_[A-Za-z0-9_-]+",cursor):
            raise ValueError
        raw=cursor[8:]
        saved,index,offset,stamp=json.loads(base64.b64decode(raw+"="*(-len(raw)%4),altchars=b"-_",validate=True))
        if (saved!=binding or type(index)is not int or not 0<=index<count
                or type(offset)is not int or offset<0 or type(stamp)is not str
                or (not re.fullmatch(r"[0-9a-f]{64}",stamp) if offset else stamp!="")
                or _open_cursor(binding,index,offset,stamp)!=cursor):
            raise ValueError
        return index,offset,stamp
    except (ValueError,TypeError,binascii.Error,UnicodeError):
        raise ValueError("Reopen the current memory source before continuing.") from None


def _open_binding(db,selector):
    return agent_store.digest([_history_binding(db,"",""),selector["open"]])


def _source_length(record):
    return len(record.get("text",""))+len(record.get("links",()))


def _source_slice(record,start,end):
    # One ordered source range: Unicode text characters, then complete
    # association records. Labels and source identity stay on every page.
    text=record.get("text","")
    size=len(text)
    links=record.get("links",())
    total=size+len(links)
    if not 0<=start<end<=total:
        raise ValueError("Check the original memory source range.")
    result=dict(record,excerpt=True,range=[start,end,total])
    if "text" in record:
        result["text"]=text[start:min(end,size)]
    if "links" in record:
        result["links"]=links[max(0,start-size):max(0,end-size)]
    return result


def _fit_source_slice(record,start,budget,fits):
    """Largest ordered partial source range under the caller's actual wire bound."""
    lo,hi=start+1,min(_source_length(record)-1,start+budget)
    best=None
    while lo<=hi:
        end=(lo+hi)//2
        item=_source_slice(record,start,end)
        if fits(item,end):
            best=(item,end)
            lo=end+1
        else:
            hi=end-1
    return best


def _exact_reader(db,agent,ids):
    """Batch exact native records within one read; leave nested sources unchanged."""
    from . import agent_observation_turn as attention
    native={key for key in ids if key.partition(":")[0] not in {*attention.SOURCES,"reflection","guide"}}
    records={}
    if len(native)>1:
        try:
            for key,source,at,_,parts,meta in _sources(
                    db,agent,include_observations=False,include_reflections=False,only=native,current_work=True):
                # An opaque ID can name both a note and a work result.
                # Exact scalar opens select the first eligible source.
                records.setdefault(key,_record(key,source,at,parts,meta))
        except ValueError:
            # Preserve each caller's exact-record error handling if an
            # individual source cannot be interpreted.
            native.clear()
    else:
        native.clear()
    return lambda key: records.get(key) if key in native else exact_record(db,key,agent,current_work=True)


def _open_page(db,agent,selector):
    ids=selector["open"]
    binding=_open_binding(db,selector)
    start,offset,stamp=_open_before(binding,selector["cursor"],len(ids))
    read=_exact_reader(db,agent,ids[start:])
    result=dict(items=[],truncated=False)
    for index in range(start,len(ids)):
        ident=ids[index]
        try:
            record=read(ident)
        except ValueError:
            record=None
        if offset and (not record or _record_stamp(record)!=stamp or offset>=_source_length(record)):
            raise ValueError("A selected local memory changed.")
        if not record:
            continue
        current=_record_stamp(record)
        after=_open_cursor(binding,index+1,0,"") if index+1<len(ids) else ""
        def candidate(item,cursor):
            page=dict(items=[*result["items"],item],truncated=bool(cursor))
            if cursor:
                page["cursor"]=cursor
            return page
        length=_source_length(record)
        # A character or complete association occupies at least one byte.
        # Never allocate an overlong trial slice merely to discover its size.
        if length-offset<=_BUDGET:
            item=_source_slice(record,offset,length) if offset else record
            full=candidate(item,after)
            if _page_fits(full):
                result=full
                offset=0
                continue
        # Fit the same ordered range including escaped JSON and continuation
        # metadata, rather than guessing from raw byte count.
        def partial(item,end):
            return candidate(item,_open_cursor(binding,index,end,current))
        if best:=_fit_source_slice(record,offset,_BUDGET,lambda item,end:_page_fits(partial(item,end))):
            return partial(*best)
        if result["items"]:
            return dict(result,truncated=True,cursor=_open_cursor(binding,index,offset,current if offset else ""))
        raise ValueError("The source metadata exceeds the local memory page.")
    # Missing later references do not leave a spurious continuation.
    result.pop("cursor",None)
    result["truncated"]=False
    return result


def model_page(db,agent,selector):
    """The selected page/open uses the same SDK history and current sources."""
    selector=selection(selector)
    if not selector["open"]:
        return page(db,selector["query"],limit=6,agent=agent,cursor=selector["cursor"],current_work=True)
    return _open_page(db,agent,selector)


def _page_source_stamp(record):
    if record is None:
        raise ValueError("A selected local memory is no longer available.")
    # Retaining an unchanged previously pending observation does not rewrite
    # its original content. Discard, correction or authorization loss does.
    return _record_stamp(record)


def capture_page(db,agent,selector):
    found=model_page(db,agent,selector)
    # Both partial opens and ranked excerpts must pin the full current source.
    full={row["id"] for row in found["items"] if not selector["open"] or "range" in row}
    read=_exact_reader(db,agent,full)
    stamps=[_page_source_stamp(read(row["id"])) if row["id"] in full else _record_stamp(row)
            for row in found["items"]]
    pin=dict(binding=_history_binding(db,selector["query"],""),rows=[
        [row["id"],stamp] for row,stamp in zip(found["items"],stamps)],
        truncated=found["truncated"],cursor=found.get("cursor",""),
        view=agent_store.digest(found),linked=_linked_rows(found),
        pending=[row["id"] for row in found["items"] if row.get("pending") is True])
    if status:={row["id"]:row["source_status"] for row in found["items"] if row.get("source_kind")=="task_update"}:
        pin["source_status"]=status
    # A single page has no next cursor to record its excerpt rules.
    if not selector["open"] and any(row.get("excerpt") for row in found["items"]):
        pin["ranking"]=_RANKING
    return found,pin


def selected_page(page,pin):
    """Recreate the saved pending label for an unchanged considered observation."""
    def present(row):
        if row.get("pending") is False and row["id"] in pin["pending"]:
            row=dict(row,pending=True)
        if row.get("source_kind")=="task_update" and (status:=pin.get("source_status",{}).get(row["id"])):
            row=dict(row,source_status=status,direction="outgoing" if status=="confirmed" else "local_intent")
        return row
    return dict(page,items=[present(row) for row in page["items"]])


def restore_page(db,agent,selector,pin):
    """Reopen the exact source and presentation recorded by capture_page."""
    selection(selector)
    required={"binding","rows","truncated","cursor","view","linked","pending"}
    if (not isinstance(pin,dict) or not required<=pin.keys() or pin.keys()-required-{"ranking","source_status"}
            or "ranking" in pin and (selector["open"] or pin["ranking"]!=_RANKING or type(pin["ranking"]) is not int)
            or pin["binding"]!=_history_binding(db,selector["query"],"")
            or type(pin["truncated"])is not bool or type(pin["cursor"])is not str
            or not isinstance(pin["rows"],list) or len(pin["rows"])>6):
        raise ValueError("Check the original local history selection.")
    # Do not add later derived metadata to an already chosen projection.
    ids=[]
    for item in pin["rows"]:
        if (not isinstance(item,list) or len(item)!=2 or not isinstance(item[0],str)
                or item[0] in ids):
            raise ValueError("A selected local memory changed.")
        ids.append(item[0])
    if any(not isinstance(keys,list) or any(type(key) is not str or key not in ids for key in keys)
           for keys in (pin["pending"],pin["linked"])):
        raise ValueError("Check the original local history presentation.")
    status=pin.get("source_status",{})
    if not isinstance(status,dict) or any(k not in ids or v not in ("selected","unconfirmed","confirmed") for k,v in status.items()):
        raise ValueError("Check the original local history presentation.")
    read=_exact_reader(db,agent,ids)
    records={}
    for ident,stamp in pin["rows"]:
        record=read(ident)
        if not record or _record_stamp(record)!=stamp:
            raise ValueError("A selected local memory changed.")
        records[ident]=record
    if set(status)!={key for key,record in records.items() if record.get("source_kind")=="task_update"}:
        raise ValueError("Check the original work-action presentation.")
    if selector["open"]:
        opened=selector["open"]
        binding=_open_binding(db,selector)
        start,offset,stamp=_open_before(binding,selector["cursor"],len(opened))
        end,stop,next_stamp=(_open_before(binding,pin["cursor"],len(opened))
                              if pin["cursor"] else (len(opened),0,""))
        allowed=opened[start:end+bool(stop)]
        if [key for key in allowed if key in records]!=ids:
            raise ValueError("Check the original local history selection.")
        if ((offset and (not ids or ids[0]!=opened[start] or _record_stamp(records[ids[0]])!=stamp))
                or (stop and (not ids or ids[-1]!=opened[end] or _record_stamp(records[ids[-1]])!=next_stamp))):
            raise ValueError("A selected local memory changed.")
        # Both existing page cursors already identify any original partial
        # record. Reconstruct that range from the exact pinned source.
        by_id={}
        for index in range(start,end+bool(stop)):
            key=opened[index]
            if key not in records:
                continue
            record=records[key]
            left=offset if index==start else 0
            right=stop if index==end else _source_length(record)
            by_id[key]=_source_slice(record,left,right) if left or index==end else record
    else:
        # This is receipt recovery, not a new ranked search. An unchanged
        # full source needs no current query match, and its original order
        # was already selected. A newly saved page binds the exact excerpt.
        terms,identifiers,soft=client_terms._literal_query(selector["query"])
        by_id={}
        for key,source,at,_,fields,meta in _sources(db,agent,only=set(ids),current_work=True):
            parts,_=_ranked_parts(source,fields,terms,identifiers,soft,meta)
            if not any(parts):
                raise ValueError("A selected local memory changed.")
            record=_record(key,source,at,parts,meta)
            if parts!=fields:
                record["excerpt"]=True
            by_id[key]=record
        if ("ranking" in pin)!=any(record.get("excerpt") for record in by_id.values()):
            raise ValueError("Check the original local history selection.")
    if set(by_id)!=set(ids):
        raise ValueError("A selected local memory changed.")
    def presented(row):
        if row["source"]=="studio_chat" and "supersedes" in row and row["id"] not in pin["linked"]:
            return {k:v for k,v in row.items() if k!="supersedes"}
        return row
    result=dict(items=[presented(by_id[key]) for key in ids],truncated=pin["truncated"])
    if _linked_rows(result)!=pin["linked"]:
        raise ValueError("A selected local history presentation changed.")
    if pin["cursor"]:
        if not selector["open"]:
            _before(pin["binding"],pin["cursor"])
        result["cursor"]=pin["cursor"]
    # A pinned observation can become considered between capture and replay.
    # JSON false costs one byte more than true. Preserve the exact selected
    # range without relaxing the budget for any new page or source text.
    original=selected_page(result,pin)
    growth=max(0,len(agent_store.encode(result).encode())-len(agent_store.encode(original).encode()))
    if (len(agent_store.encode(result).encode())>_BUDGET+growth
            or [row["id"] for row in original["items"] if row.get("pending") is True]!=pin["pending"]
            or agent_store.digest(original)!=pin["view"]):
        raise ValueError("A selected local memory changed.")
    return result


def encode_page_pin(pin):
    return base64.urlsafe_b64encode(agent_store.encode(pin).encode()).decode().rstrip("=")


def decode_page_pin(value):
    try:
        if len(value)>8192 or not re.fullmatch(r"[A-Za-z0-9_-]+",value):
            raise ValueError
        return json.loads(base64.b64decode(value+"="*(-len(value)%4),altchars=b"-_",validate=True))
    except (ValueError,TypeError,binascii.Error,UnicodeError):
        raise ValueError("Check the original local memory page pin.") from None


def _history_binding(db, query, exclude):
    # Pausing keeps local positions. A portable restore builds a new ordering clock.
    identity,actor,generation=db.execute(
        "SELECT identity,actor,generation FROM person CROSS JOIN agent_observation_clock").fetchone()
    seat=agent_store.placement(db)
    # The cursor is not authority. Refuse a page chain across changed
    # placement or mailbox generation, and recheck every source on each read.
    mail=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mailbox'").fetchone():
        from . import agent_mailbox
        try:
            mail=agent_mailbox._policy(db).get("permission")
        except ValueError:
            pass
    return agent_store.digest([identity,actor,generation,list(seat) if seat else None,mail,query.strip(),exclude])


def _cursor(binding,rank):
    return f"mem{_RANKING}_"+base64.urlsafe_b64encode(agent_store.encode([binding,list(rank)]).encode()).decode().rstrip("=")


def _before(binding,cursor):
    if not cursor:
        return None
    try:
        if (type(cursor)is not str or len(cursor)>900
                or not re.fullmatch(rf"mem{_RANKING}_[A-Za-z0-9_-]+",cursor)):
            raise ValueError
        raw=cursor[5:]
        saved,rank=json.loads(base64.b64decode(raw+"="*(-len(raw)%4),altchars=b"-_",validate=True))
        if (saved!=binding or not isinstance(rank,list) or len(rank)!=6
                or any(type(rank[i]) is not int or rank[i]<0 for i in (0,2,3))
                or type(rank[1]) is not int
                or not all(type(rank[i]) is str and 0<len(rank[i])<=128 for i in (4,5))
                or _cursor(binding,rank)!=cursor):
            raise ValueError
        return tuple(rank)
    except (ValueError,TypeError,KeyError,binascii.Error,UnicodeError):
        raise ValueError("Reopen the current memory search before paging.") from None


def page(db, query, *, limit=None, exclude="", agent=None, cursor="",only=None,current_work=False):
    """Return private matches in relevance and completion order. Empty query selects recent records."""
    if limit is None:
        profile = agent_store.preference_profile(db.execute("SELECT preferences FROM person").fetchone()[0])
        limit = profile.get("recall", 6)
    if type(limit) is not int or limit < 1 or not isinstance(query, str) or type(cursor) is not str:
        raise ValueError("Use a text query and a positive result limit.")
    query = query.strip()
    terms,identifiers,soft = client_terms._literal_query(query)
    result = dict(items=[], truncated=False)
    binding=_history_binding(db,query,exclude)
    before=_before(binding,cursor)
    if query and not terms:
        return result

    capacity=min(limit, _BUDGET // 40) + 1
    candidates=[]
    def project(item):
        key, source, at, order, fields, meta=item
        if key == exclude or only is not None and key not in only:
            return None
        attribution=_attribution(meta) if query else ""
        score=_score(fields,terms,identifiers,soft=soft,attribution=attribution) if query else 0
        if query and not score:
            return None
        parts,fallback = _ranked_parts(source,fields,terms,identifiers,soft,meta)
        # Rank only visible evidence; fallback fragments keep a source
        # discoverable without displacing an equal complete match.
        if query and parts != fields:
            score=_score(parts,terms,identifiers,soft=soft,attribution=attribution)
        if not any(parts) or query and not score:
            return ()
        # After relevance and time use the source's committed local slot.
        event=int(key.split(":",2)[1]) if source in ("studio_chat","studio_callbacks") else 0
        rank = score-int(bool(query and fallback)), at, order, event, _order_key(key), source
        if before is not None and rank>=before or len(candidates)==capacity and rank<=candidates[0][0]:
            return None
        return rank, key, source, parts, parts != fields, meta

    # Only validated records can raise the page cutoff. A lower ranked
    # result can never displace them, even if newer work is later rejected.
    # An unreadable match still needs validation before marking truncation.
    def competitive(item):
        return project(item) is not None

    for item in _sources(db,agent,terms=terms,only=only,current_work=current_work,
                         work_filter=competitive if current_work else None):
        candidate=project(item)
        if candidate==():
            result["truncated"]=True
        elif candidate:
            if len(candidates)<capacity:
                heapq.heappush(candidates,candidate)
            else:
                heapq.heapreplace(candidates,candidate)
    candidates.sort(reverse=True)
    last=None
    more=False
    for rank, key, source, parts, excerpt, meta in candidates:
        if len(result["items"]) == limit:
            result["truncated"] = more = True
            break
        item = _record(key,source,rank[1],parts,meta)
        if excerpt:
            item["excerpt"] = True
            result["truncated"] = True
        result["items"].append(item)
        # Reserve cursor bytes when more candidates are available.
        trial=dict(result,cursor=_cursor(binding,rank))
        if len(agent_store.encode(trial).encode()) > _BUDGET:
            result["items"].pop()
            result["truncated"] = more = True
            break
        last=rank
    if more and last is not None:
        result["cursor"]=_cursor(binding,last)
    return result
