"""Personal worker checks and attempt accounting. Caller holds the agent transaction."""
from contextlib import contextmanager
from dataclasses import dataclass
import json

from . import client_expenses


# Optional on older stores and snapshots. The worker also runs on stand-alone
# inference databases without personal goals, so never assume a goals table.
TABLES = ("agent_model_trials", "agent_model_steps")
AWARDS = "agent_model_awards"
_SAMPLE_LIMIT = 256
GRANT_CHANGED = "Provider grant changed before completion."
CONTEXT_WITHDRAWN = "Personal context was withdrawn."
NO_ANSWER = "No final answer."
APP_STATUS = '{"status_only":true}'
DISCARDED = (GRANT_CHANGED, CONTEXT_WITHDRAWN)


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
    return row[0] if row and row[1] in ("plan", "decision", "iteration") else ""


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
    from . import agent_iterative
    continuation = task == "decision" and agent_iterative.policy(db, goal) is not None
    root = ((task == "summarize" or continuation) and _root(db, actor, goal)) or ref
    # Keep the composite ledger in its own task class. Even a previous
    # runtime reading this store cannot rank an ordinary decision using it.
    db.execute("INSERT INTO agent_model_steps VALUES(?,?,?,?,?)",
               (actor, ref, goal, "iteration" if continuation else task, root))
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
    from . import agent_iterative
    install(db)
    person = db.execute("SELECT identity,actor FROM person").fetchone()
    row = db.execute("SELECT * FROM goals WHERE id=?", (identifier(goal),)).fetchone()
    if (not person or person["actor"] != actor or identifier(reviewer) in (actor, person["identity"])
            or not isinstance(expected, str) or not expected.strip() or not row):
        raise ValueError("Use a fresh personal goal and an independent reviewer.")
    if agent_iterative.iterative_goal(db, row):
        raise ValueError("A composite iterative goal does not support individual-model evaluation.")
    trial = db.execute("""SELECT c.check_id,c.reviewer,c.expected,c.withdrawn FROM agent_model_trials t
        JOIN agent_model_checks c USING(actor,check_id) WHERE t.actor=? AND t.goal=?""", (actor, goal)).fetchone()
    claim = (identifier(check_id), reviewer, digest(expected.strip()), 0)
    if trial:
        if tuple(trial) != claim:
            raise ValueError("The goal's original evaluation cannot be changed or reactivated.")
        return check_id
    from .agent_store import fresh
    if (not fresh(db, row) or row["state"] != "ready" or row["lease"]
            or not db.execute("SELECT 1 FROM originated WHERE goal=?", (goal,)).fetchone()
            or db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=? AND request_id IN (?,?)""",
                          (actor, _step(person["identity"], row).key,
                           decision_key(person["identity"], goal, row["step"]))).fetchone()):
        raise ValueError("Pin an independent answer before starting a fresh personal goal.")
    objective = client_expenses.objective_id(row["objective"])
    material = _material(db, row)
    fields = ["worker", material, row["phase"], row["arguments"], row["tool"]]
    if row["step"]:
        from .agent_discovery import selection
        fields.append(selection(db, row))
    question = digest(fields)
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


def has_awards(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (AWARDS,)).fetchone())


def install_awards(db):
    # Optional. A worker can restore an older archive with a completed but
    # unverified assignment. Missing receipts must never imply approval.
    db.execute("""CREATE TABLE IF NOT EXISTS agent_model_awards(
        actor TEXT,goal TEXT,check_id TEXT,state TEXT NOT NULL,root TEXT,
        CHECK(state IN ('verified','rejected','inconclusive','withdrawn')),
        CHECK((state='verified')=(root IS NOT NULL)),PRIMARY KEY(actor,goal))""")


def award(db, actor, goal, check_id):
    from .agent_store import _reservations
    if has_awards(db):
        receipt = db.execute("""SELECT state,root FROM agent_model_awards
            WHERE actor=? AND goal=? AND check_id=?""", (actor, goal, check_id)).fetchone()
        if receipt:
            return tuple(receipt)
    if _reservations(db) and db.execute("SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone():
        return "pending", None
    return "not_required", None


def record_award(db, actor, job):
    """Mirror a committed coordinator receipt. A replay cannot undo a withdrawal."""
    goal, operation, state = job["goal"], job["operation"], job["state"]
    if not installed(db) or not db.execute("""SELECT 1 FROM agent_model_trials t
            JOIN agent_model_checks c USING(actor,check_id)
            WHERE t.actor=? AND t.goal=? AND t.check_id=? AND c.reviewer=?""",
            (actor, goal, operation, job["reviewer"])).fetchone():
        return
    root = None
    if state == "verified":
        # A worker may have several attempts. Approve only the one that
        # supplied the committed answer in the coordinator's original trace.
        result = db.execute("""SELECT s.root FROM goals g JOIN checkpoints c
            ON c.goal=g.id AND c.step=g.step-1 JOIN agent_model_steps s
            ON s.goal=g.id AND s.usage_ref=json_extract(c.receipt,'$.usage_ref')
            WHERE g.id=? AND g.state='completed' AND s.actor=?""", (goal, actor)).fetchone()
        if not result or not any(a["passed"] and result[0] in a["usage_refs"]
                                 for a in job["trace"]["attempts"]):
            return
        root = result[0]
    install_awards(db)
    db.execute("""INSERT INTO agent_model_awards VALUES(?,?,?,?,?)
        ON CONFLICT(actor,goal) DO UPDATE SET state='withdrawn',root=NULL
        WHERE check_id=excluded.check_id AND excluded.state='withdrawn'""",
        (actor, goal, operation, state, root))


@dataclass
class Attempt:
    costs: list
    delivered: bool
    eligible: bool
    goal: str = ""
    check: tuple | None = None
    personal: str = "not_requested"
    shared: str = "not_required"


def _failed(db, actor, goal, root, state):
    # retry() checkpoints the failed request (possibly a continuation) before
    # clearing the goal state. A later failure belongs only to its own root.
    if db.execute("""SELECT 1 FROM checkpoints c JOIN agent_model_steps s
            ON s.goal=c.goal AND s.usage_ref=json_extract(c.receipt,'$.usage_ref')
            WHERE c.goal=? AND c.phase='failed' AND s.actor=? AND s.root=?""",
            (goal, actor, root)).fetchone():
        return True
    if state not in ("failed", "help"):
        return False
    latest = db.execute("""SELECT root FROM agent_model_steps WHERE actor=? AND goal=?
        AND task!='tool' ORDER BY rowid DESC LIMIT 1""", (actor, goal)).fetchone()
    return bool(latest and latest[0] == root)


def _discarded(db, actor, goal, ref, reason):
    # Older billing imports replaced known failure reasons. Recover only
    # the checkpoint for this exact call, or its still-current goal status.
    if reason == NO_ANSWER:
        prior = db.execute("""SELECT json_extract(value,'$') FROM checkpoints
            WHERE goal=? AND phase='failed' AND json_extract(receipt,'$.usage_ref')=?""",
            (goal["id"], ref)).fetchone()
        if prior:
            reason = prior[0]
        elif goal["state"] == "failed" and goal["reason"] in DISCARDED:
            current = db.execute("""SELECT usage_ref FROM agent_model_steps WHERE actor=? AND goal=?
                AND task!='tool' ORDER BY rowid DESC LIMIT 1""", (actor, goal["id"])).fetchone()
            return bool(current and current[0] == ref)
    return reason in DISCARDED


def _worker(db, actor, row, now):
    """Keep raw attempts, personal checks and permission to rank separate."""
    from . import agent_tools
    from .agent_store import digest
    goal, root = row["goal"], row["usage_ref"]
    charges = list(db.execute("""SELECT p.cost_micros,coalesce(p.cost_micros,m.estimate,m.reserve),
        m.elapsed_ms,m.usage_ref,m.reason
        FROM agent_model_steps s JOIN org_cost_usage u ON u.usage_ref=s.usage_ref AND u.actor=s.actor
        LEFT JOIN org_cost_receipts p ON p.charge_ref=u.charge_ref
        LEFT JOIN agent_model_runs m ON m.usage_ref=s.usage_ref
        WHERE s.actor=? AND s.goal=? AND s.root=?""", (actor, goal, root)))
    attempt = Attempt([c[:3] for c in charges], False, False, goal)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='goals'").fetchone():
        return attempt
    result = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
    if not result:
        return attempt
    attempt.delivered = bool(result["state"] == "completed" and db.execute("""
        SELECT 1 FROM checkpoints c JOIN agent_model_steps s ON s.goal=c.goal
        AND s.usage_ref=json_extract(c.receipt,'$.usage_ref')
        WHERE c.goal=? AND c.step=? AND s.actor=? AND s.root=?""",
        (goal, result["step"] - 1, actor, root)).fetchone())
    from . import agent_iterative
    if agent_iterative.iterative_goal(db, result) and not agent_iterative.single_terminal(db,actor,result,root):
        # Composite deliveries remain unranked; an exact single terminal
        # standing decision is comparable to other individual decisions.
        return attempt
    discarded = any(_discarded(db, actor, result, c["usage_ref"], c["reason"]) for c in charges)
    # A queued question leaves the goal waiting for another participant.
    # Match its exact decision so any earlier failed step still counts.
    question = row["task"] == "decision" and db.execute("""SELECT 1 FROM checkpoints
        WHERE goal=? AND phase='decision' AND json_extract(receipt,'$.usage_ref')=?
        AND json_extract(value,'$.action')='ask'""", (goal, root)).fetchone()
    check = db.execute("""SELECT c.check_id,c.question,c.expected,c.withdrawn,t.material
        FROM agent_model_trials t JOIN agent_model_checks c USING(actor,check_id)
        WHERE t.actor=? AND t.goal=? AND c.objective=?""", (actor, goal, row["objective"])).fetchone()
    if not check:
        # Ordinary ungraded work still contributes its delivery reliability,
        # including an attempted call with an unresolved receipt.
        attempt.eligible = not question and not discarded
        return attempt
    attempt.shared, approved = award(db, actor, goal, check["check_id"])
    if check["withdrawn"]:
        attempt.personal = "withdrawn"
        return attempt
    if discarded:
        attempt.personal = "inactive"
        return attempt
    if question or not (attempt.delivered or row["state"] == "failed" or
                        _failed(db, actor, goal, root, result["state"])):
        attempt.personal = "pending"
        return attempt
    attempt.personal = "inactive"
    if check["material"] != _material(db, result) or db.execute(
            "SELECT 1 FROM checkpoints WHERE goal=? AND phase='replan'", (goal,)).fetchone():
        return attempt
    # A disconnected store can show its personal match on a peer result,
    # but it cannot attest to continued access. Check local tools again.
    current_local = True
    for tool, in db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND phase='tool'", (goal,)):
        receipt = json.loads(tool)
        if receipt["tool"].get("shared"):
            current_local = False
            continue
        try:
            if agent_tools.comparison(db, actor, receipt["usage_ref"], now=now) != "current":
                current_local = False
        except ValueError:
            return attempt
    passed = attempt.delivered and digest(result["result"].strip()) == check["expected"]
    attempt.personal = "passed" if passed else "failed"
    attempt.check = ((check["question"], check["expected"]), int(passed))
    attempt.eligible = current_local and (attempt.shared == "not_required" or
        (attempt.shared == "verified" and root == approved and passed))
    return attempt


def _cost(row):
    price = row["cost"]
    estimate = row["estimate"] if row["estimate"] is not None else row["reserve"]
    return price, price if price is not None else estimate, row["elapsed_ms"]


def _mail_turns(rows):
    # All choices in a signed turn share one answer, even for a plain
    # response, a lookup or a resource handoff. Never join across payers.
    pending = {}
    for row in rows:
        if not row["goal"] and not row["check_id"] and row["scope"] == "private" and row["kind"] == "ordinary":
            request = row["request_id"]
            prefix, _, stamp = request.partition(":")
            if prefix == "mail-choose" and len(stamp) == 64:
                pending[stamp] = [row]
                continue
            stamp = row["sample"].removeprefix("turn:")
            if turn := pending.get(stamp):
                from . import agent_mail_archive
                if ((row["memory_turn"] == stamp or request in agent_mail_archive.requests(stamp))
                        and all(row[k] == turn[0][k] for k in ("route", "effort", "payer"))):
                    turn.append(row)
                    continue
        yield row, None
    for stamp,turn in pending.items():
        # Only compact() after the exact signed receipt clears every draft.
        # It can retain an operation pointer on the resource step.
        from .agent_store import encode
        confirmed = encode(dict(mail_turn=stamp)) if any(r["memory_turn"] for r in turn) else None
        delivered = all(r["state"] == "completed" and not r["text"]
                        and (not r["memory_turn"] or r["proposed"]==confirmed) for r in turn)
        failed = any(r["state"] == "failed" and r["reason"] not in DISCARDED for r in turn)
        # A status-only reply is a delivery. The app couldn't provide a
        # usable result, so it gives no evidence for choosing between models.
        eligible = failed or (delivered and turn[0]["proposed"] != APP_STATUS)
        yield turn[0], Attempt([_cost(r) for r in turn], delivered, eligible)


def _mail_reports(db, actor, objective):
    """One terminal resource report per signed reply. Its parent can be arbitrarily old."""
    from .agent_store import digest
    targets = {key: seq for key, seq in db.execute("""SELECT request_id,rowid FROM agent_model_runs
        WHERE actor=? AND objective=? AND request_id GLOB 'mail-result-*'
          AND kind='ordinary' AND scope='private' AND check_id IS NULL
        ORDER BY rowid DESC LIMIT ?""", (actor, objective, _SAMPLE_LIMIT))}
    if not targets:
        return {}
    # A compacted operation retains its pointer in place of the original proposal.
    reports = {}
    for request, in db.execute("""SELECT request_id FROM agent_model_runs
            WHERE actor=? AND objective=? AND scope='private' AND proposed IS NOT NULL
              AND (request_id GLOB 'mail-answer:*' OR request_id GLOB 'mail-tool:*')
              AND CASE WHEN json_valid(proposed) THEN json_extract(proposed,'$.action')='use'
                    OR json_extract(proposed,'$.operation') IS NOT NULL END
            ORDER BY rowid DESC""", (actor, objective)):
        seq = targets.pop("mail-result-" + digest(request), None)
        if seq is not None:
            reports[seq] = "turn:" + request.partition(":")[2]
            if not targets:
                break
    return reports


def _live_mail_memory(db, actor, objective=None):
    """Original unarchived signed lookup chains with the same accounting scope."""
    if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
        AND name IN ('arrival_reads','person')""").fetchone()[0] != 2:
        return {}
    from . import agent_mail_archive
    links = {}
    scope = "AND m.objective=?" if objective is not None else ""
    args = (actor,objective) if objective is not None else (actor,)
    linked = installed(db)
    root_scope = "AND NOT EXISTS(SELECT 1 FROM agent_model_steps s WHERE s.actor=m.actor AND s.usage_ref=m.usage_ref)" if linked else ""
    for stamp,evidence,*parent in db.execute(f"""SELECT r.stamp,r.evidence,m.objective,m.route,m.effort,m.payer
        FROM arrival_reads r JOIN agent_model_runs m ON m.request_id='mail-choose:'||r.stamp
        JOIN person p ON p.actor=m.actor
        WHERE m.actor=? {scope} {root_scope} AND m.scope='private' AND m.kind='ordinary'
          AND m.check_id IS NULL AND m.state='completed' AND m.ended IS NOT NULL
          AND m.proposed IS NOT NULL AND m.text!=''
          AND r.evidence GLOB 'local1|*'""", args):
        try:
            related = agent_mail_archive.memory_requests(db,actor,stamp,evidence)
        except ValueError:
            continue
        for request in related:
            if request.startswith("mail-memory:"):
                links[request] = stamp,parent
    if not links:
        return {}
    child_scope = "AND NOT EXISTS(SELECT 1 FROM agent_model_steps s WHERE s.actor=r.actor AND s.usage_ref=r.usage_ref)" if linked else ""
    return {request:(seq,links[request][0]) for seq,request,*child in db.execute(f"""SELECT rowid,request_id,
            objective,route,effort,payer FROM agent_model_runs r WHERE actor=? AND scope='private'
            AND kind='ordinary' AND check_id IS NULL AND request_id IN (SELECT value FROM json_each(?))
            {child_scope}""", (actor,json.dumps(list(links)))) if child==links[request][1]}


def attempts(db, actor, objective, now=None):
    """Original attempts first. Continuations belong to their starting request."""
    from .agent_store import digest
    linked = installed(db)
    fields = "s.goal,s.task" if linked else "NULL AS goal,NULL AS task"
    join = """LEFT JOIN agent_model_steps s USING(actor,usage_ref)
              LEFT JOIN agent_model_trials t ON t.actor=s.actor AND t.goal=s.goal""" if linked else ""
    registration = "coalesce(t.check_id,r.check_id)" if linked else "r.check_id"
    primary = "AND (s.root IS NULL OR s.root=r.usage_ref)" if linked else ""
    reports = _mail_reports(db, actor, objective)
    memory = {seq:stamp for seq,stamp in _live_mail_memory(db,actor,objective).values()}
    fallback = """CASE WHEN r.scope='private' AND (r.request_id GLOB 'mail-choose:*'
        OR r.request_id GLOB 'mail-app-*:*' OR r.request_id GLOB 'mail-answer:*'
        OR r.request_id GLOB 'mail-tool:*') THEN 'turn:' || substr(r.request_id,-64)
        WHEN r.rowid>=? AND r.scope='private' AND r.request_id GLOB 'mail-result-*'
        THEN coalesce(json_extract(?, '$.'||r.rowid),r.usage_ref)
        ELSE r.usage_ref END"""
    if linked:
        fallback = f"coalesce(s.goal,{fallback})"
    # Select recent cases before loading attempts. A late retry brings its
    # entire original comparison back, even across a long gap in activity.
    memory_scope = "AND s.goal IS NULL" if linked else ""
    root_scope = "AND NOT EXISTS(SELECT 1 FROM agent_model_steps t WHERE t.actor=p.actor AND t.usage_ref=p.usage_ref)" if linked else ""
    rows = db.execute(f"""WITH roots AS MATERIALIZED (
        SELECT r.rowid AS seq,c.question,c.expected,c.withdrawn,{fields},
            coalesce(c.question || c.expected,{fallback}) AS ordinary_sample,
            CASE WHEN r.scope='private' AND r.kind='ordinary' AND r.check_id IS NULL
                  AND r.request_id GLOB 'mail-memory:*' AND length(r.request_id)=76
                  AND substr(r.request_id,13) NOT GLOB '*[^0-9a-f]*' {memory_scope}
              THEN (SELECT substr(p.request_id,13) FROM agent_model_runs p
                WHERE p.actor=r.actor AND p.request_id='mail-choose:'||coalesce(json_extract(?, '$.'||r.rowid),
                  CASE WHEN json_valid(r.proposed) THEN CASE
                    WHEN r.state='completed' AND r.ended IS NOT NULL AND r.text=''
                      AND r.proposed=json_object('mail_turn',json_extract(r.proposed,'$.mail_turn'))
                    THEN json_extract(r.proposed,'$.mail_turn')
                    WHEN r.proposed=json_object('mail_pending',json_extract(r.proposed,'$.mail_pending'),
                                                'original',json_extract(r.proposed,'$.original'))
                      AND (json_type(r.proposed,'$.original')='null' OR
                           CASE WHEN json_type(r.proposed,'$.original')='text'
                                  AND json_valid(json_extract(r.proposed,'$.original'))
                                THEN json_type(json_extract(r.proposed,'$.original'))='object' END)
                    THEN json_extract(r.proposed,'$.mail_pending') END END)
                  AND length(p.request_id)=76 AND substr(p.request_id,13) NOT GLOB '*[^0-9a-f]*'
                  AND p.objective=r.objective AND p.scope='private' AND p.kind='ordinary' AND p.check_id IS NULL
                  AND p.state='completed' AND p.ended IS NOT NULL {root_scope}
                  AND (p.text='' OR json_extract(?, '$.'||r.rowid) IS NOT NULL
                       OR CASE WHEN json_valid(r.proposed) THEN json_type(r.proposed,'$.mail_pending')='text' END)
                  AND p.route IS r.route AND p.effort IS r.effort AND p.payer IS r.payer) END AS memory_turn
        FROM agent_model_runs r {join}
        LEFT JOIN agent_model_checks c ON c.actor=r.actor AND c.check_id={registration}
          AND c.objective=r.objective
        WHERE r.actor=? AND r.objective=? {primary}), attempts AS MATERIALIZED (
        SELECT seq,question,expected,withdrawn,goal,task,memory_turn,
            coalesce('turn:'||memory_turn,ordinary_sample) AS sample FROM roots)
        SELECT r.*,a.question,a.expected,a.withdrawn,a.goal,a.task,a.sample,a.memory_turn
        FROM attempts a JOIN agent_model_runs r ON r.rowid=a.seq
        WHERE a.sample IN (SELECT sample FROM attempts GROUP BY sample ORDER BY max(seq) DESC LIMIT ?)
        ORDER BY a.seq""", (min(reports, default=None), json.dumps(reports), json.dumps(memory), json.dumps(memory),
                             actor, objective, _SAMPLE_LIMIT))
    for row, mail in _mail_turns(rows):
        task = row["task"]
        if mail:
            task, attempt = "answer", mail
        elif row["goal"]:
            attempt = _worker(db, actor, row, now)
            if task=="iteration" and attempt.eligible:
                # The single-terminal proof is checked by _worker; keep the
                # durable iteration class so old readers cannot misrank it.
                task = "decision"
        elif row["kind"]=="asset":
            task,attempt="asset",Attempt([_cost(row)],row["state"]=="completed",False)
        else:
            task = "helper" if row["kind"] == "helper" else "answer"
            delivered = row["state"] == "completed" and not row["proposed"]
            active = row["reason"] not in DISCARDED and (not row["check_id"] or
                row["question"] is not None and not row["withdrawn"] and row["state"] != "unknown")
            if (row["scope"]=="private" and row["kind"]=="ordinary" and not row["check_id"]
                    and row["request_id"].startswith("mail-memory:") and len(row["request_id"])==76
                    and all(c in "0123456789abcdef" for c in row["request_id"][12:])):
                # No validated parent: preserve its charge but never invent a
                # standalone delivery or ranking sample for a private read.
                delivered = active = False
            attempt = Attempt([_cost(row)], delivered, active)
            if row["question"] and attempt.eligible:
                passed = delivered and digest(row["text"].strip()) == row["expected"]
                attempt.check = ((row["question"], row["expected"]), int(passed))
        yield (row["route"], row["effort"], task), attempt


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
        attempt = _worker(db, actor, row, None)
        costs, check = attempt.costs, attempt.check
        prices = [amount for amount, _, _ in costs if amount is not None]
        refs = [ref for ref, in db.execute("""SELECT usage_ref FROM agent_model_steps
            WHERE actor=? AND goal=? AND root=? ORDER BY rowid""", (actor, goal, row["usage_ref"]))]
        result.append(dict(route=row["route"], effort=row["effort"], task=row["task"],
                           delivered=attempt.delivered, personal_check=attempt.personal,
                           shared_award=attempt.shared, eligible=attempt.eligible,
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


def evaluations(db, actor):
    """Private inspection only. No answer keys, authority or remote reads."""
    if not installed(db):
        return {}
    result = {}
    # Resolve the same latest root while listing each trial. Pending trials
    # have no model row to hydrate; keep every existing evaluation check.
    for goal, check_id, withdrawn, step in db.execute("""SELECT t.goal,t.check_id,c.withdrawn,
            (SELECT s.rowid FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
             WHERE s.actor=t.actor AND s.goal=t.goal AND s.root=r.usage_ref ORDER BY s.rowid DESC LIMIT 1)
            FROM agent_model_trials t JOIN agent_model_checks c USING(actor,check_id)
            WHERE t.actor=?""", (actor,)):
        if step is not None:
            row = db.execute("""SELECT r.*,s.goal,s.task FROM agent_model_steps s
                JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.rowid=?""", (step,)).fetchone()
            attempt = _worker(db, actor, row, None)
            result[goal] = dict(personal_check=attempt.personal, shared_award=attempt.shared,
                                eligible=attempt.eligible)
        else:
            result[goal] = dict(personal_check="withdrawn" if withdrawn else "pending",
                                shared_award=award(db, actor, goal, check_id)[0], eligible=False)
    return result
