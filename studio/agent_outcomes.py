"""Personal worker checks and attempt accounting. Caller holds the agent transaction."""
from contextlib import contextmanager
import json

from . import client_expenses


# Optional on older stores and snapshots. The worker also runs on stand-alone
# inference databases without personal goals, so never assume a goals table.
TABLES = ("agent_model_trials", "agent_model_steps")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_steps'").fetchone())


def install(db):
    if installed(db):
        return
    db.execute("""CREATE TABLE agent_model_trials(
        actor TEXT,goal TEXT,check_id TEXT,material TEXT,PRIMARY KEY(actor,goal))""")
    db.execute("""CREATE TABLE agent_model_steps(
        actor TEXT,usage_ref TEXT,goal TEXT,task TEXT,root TEXT,PRIMARY KEY(actor,usage_ref))""")
    db.execute("CREATE INDEX agent_model_chain ON agent_model_steps(actor,goal,root)")


def _root(db, actor, goal):
    row = db.execute("""SELECT root,task FROM agent_model_steps WHERE actor=? AND goal=?
        AND task!='tool' ORDER BY rowid DESC LIMIT 1""", (actor, goal)).fetchone()
    return row[0] if row and row[1] in ("plan", "decision") else ""


@contextmanager
def tool_costs(db, actor, goal):
    """Capture local tool charges from this atomic step, including rejected tests."""
    install(db)
    start = db.execute("SELECT coalesce(max(rowid),0) FROM org_cost_usage").fetchone()[0]
    yield
    db.execute("""INSERT INTO agent_model_steps(actor,usage_ref,goal,task,root)
        SELECT actor,usage_ref,?,'tool',? FROM org_cost_usage
        WHERE rowid>? AND actor=? AND kind='tools'""", (goal, _root(db, actor, goal), start, actor))


def bind(db, actor, goal, task, ref):
    """A summary belongs to its planner. An explicit retry starts a fresh attempt."""
    install(db)
    root = (task == "summarize" and _root(db, actor, goal)) or ref
    db.execute("INSERT INTO agent_model_steps VALUES(?,?,?,?,?)", (actor, ref, goal, task, root))
    db.execute("""UPDATE agent_model_steps SET root=? WHERE actor=? AND goal=? AND root=''""",
               (root, actor, goal))


def _material(db, row):
    # Plans can legitimately change the selected tool and arguments. The
    # originating brief, memory contents and context must still be the same.
    from .agent_discovery import exact
    from .agent_store import digest
    notes = []
    for key in json.loads(row["memories"]):
        note = db.execute("SELECT text FROM memories WHERE id=?", (key,)).fetchone()
        notes.append((key, note[0] if note else None))
    return digest([row["objective"], row["brief"], row["context"], notes, exact(db, row["id"])])


def evaluate(db, actor, *, goal, reviewer, check_id, expected):
    """Trusted application only. Pin the independent answer before a fresh worker run."""
    from .agent_local import decision_key, _step
    from .agent_store import digest, identifier
    install(db)
    person = db.execute("SELECT identity,actor FROM person").fetchone()
    row = db.execute("SELECT * FROM goals WHERE id=?", (identifier(goal),)).fetchone()
    if (not person or person["actor"] != actor or identifier(reviewer) in (actor, person["identity"])
            or not isinstance(expected, str) or not expected.strip() or not row):
        raise ValueError("Use a fresh personal goal and an independent reviewer.")
    trial = db.execute("""SELECT c.check_id,c.reviewer,c.expected,c.withdrawn FROM agent_model_trials t
        JOIN agent_model_checks c USING(actor,check_id) WHERE t.actor=? AND t.goal=?""", (actor, goal)).fetchone()
    claim = (identifier(check_id), reviewer, digest(expected.strip()), 0)
    if trial:
        if tuple(trial) != claim:
            raise ValueError("The goal's original evaluation cannot be changed or reactivated.")
        return check_id
    if (row["step"] or row["state"] != "ready" or row["lease"]
            or not db.execute("SELECT 1 FROM originated WHERE goal=?", (goal,)).fetchone()
            or db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=? AND request_id IN (?,?)""",
                          (actor, _step(person["identity"], row).key, decision_key(person["identity"], goal))).fetchone()):
        raise ValueError("Pin an independent answer before starting a fresh personal goal.")
    objective = client_expenses.objective_id(row["objective"])
    material = _material(db, row)
    question = digest(["worker", material, row["phase"], row["arguments"], row["tool"]])
    values = (objective, reviewer, question, digest(expected.strip()))
    old = db.execute("""SELECT objective,reviewer,question,expected,withdrawn FROM agent_model_checks
                        WHERE actor=? AND check_id=?""", (actor, identifier(check_id))).fetchone()
    if old and tuple(old) != (*values, 0):
        raise ValueError("This independent check is different or withdrawn.")
    if not old:
        db.execute("""INSERT INTO agent_model_checks(actor,check_id,objective,reviewer,question,expected)
                      VALUES(?,?,?,?,?,?)""", (actor, check_id, *values))
    db.execute("INSERT INTO agent_model_trials VALUES(?,?,?,?)", (actor, goal, check_id, material))
    return check_id


def _worker(db, actor, row, now, *, history=False):
    """Read committed delivery, every charge on the attempt and any still-valid test."""
    from . import agent_tools
    from .agent_store import digest
    goal, root = row["goal"], row["usage_ref"]
    costs = list(db.execute("""SELECT p.cost_micros,coalesce(p.cost_micros,m.estimate,m.reserve),m.elapsed_ms
        FROM agent_model_steps s JOIN org_cost_usage u ON u.usage_ref=s.usage_ref AND u.actor=s.actor
        LEFT JOIN org_cost_receipts p ON p.charge_ref=u.charge_ref
        LEFT JOIN agent_model_runs m ON m.usage_ref=s.usage_ref
        WHERE s.actor=? AND s.goal=? AND s.root=?""", (actor, goal, root)))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='goals'").fetchone():
        return costs, False, None
    result = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
    delivered = bool(result and result["state"] == "completed" and db.execute("""
        SELECT 1 FROM checkpoints c JOIN agent_model_steps s ON s.goal=c.goal
        AND s.usage_ref=json_extract(c.receipt,'$.usage_ref')
        WHERE c.goal=? AND c.step=? AND s.actor=? AND s.root=?""",
        (goal, result["step"] - 1, actor, root)).fetchone())
    check = db.execute("""SELECT c.question,c.expected,t.material FROM agent_model_trials t
        JOIN agent_model_checks c USING(actor,check_id) WHERE t.actor=? AND t.goal=?
        AND c.objective=? AND NOT c.withdrawn""", (actor, goal, row["objective"])).fetchone()
    if (not check or not result or check["material"] != _material(db, result)
            or not delivered and result["state"] not in ("failed", "help")
            or db.execute("""SELECT 1 FROM checkpoints WHERE goal=? AND phase IN ('failed','replan')""",
                          (goal,)).fetchone()):
        return costs, delivered, None
    # Retired methods cannot continue to endorse a model. A disconnected
    # personal store cannot attest to a peer's current sharing authority.
    for tool, in db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND phase='tool'", (goal,)):
        receipt = json.loads(tool)
        if receipt["tool"].get("shared"):
            if history:
                continue
            return costs, delivered, None
        try:
            agent_tools.result(db, actor, receipt["usage_ref"], now=now)
        except ValueError:
            return costs, delivered, None
    passed = delivered and digest(result["result"].strip()) == check["expected"]
    return costs, delivered, ((check["question"], check["expected"]), int(passed))


def attempts(db, actor, objective, now=None):
    """Newest first. Continuations never masquerade as delivered primary answers."""
    from .agent_store import digest
    linked = installed(db)
    fields = "s.goal,s.task" if linked else "NULL AS goal,NULL AS task"
    join = "LEFT JOIN agent_model_steps s USING(actor,usage_ref)" if linked else ""
    primary = "AND (s.root IS NULL OR s.root=r.usage_ref)" if linked else ""
    rows = db.execute(f"""SELECT r.*,c.question,c.expected,{fields} FROM agent_model_runs r {join}
        LEFT JOIN agent_model_checks c ON c.actor=r.actor AND c.check_id=r.check_id
        AND c.objective=r.objective AND NOT c.withdrawn
        WHERE r.actor=? AND r.objective=? {primary} ORDER BY r.rowid DESC LIMIT 256""", (actor, objective))
    for row in rows:
        task = row["task"]
        if row["goal"]:
            costs, delivered, check = _worker(db, actor, row, now)
        else:
            task = "helper" if row["kind"] == "helper" else "answer"
            cost = row["cost"]
            estimate = row["estimate"] if row["estimate"] is not None else row["reserve"]
            costs = [(cost, cost if cost is not None else estimate, row["elapsed_ms"])]
            delivered = row["state"] == "completed" and not row["proposed"]
            passed = delivered and row["question"] and digest(row["text"].strip()) == row["expected"]
            check = ((row["question"], row["expected"]), int(passed)) if row["question"] else None
        yield (row["route"], row["effort"], task), costs, delivered, check


def worker_task(db, actor, goal, objective, request_id, decision):
    """Only the worker's exact current step can become part of its delivery record."""
    from .agent_local import decision_key, _step
    person = db.execute("SELECT identity FROM person WHERE actor=?", (actor,)).fetchone()
    row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
    if (not person or not row or client_expenses.objective_id(row["objective"]) != objective
            or request_id != (decision_key(person[0], goal, row["step"]) if decision else _step(person[0], row).key)):
        raise ValueError("Use the original active goal step.")
    return "decision" if decision else row["phase"]


def deliveries(db, actor, goal):
    """Review every attempt on this goal, including unpriced work and failed continuations."""
    if not installed(db):
        return []
    result = []
    for row in db.execute("""SELECT r.*,s.task,s.goal FROM agent_model_runs r
            JOIN agent_model_steps s USING(actor,usage_ref)
            WHERE s.actor=? AND s.goal=? AND s.root=r.usage_ref ORDER BY r.rowid""", (actor, goal)):
        costs, delivered, check = _worker(db, actor, row, None, history=True)
        prices = [amount for amount, _, _ in costs if amount is not None]
        refs = [ref for ref, in db.execute("""SELECT usage_ref FROM agent_model_steps
            WHERE actor=? AND goal=? AND root=? ORDER BY rowid""", (actor, goal, row["usage_ref"]))]
        result.append(dict(route=row["route"], effort=row["effort"], task=row["task"], delivered=delivered,
                           checked=check is not None, passed=bool(check and check[1]), charges=len(costs),
                           known_micros=sum(prices) if prices else None, missing_prices=len(costs)-len(prices),
                           usage_refs=refs))
    # Practice may stop or wait before there is a primary request to attach it to.
    pending = list(db.execute("""SELECT s.usage_ref,p.cost_micros FROM agent_model_steps s
        JOIN org_cost_usage u USING(actor,usage_ref) LEFT JOIN org_cost_receipts p USING(charge_ref)
        WHERE s.actor=? AND s.goal=? AND s.root='' ORDER BY s.rowid""", (actor, goal)))
    if pending:
        prices = [price for _, price in pending if price is not None]
        result.append(dict(route="", effort="", task="learn", delivered=False, checked=False, passed=False,
                           charges=len(pending), known_micros=sum(prices) if prices else None,
                           missing_prices=len(pending)-len(prices), usage_refs=[ref for ref, _ in pending]))
    return result
