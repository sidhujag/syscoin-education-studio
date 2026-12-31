"""Agent-owned, one-shot local reminders use the existing personal work queue."""
from types import SimpleNamespace
import json

from . import agent_iterative as loop, agent_store

PREFIX = "reminder:"
FUNCTIONS = ("schedule_reminder", "cancel_reminder")


def approval(db, actor):
    saved = loop._standing(db)
    if not saved or saved["config"] == "null":
        return None
    base = json.loads(saved["config"])
    if db.execute("SELECT actor FROM person").fetchone()[0]!=actor or base["route"] not in loop._routes(db, actor, base):
        return None
    return saved["generation"], base


def pending(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_operations'").fetchone():
        return []
    return [dict(r) for r in db.execute("""SELECT g.id,g.objective AS reason,g.deadline AS at
        FROM goals g JOIN goal_operations o ON o.goal=g.id
        WHERE o.operation GLOB 'reminder:*' AND g.state=? AND g.step=0 AND g.lease=''
        ORDER BY g.deadline,g.rowid LIMIT 12""", (loop.READY,))]


def contract(db, actor, now, *, approved=None, include_cancel=False):
    """Offer only actor-local operations under the existing standing approval."""
    from .agent_decisions import native_function
    if not (approved or approval(db, actor)):
        return ()
    result = (native_function("schedule_reminder",
        f"Schedule own later work at UTC epoch seconds (now {now}); give reason. Uses existing allowance.",
        {"at": dict(type="integer"), "reason": dict(type="string")}),)
    # A cancellation targets an exact ordinary queued goal. Only describe
    # a bounded current page in the model's existing context window.
    page = []
    for item in pending(db):
        # Give the known IDs while bounding optional prose in the existing
        # context contract. Exact goals remain available in local history.
        if len(agent_store.encode([*page,item]).encode())>2048:
            item={k:item[k] for k in ("id","at")}
        if len(agent_store.encode([*page,item]).encode())>2048:
            break
        page.append(item)
    if page or include_cancel:
        result += (native_function("cancel_reminder",
            ("Cancel an exact pending private timer. Use an ID from a later schedule or current page: " if include_cancel
             else "Cancel an exact pending private timer. Current page: ") + agent_store.encode(page),
            {"id": dict(type="string")}),)
    return result


def schedule(db, actor, generation, request_id, args, *, now):
    """Create an ordinary private goal with an existing not-before deadline."""
    enabled = approval(db, actor)
    if not enabled or generation != enabled[0] or db.execute("SELECT paused FROM person").fetchone()[0]:
        return None
    base = enabled[1]
    if not isinstance(args, dict) or set(args) != {"at", "reason"}:
        return None
    at, reason = args["at"], args["reason"]
    if type(at) is not int or not now < at <= 2**63-1:
        return None
    reason = agent_store.text(reason, 4000)
    # Same model receipt/call is one exact ordinary queued operation.
    key = PREFIX + agent_store.digest([actor, request_id])
    spec = {k: base[k] for k in ("steps", "budget_micros", "owned_actions", "public_actions",
                                 "observation_sources", "studio_actions", "observation_wake") if k in base}
    spec.update(route=base["route"], effort=base["effort"])
    config = loop.resolve(db, actor, "", spec)
    if not config or config.get("standing") != generation:
        return None
    person = db.execute("SELECT actor,identity FROM person").fetchone()
    if person["actor"] != actor:
        return None
    agent = SimpleNamespace(actor=actor, identity=person["identity"])
    # The exact due time is part of the existing operation signature, so a
    # conflicting replay cannot alter it. A completed/canceled goal is never
    # rearmed by replaying its operation.
    brief = f"Your local reminder scheduled for UTC Unix time {at}. Consider why you set it, using your current context."
    prior = (db.execute("SELECT goal FROM goal_operations WHERE operation=?", (key,)).fetchone()
             if db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_operations'").fetchone() else None)
    goal = loop.create_local_goal(db, agent, config, reason, key, brief=brief)
    if not prior:
        db.execute("UPDATE goals SET deadline=? WHERE id=?", (at, goal))
    return goal


def settle(db,actor,generation,operation,receipt,call,name,args,*,now,source,origins):
    """Apply the ordinary local operation and record only its actual outcome."""
    from . import agent_local_effects
    if name=="schedule_reminder":
        goal=schedule(db,actor,generation,operation,args,now=now)
        if not goal:
            return None
        reason=db.execute("SELECT objective FROM goals WHERE id=?",(goal,)).fetchone()[0]
        result=dict(id=goal,at=args["at"],reason=reason)
    elif name=="cancel_reminder":
        row=db.execute("SELECT objective FROM goals WHERE id=?",(args["id"],)).fetchone()
        if not cancel(db,actor,generation,args):
            return None
        result=dict(canceled=args["id"],reason=row[0])
    else:
        raise ValueError("Choose an offered local operation.")
    if origins is not None:
        agent_local_effects.record(db,actor,receipt,call,name,result,at=now,source=source,origins=origins)
    return result


def cancel(db, actor, generation, args):
    """Withdraw an exact unstarted reminder without touching other work."""
    enabled = approval(db, actor)
    if not enabled or enabled[0] != generation or db.execute("SELECT paused FROM person").fetchone()[0]:
        return False
    if not isinstance(args, dict) or set(args) != {"id"} or not isinstance(args["id"], str):
        return False
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_operations'").fetchone():
        return False
    return bool(db.execute("""UPDATE goals SET state='failed',reason='Reminder canceled.',deadline=0
        WHERE id=? AND state=? AND step=0 AND lease=''
        AND EXISTS(SELECT 1 FROM goal_operations WHERE goal=goals.id AND operation GLOB 'reminder:*')""",
        (args["id"],loop.READY)).rowcount)
