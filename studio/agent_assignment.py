"""Optional actor-owned work on an exact accepted task.

The board offers work; this reference agent may choose it. Only its existing
private, bounded continuation can execute the goal. No server-side job or
provider, inferred permission, automatic task action, or shared notebook.
"""
import json

from . import agent_inference as ai, agent_iterative, agent_local, peer_participation as tasks
from .agent_store import digest, encode


def enabled(db,agent,cfg,row):
    """Only an existing standing continuation can make task execution visible."""
    saved=agent_iterative._standing(db)
    if not saved or saved["config"]=="null" or cfg["calls"] is not None and cfg["calls"]-row["spent"]<2:
        return False
    config=json.loads(saved["config"])
    return (config["identity"]==agent.identity and bool(agent_iterative._routes(db,agent.actor,config))
            and (cfg["allow_paid"] or config["route"].startswith("llama:")))


def offer(db,agent,cfg,row,run):
    packet=json.loads(run["prompt"])
    cards=packet.get("records",[])
    stamps=run.get("stamps",{})
    if not (packet.get("team_only") and len(cards)==1 and stamps.get("assignment")):
        return
    card=cards[0]
    target=card["id"]
    deliveries=[step for step in ("submit","update","decline")
                if card["task"]["offers"].get(step)==[""]]
    if "submit" not in deliveries or not stamps.get(str(target)):
        return
    remaining=None if cfg["calls"] is None else cfg["calls"]-row["spent"]-1
    if remaining is not None and remaining<1:
        return  # The initial choice also counts against the approval.
    saved=agent_iterative._standing(db)
    if not saved or saved["config"]=="null":
        return
    base=json.loads(saved["config"])
    if not cfg["allow_paid"] and not run["route"].startswith("llama:"):
        return
    spec=dict(route=run["route"],effort=run["effort"],
              steps=base["steps"] if remaining is None else min(base["steps"],remaining),
              budget_micros=base["budget_micros"])
    if base.get("studio_actions"):
        spec["studio_actions"]=[a for a in base["studio_actions"] if a!="changes"]
    try:
        config=agent_iterative.resolve(db,agent.actor,cfg["goal"],spec)
    except ValueError:
        return
    if not config or not config.get("standing") or config["routes"].get(run["route"])!=run["generation"]:
        return
    if not cfg["allow_paid"]:
        config["routes"]={r:g for r,g in config["routes"].items() if r.startswith("llama:")}
    # Do not bring unrelated owned/public capabilities into this task.
    pin=digest([cfg["link"],cfg["member"],cfg["grant"],target,stamps[str(target)],
                stamps["assignment"],run["prompt"],run["key"]])
    config["assignment"]=dict(pin=pin,deliveries=deliveries)
    # The acceptance/revision, not the poll or changed allowance, names work.
    operation="task-work-"+digest([agent.identity,cfg["link"],cfg["member"],target,stamps["assignment"]])
    if _goal(db,dict(operation=operation)):
        return
    return dict(operation=operation,config=config,target=target,stamp=stamps[str(target)],
                objective=cfg["objective"],brief=encode(card))


def _goal(db,offer):
    if offer and db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_operations'").fetchone():
        row=db.execute("SELECT goal FROM goal_operations WHERE operation=?",(offer["operation"],)).fetchone()
        return row[0] if row else None


def _bound(db,offer,goal):
    saved=agent_iterative.policy(db,goal)
    return (saved is not None and json.loads(saved["config"])==offer["config"]
            and _goal(db,offer)==goal)


def private_context(db, goal, *, experience=False):
    """Recognition of the same active reserved work, not a new task grant."""
    if not all(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone()
               for table in ("reserved_goals","peer_initiative")):
        return False
    if not db.execute("SELECT 1 FROM reserved_goals WHERE goal=?",(goal,)).fetchone():
        return False
    if experience:
        # The actor already recorded this accepted local work intent. A
        # later remote task retirement cannot erase that private experience.
        row=db.execute("""SELECT g.objective,g.brief,o.signature,l.config FROM goals g
            JOIN goal_operations o ON o.goal=g.id JOIN agent_goal_loops l ON l.goal=g.id
            WHERE g.id=?""",(goal,)).fetchone()
        if not row:
            return False
        config=json.loads(row["config"])
        return row["signature"]==digest(["iterative-local/v1",row["objective"],row["brief"],config,True])
    active=db.execute("SELECT run FROM peer_initiative WHERE state='active'").fetchone()
    offer=json.loads(active["run"]).get("work_offer") if active and active["run"] else None
    return bool(offer and _bound(db,offer,goal))


def _counts(db,actor,goal):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_steps'").fetchone():
        return 0,False
    used,unknown=db.execute("""SELECT count(*),coalesce(max(r.state='unknown'),0)
        FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
        WHERE s.actor=? AND s.goal=?""",(actor,goal)).fetchone()
    return used,bool(unknown)


def counts(db,agent,run):
    """Count every attempt reservation, including unknown/failed, once."""
    offer=run.get("work_offer")
    goal=_goal(db,offer)
    if not goal or not _bound(db,offer,goal):
        return 0,False
    return _counts(db,agent.actor,goal)


def status(db,agent,run):
    offer=run.get("work_offer")
    goal=_goal(db,offer)
    if goal and _bound(db,offer,goal):
        used,unknown=counts(db,agent,run)
        state=db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0]
        return dict(goal=goal,state="unknown" if unknown else state,calls=used)


def hold(db,agent,run,reason,*,expired=None):
    """Retire an idle exact assignment, including a now-settled unknown step."""
    return _hold(db,agent.actor,run and run.get("work_offer"),reason,expired=expired,settled=True)


def _settled_unknown(db,actor,goal):
    """Prove the original model step, not merely the absence of unknown calls."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_steps'").fetchone():
        return False
    row=db.execute("""SELECT g.step,p.identity FROM goals g,person p
        WHERE g.id=? AND g.state='unknown' AND g.phase='iterate' AND p.actor=?""",
        (goal,actor)).fetchone()
    return bool(row and db.execute("""SELECT 1 FROM agent_model_runs r
        JOIN agent_model_steps s USING(actor,usage_ref)
        WHERE r.actor=? AND r.request_id=? AND s.goal=? AND r.state IN ('completed','failed')""",
        (actor,agent_local.decision_key(row["identity"],goal,row["step"]),goal)).fetchone())


def _hold(db,actor,offer,reason,*,expired=None,settled=False):
    goal=_goal(db,offer)
    if not goal or not _bound(db,offer,goal) or _counts(db,actor,goal)[1]:
        return
    # A worker with a lease owns its current checkpoint/receipt settlement.
    # Terminal or unresolved goals retain their original status and evidence.
    if (db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_studio_turn'").fetchone()
            and db.execute("SELECT 1 FROM agent_studio_turn WHERE goal=? AND state='unknown'",(goal,)).fetchone()):
        return
    return bool(db.execute("""UPDATE goals SET state='held',reason=?,lease='',deadline=0
                  WHERE id=? AND (state=? OR (? AND state='unknown')) AND (lease='' OR deadline<=?)""",
                  (reason,goal,agent_iterative.READY,settled and _settled_unknown(db,actor,goal),expired)).rowcount)


def hold_retired(db,agent,operation,run,*,settled=False):
    """The exact initiative retirement is durable even before a worker returns."""
    active=db.execute("SELECT state,run FROM peer_initiative WHERE operation=?",(operation,)).fetchone()
    if active and (active["state"]!="active" or active["run"]!=encode(run)):
        reason=("The initiative approval was stopped." if active["state"]=="stopped"
                else "The original assigned work is no longer active.")
        return _hold(db,agent.actor,run.get("work_offer"),reason,settled=settled)


def recover_retired(db,agent,now,*,release_all=False):
    """A cold local wake can retire abandoned leases without contacting Studio."""
    if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN
                  ('peer_initiative','goal_operations','reserved_goals','agent_goal_loops')""").fetchone()[0]!=4:
        return
    cutoff=2**63-1 if release_all else now
    migrate=not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_assignment_leases_v2'").fetchone()
    if migrate:
        # The index is also the migration fence. Repair any earlier unleased
        # orphan in the same transaction, once; subsequent atomic release and
        # explicit recovery leave only outstanding leases to reconcile.
        db.execute("""CREATE INDEX agent_assignment_leases_v2 ON goals(deadline,id)
                      WHERE state IN ('loop_ready','unknown') AND lease!=''""")
        db.execute("DROP INDEX IF EXISTS agent_assignment_leases")
    source="goals g" if migrate else "goals g INDEXED BY agent_assignment_leases_v2"
    expired="g.lease!='' AND g.deadline<=?"
    eligible=f"((g.state='loop_ready' AND g.lease='') OR ({expired}))" if migrate else expired
    # Seek expired leases only. An unknown goal also requires proof that its
    # exact original model step settled before the interrupted lease release.
    # Terminal history and unrelated unleased goals are not polled.
    rows=list(db.execute(f"""SELECT g.id,o.operation,l.config FROM {source}
        CROSS JOIN reserved_goals r ON r.goal=g.id
        CROSS JOIN goal_operations o ON o.goal=g.id
        CROSS JOIN agent_goal_loops l ON l.goal=g.id
        WHERE g.state IN ('loop_ready','unknown') AND {eligible}
        AND o.operation GLOB 'task-work-*' AND json_type(l.config,'$.assignment')='object'
        AND json_extract(l.config,'$.identity')=?""",(cutoff,agent.identity)))
    _retire_rows(db,agent.actor,rows,cutoff,settled=True)


def recover_released(db,agent,goals):
    """Explicit recovery has just released these exact local unknown leases."""
    if not goals or db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN
                  ('peer_initiative','goal_operations','reserved_goals','agent_goal_loops')""").fetchone()[0]!=4:
        return
    rows=[]
    for goal in goals:
        row=db.execute("""SELECT g.id,o.operation,l.config FROM goals g
            CROSS JOIN reserved_goals r ON r.goal=g.id
            CROSS JOIN goal_operations o ON o.goal=g.id
            CROSS JOIN agent_goal_loops l ON l.goal=g.id
            WHERE g.id=? AND g.state='unknown' AND g.lease='' AND o.operation GLOB 'task-work-*'
            AND json_type(l.config,'$.assignment')='object'
            AND json_extract(l.config,'$.identity')=?""",(goal,agent.identity)).fetchone()
        if row:
            rows.append(row)
    _retire_rows(db,agent.actor,rows,agent_local.now(),settled=True)


def recover_settled(db,actor,usage_ref):
    """A trusted receipt may settle the last uncertainty after lease recovery."""
    if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN
                  ('peer_initiative','goal_operations','reserved_goals','agent_goal_loops','agent_model_steps')""").fetchone()[0]!=5:
        return
    # Seek this exact reserved assignment through the original receipt. Do
    # not scan the unleased queue or mark its one-time migration complete.
    # Lease expiry uses the worker's clock, not the imported receipt's time.
    cutoff=agent_local.now()
    row=db.execute("""SELECT g.id,o.operation,l.config FROM agent_model_steps s
        CROSS JOIN goals g ON g.id=s.goal
        CROSS JOIN reserved_goals r ON r.goal=g.id
        CROSS JOIN goal_operations o ON o.goal=g.id
        CROSS JOIN agent_goal_loops l ON l.goal=g.id
        CROSS JOIN person p ON p.actor=s.actor
        WHERE s.actor=? AND s.usage_ref=? AND g.state IN ('loop_ready','unknown')
        AND (g.lease='' OR g.deadline<=?) AND o.operation GLOB 'task-work-*'
        AND json_type(l.config,'$.assignment')='object'
        AND json_extract(l.config,'$.identity')=p.identity""",(actor,usage_ref,cutoff)).fetchone()
    if row:
        # Revoking the standing approval during dispatch may have marked
        # this exact goal unknown. Only receipt settlement, with the same
        # unresolved model and Studio guards, can replace that status.
        _retire_rows(db,actor,(row,),cutoff,settled=True)


def _retire_rows(db,actor,rows,cutoff,*,settled=False):
    if not rows:
        return
    active=db.execute("SELECT run FROM peer_initiative WHERE state='active'").fetchone()
    owner=json.loads(active["run"]).get("work_offer") if active and active["run"] else None
    for row in rows:
        if owner and _bound(db,owner,row["id"]):
            continue
        stopped=any(_bound(db,json.loads(p["run"])["work_offer"],row["id"]) for p in db.execute(
            """SELECT run FROM peer_initiative WHERE state='stopped'
               AND json_extract(run,'$.work_offer.operation')=?""",(row["operation"],)))
        reason=("The initiative approval was stopped." if stopped else "The original assigned work is no longer active.")
        _hold(db,actor,dict(operation=row["operation"],config=json.loads(row["config"])),
              reason,expired=cutoff,settled=settled)


def selected_update(value, allowed):
    """Validate one explicitly requested work operation, not conversational text."""
    if (not isinstance(value,dict) or set(value)-{"step","body","continue_work","progress"}
            or not {"step","body","continue_work"}<=value.keys()
            or value["step"] not in allowed or value["step"]=="update_continue"
            or not isinstance(value["body"],str) or not value["body"].strip() or len(value["body"])>300
            or type(value["continue_work"]) is not bool
            or value["continue_work"] and value["step"]!="update"):
        raise ValueError("Choose an offered task update.")
    if "progress" in value and (value["step"]!="update" or tasks.progress(value["progress"])!=value["progress"]):
        raise ValueError("Review the current commitment status.")
    return value


def _terminal(db,agent,offer,goal):
    """Only a committed, terminal model choice can authorize its exact text."""
    if not _bound(db,offer,goal):
        return None
    row=db.execute("SELECT step,state FROM goals WHERE id=?",(goal,)).fetchone()
    if not row or row["state"] not in ("completed","help") or not row["step"]:
        return None
    last=db.execute("SELECT value,receipt FROM checkpoints WHERE goal=? AND step=? AND phase='iterate'",
                    (goal,row["step"]-1)).fetchone()
    if not last:
        return None
    from . import agent_memory
    if agent_memory.iteration_context(db,goal,row["step"]) is None:
        return None
    value,usage=json.loads(last["value"]),json.loads(last["receipt"])
    if value.get("action") != "answer" or not usage.get("usage_ref"):
        return None
    receipt=ai.receipt(db,agent.actor,agent_local.decision_key(agent.identity,goal,row["step"]-1))
    if (not receipt or receipt["state"]!="completed" or receipt["usage_ref"]!=usage["usage_ref"]
            or dict(receipt["proposal"] or {},text=receipt["text"])!=value):
        return None
    return value


def undertaking(target,result,step):
    """Only the exact committed own task event can rearm its approval."""
    if (result.get("step")==step and result.get("target")==target
            and type(result.get("id")) is int and result["id"]>0):
        return digest(["undertook",target,result["id"]])


def advance(agent,client,cfg,run,*,current,ready,source_state,initiative):
    """Advance exactly one reserved checkpoint, or deliver the chosen result.

    source_state() reads the signed assigned view outside the personal DB.
    An in-flight provider call is the actor's own cost; loss of eligibility
    fences the next step and the shared write, not an already incurred cost.
    """
    proposed=run["work_offer"]
    delivery_key=proposed["operation"]+"-output"
    def done(decision, result=None, terminal=None):
        outcome=dict(state="done",decision=decision)
        if result and terminal and terminal.get("task_update",{}).get("continue_work"):
            outcome["undertaking"]=undertaking(proposed["target"],result,"update")
        return outcome
    def check_source():
        state=source_state()
        if state=="transferring":
            return dict(state="waiting")  # Keep the exact run and its receipts.
        if state!="current":
            return done("stale")
    with agent.store() as db:
        goal=_goal(db,proposed)
        if goal and not _bound(db,proposed,goal):
            return done("work-held")  # A prior acceptance cannot buy fresh work.
        used,unknown=counts(db,agent,run)
        pending=bool(goal and db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone()
                     and client._saved(db,delivery_key))
    # A committed output necessarily changes the task stamp. Reconcile its
    # exact original receipt before reading that changed view or running again.
    if pending:
        result=client.reconcile(delivery_key)
        if result is not None:
            with agent.store() as db:
                terminal=_terminal(db,agent,proposed,goal)
            return done("posted",result,terminal)
    if unknown:
        return dict(state="unknown")
    with agent.store() as db:
        if not ready(db):
            return done("stale")
    if blocked:=check_source():
        return blocked
    if not goal:
        with agent.store(write=True) as db:
            if not ready(db):
                return done("stale")
            try:
                goal=agent_iterative.create_local_goal(db,agent,proposed["config"],proposed["objective"],
                            proposed["operation"],brief=proposed["brief"],reserved=True)
            except ValueError:
                return done("work-held")
        # This wake already chose work; let the next ordinary work turn
        # advance its first checkpoint instead of dispatching twice.
        return dict(state="ready")
    def selected(db,row=None):
        return current(db) and _bound(db,proposed,goal)
    with agent.store() as db:
        terminal=_terminal(db,agent,proposed,goal)
    if terminal is None:
        if pending:
            return done("work-held")  # A sent result cannot reopen local work.
        retired=False
        def after_release(db):
            nonlocal retired
            # The terminal model receipt may have committed during the
            # durable wait, before this worker actually released its lease.
            retired=hold_retired(db,agent,initiative,run,settled=True) or retired
        result=agent_local.run(agent,goal=goal,route="",effort="",steps=1,selection=selected,
                               after_release=after_release)
        if retired:
            return dict(state="held")
        if result["state"] in ("ready","busy","unknown","interrupted"):
            return dict(state=result["state"])
        with agent.store() as db:
            terminal=_terminal(db,agent,proposed,goal)
        if terminal is None:
            return done("work-held")
    update=terminal.get("task_update")
    if update is None:
        return done("work-retained")
    action=update["step"]
    if action not in proposed["config"]["assignment"]["deliveries"]:
        return done("work-held")
    card=json.loads(proposed["brief"])
    try:
        item=tasks.select(card,action,"",update["body"],proposed["stamp"],status=update.get("progress"))
    except (ValueError,KeyError):
        return done("work-held")
    if blocked:=check_source():
        return blocked
    def before_write(db):
        return selected(db) and _terminal(db,agent,proposed,goal)==terminal
    # Same existing signed CAS/action receipt. No second inference or release
    # of private tool observations; only the model's terminal selected text.
    # Signed transport dependencies are needed only for actual delivery,
    # not for cold local assignment metadata or lease recovery.
    from . import agent_peer_work as work
    writer=work._worker(agent,client.transport,before_dispatch=before_write)
    result=writer.task(**item,grant=cfg["grant"],operation=delivery_key)
    return done("posted" if result else "stale",result,terminal)
