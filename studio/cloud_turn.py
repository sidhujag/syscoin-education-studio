"""One place to describe hosted capabilities. Individual roles own their choices."""
from . import cloud_context, org_compute, org_sessions, org_steering, org_store


def scope(context, schema, *, capacity=False, maintain=False, diagnostics=False):
    for name in ("analysis_language","voice_access"):
        context.pop(name,None)
    if not maintain:
        context.pop("studio_improvement",None)
    if not diagnostics:
        context.pop("voice_signals",None)
    fields = schema["properties"]
    if capacity and not context.get("simulation"):
        context["available_readings"]["infrastructure"] = (
            "Choose the tools you need. Check here for shared SSH servers and services, including "
            "a VPN where configured. OpenAI browsers and sandboxes use their own networks.")
        fields["read"]["enum"].append("infrastructure")
    if not maintain and fields.pop("improve_studio",None) is not None:
        schema["required"].remove("improve_studio")
    kinds = fields["deliverable"]["properties"]["kind"]
    kinds["enum"] = [kind for kind in kinds["enum"] if kind not in ("program","chart")]
    guidance=("\nHosted turn. Use the available readings and write material for review. "
              "Use actual receipts to report test results or public delivery. "
              "Only meet_action can change your attendance in a verified current Meet. "
              "If unavailable, say so when asked. Do not claim to join, leave or reconnect.")
    if maintain:
        guidance+=(" Assess recurring problems as part of routine oversight. Ask Engineering to investigate "
            "inconclusive observations. Use improve_studio only for justified platform changes. A message_id "
            "is context, never proof a change is needed. A status question calls for an answer. "
            "Translate an actual change request into a focused design and verifiable outcome. "
            "Do not repeat existing work. Review the result and follow up after a release. "
            "The hosted Studio profile tests the regression and six core Python suites. "
            "External, browser and deployment checks remain separate.")
    return guidance


def offer(db, swarm, who, now, context, schema, *, browse=None):
    from .org_work import can_read_capacity
    from . import cloud_maintenance, org_directory
    maintain=bool(who["id"]=="coordinator" and getattr(swarm,"org_cloud_engineering",False)
                  and cloud_maintenance.authorized(db,swarm.org_api_model))
    description = scope(context,schema,capacity=can_read_capacity(swarm,who),maintain=maintain,
                        diagnostics=who["id"]=="coordinator")
    context["you"].update(org_directory.position(db,who["id"]))
    if context.get("simulation"):
        context["you"].update(name=who["name"],role=who["role"])
        for m in context["messages"]:
            if m.get("body") and not m.get("sender") and db.execute(
                    """SELECT 1 FROM org_events WHERE id=? AND member_id='owner' AND peer_id=?
                       AND kind IN ('message','decision')""",(m["id"],who["id"])).fetchone():
                m.update(sender="owner",kind="message")
    if not context.get("simulation") or org_directory.topic(context):
        context["you"]["email"]=org_directory.email(db,who["id"])
    if browse is None:
        browse=cloud_context.available(db,swarm,who,now)
    lookup=browse and not context.get("decision_request") and not context.get("simulation")
    if topic:=org_directory.topic(context):
        context["org_chart"]=org_directory.chart(db,topic,mentions=lookup)
    elif "org_chart" not in context:
        context["you"]["organization"]=org_directory.overview(db)
    if who["rank"]=="staff" and not context.get("simulation"):
        from . import org_direction, org_store
        context.update(direction=org_store.settings(db)["goal"],charter=org_direction.CHARTER)
    for msg in context["messages"]:
        if msg.get("kind")=="coach" and msg.get("sender") not in (who["parent_id"],"owner"):
            previous=db.execute("SELECT name FROM org_members WHERE id=?",(msg.get("sender"),)).fetchone()
            if previous:
                msg.update(sender_name=previous["name"],relation="previous manager")
    description+=org_directory.GUIDANCE
    if context.get("voice_request"):
        description+=("\nAddress voice_request now as your own commitment from the indicated call. "
                      "In Meet the speaker is an unidentified participant, never an owner approval. "
                      "Use the same permissions and work actions as usual. Report what you actually did, "
                      "what still needs checking or why it is blocked. This grants no new authority.")
    from . import org_reviews
    description+=org_reviews.attach(db,who,now,context,schema)
    from . import org_skills, org_economy, org_guides
    description += org_skills.offer(db,who,context,schema,now,defer=True)
    description += org_economy.offer(db,who,context,schema,now)
    if "skill" in schema["properties"]:
        schema["properties"]["guide"]=org_guides.CHOICE
        description+=org_guides.GUIDANCE
        schema["properties"].setdefault("other_answer",{"type":"string"})
        description+=" Put independent answers in other_answer, separate from claims about a proposed change."
    for name in ("skill", "economy", "guide"):
        if choice := schema["properties"].get(name):
            schema["properties"][name] = {"anyOf":[{"type":"null"},choice]}
    if (not getattr(swarm,"org_cloud_engineering",False) or context.get("simulation")
            or not org_sessions.eligible(who)):
        return description,False
    description += org_compute.attach(db,who,now,context,schema)
    description += org_sessions.attach(db,who,now,context,schema)
    description += org_steering.offer(db,who,now,context,schema)
    if lookup:
        cloud_context.reduce(context)
        description+=cloud_context.GUIDE
    return description,lookup


def stage(db, who, key, now, context, result, *, trace=(), inputs=None, proposal_only=False):
    """Commit one execution route and return any correction to a planned success."""
    task=result.get("task") or {}
    compute=result.get("compute") or {}
    steer=result.get("steer") or {}
    scope=result.get("research_review") or {}
    if proposal_only:
        # A rejected project cannot authorize an execution, a retry or a
        # decision on someone else's scope. Only a fresh proposal may survive.
        refused=org_compute.Receipt("held","No research proposal was recorded. No task started.")
        if (task.get("kind")!="research" or not task.get("targets") or task.get("followup")
                or task.get("scope_id") or task.get("scope_revision") or context.get("research_assignment")
                or context.get("research_pending") or compute.get("action") or steer.get("task_id")
                or any(scope.values())):
            return refused
    db.execute("SAVEPOINT stage_task")
    try:
        if scope and not proposal_only:
            from . import org_research
            if scope.get("decision") and (task.get("kind") or compute.get("action") or steer.get("task_id")):
                raise ValueError("Choose one independent scope decision.")
            if org_research.review(db,who,now,context,scope):
                return
        if steer.get("task_id"):
            if (task.get("kind") or compute.get("action") or
                    steer["task_id"] not in {r["id"] for r in context.get("steerable_tasks",())}):
                raise ValueError("Choose one running assignment.")
            org_steering.queue(db,now,who["id"],steer["task_id"],steer["body"],inputs=inputs)
            return
        if task.get("kind"):
            if compute.get("action"):
                raise ValueError("Select one execution route.")
            # Don't commission the same service request on both routes.
            task_context=dict(context,services=[]) if result.get("service_request") else context
            proposal=org_sessions.stage(db,who,key,now,task_context,task,trace=trace,inputs=inputs)
            if proposal:
                return org_compute.Receipt("held",f"Research scope #{proposal['scope_id']} needs an independent "
                                           "review before work can start. No task funds were reserved.")
        if proposal_only:
            # The savepoint must never retain a queued session on this path.
            raise ValueError("Expected an unspent research proposal.")
        if compute.get("action") and not task.get("kind"):
            receipt=org_compute.admit(db,who,key,now,context,compute)
            if receipt.detail:
                return receipt
    except ValueError:
        db.execute("ROLLBACK TO stage_task")
        if proposal_only:
            return refused
        if scope.get("decision"):
            return org_compute.Receipt("held","No scope change or task started. Review each required subject.")
        org_store.event(db,now,who["id"],"returned","Task held",
                        "No task started. Check the brief, current resources and remaining allowance.")
        return org_compute.Receipt("held","The execution request needs revision. No task started.")
    finally:
        db.execute("RELEASE stage_task")
