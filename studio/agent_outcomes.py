"""Personal worker checks and attempt accounting. Caller holds the agent transaction."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import re

from . import client_expenses


# Optional on older stores and snapshots. The worker also runs on stand-alone
# inference databases without personal goals, so never assume a goals table.
TABLES = ("agent_model_trials", "agent_model_steps")
AWARDS = "agent_model_awards"
_SAMPLE_LIMIT = 256
GRANT_CHANGED = "Provider grant changed before completion."
CONTEXT_CHANGED = "Personal context changed before completion."
NO_ANSWER = "No final answer."
APP_STATUS = '{"status_only":true}'
SOURCE_REFUSED = "Current source could not be confirmed before dispatch."
AUTHORIZATION_CHANGED = "Authorization changed before dispatch."
# A withheld request carries no evidence of model quality or availability.
DISCARDED = (GRANT_CHANGED, CONTEXT_CHANGED, SOURCE_REFUSED, AUTHORIZATION_CHANGED)


def mail_stamp(value):
    return isinstance(value,str) and re.fullmatch(r"[0-9a-f]{64}",value) is not None


_MAIL_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _mail_part(digest):
    # Full 256 bits, fixed-width base62. Alphanumeric IDs cannot introduce
    # credential-shaped separators into the general private text guard.
    number=int(digest,16)
    chars=[]
    for _ in range(43):
        number,index=divmod(number,62)
        chars.append(_MAIL_ALPHABET[index])
    return "".join(reversed(chars))


_MAIL_MAX = _mail_part("f"*64)


def full_answer_key(request):
    from .agent_store import digest
    return digest(["full-answer", request])


def mail_request(stamp, step):
    return f"mail-memory:{_mail_part(stamp)}:{_mail_part(step)}"


def mail_link(request, stamp):
    # A portable child explicitly binds its canonical root even after all
    # private proposal content has been compacted.
    if not mail_stamp(stamp) or not isinstance(request,str):
        return False
    prefix=f"mail-memory:{_mail_part(stamp)}:"
    step=request[len(prefix):]
    # The alphabet is ASCII-ordered, so a fixed-width lexical comparison
    # enforces the 256-bit range and exactly one canonical representation.
    return (request.startswith(prefix) and re.fullmatch(r"[A-Za-z0-9]{43}",step) is not None
            and step<=_MAIL_MAX)


def mail_parent(db, actor, objective, route, effort, payer, stamp):
    """Original completed private decision for a local-memory continuation."""
    return bool(mail_stamp(stamp) and db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=?
        AND request_id=? AND objective=? AND route=? AND effort=? AND payer=?
        AND scope='private' AND kind='ordinary' AND check_id IS NULL
        AND state='completed' AND mail_turn IS NULL
        AND typeof(started)='integer' AND typeof(ended)='integer' AND ended>=started""",
        (actor,"mail-choose:"+stamp,objective,route,effort,payer)).fetchone())


# Indexed exact parent, independent of mutable proposals and delivery state.
_MAIL_PARENT = """LEFT JOIN agent_model_runs parent ON parent.actor=r.actor
        AND parent.request_id='mail-choose:'||r.mail_turn AND parent.rowid<r.rowid
        AND length(r.mail_turn)=64 AND r.mail_turn NOT GLOB '*[^0-9a-f]*'
        AND r.scope='private' AND r.kind='ordinary' AND r.check_id IS NULL
        AND parent.objective=r.objective AND parent.route=r.route AND parent.effort=r.effort
        AND parent.payer=r.payer AND parent.scope='private' AND parent.kind='ordinary'
        AND parent.check_id IS NULL AND parent.state='completed' AND parent.mail_turn IS NULL
        AND typeof(parent.started)='integer' AND typeof(parent.ended)='integer' AND parent.ended>=parent.started"""

def mail_children(db, actor, stamp):
    """Only continuations reserved for this signed receipt's original turn."""
    return [row[0] for row in db.execute(f"""SELECT r.request_id FROM agent_model_runs r {_MAIL_PARENT}
        WHERE r.actor=? AND r.mail_turn=? AND parent.request_id IS NOT NULL""",(actor,stamp))
            if mail_link(row[0],stamp)]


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


def _failed(db, actor, goal, root, charges):
    # The goal can still describe an earlier attempt. Require this chain's
    # own failed model receipt, failed checkpoint or decision requesting help.
    if any(c["state"] == "failed" for c in charges):
        return True
    return bool(db.execute("""SELECT 1 FROM checkpoints c JOIN agent_model_steps s
        ON s.goal=c.goal AND s.usage_ref=coalesce(json_extract(c.receipt,'$.usage_ref'),
                                                json_extract(c.receipt,'$.tool_receipt.usage_ref'))
        WHERE c.goal=? AND s.actor=? AND s.root=? AND (c.phase='failed' OR
            c.phase='decision' AND json_extract(c.value,'$.state')='help')""",
        (goal, actor, root)).fetchone())


def _worker(db, actor, row, now):
    """Keep raw attempts, personal checks and permission to rank separate."""
    from . import agent_tools
    from .agent_store import digest
    goal, root = row["goal"], row["usage_ref"]
    charges = list(db.execute("""SELECT p.cost_micros,coalesce(p.cost_micros,m.estimate,m.reserve),
        m.elapsed_ms,m.reason,m.state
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
    discarded = any(c["reason"] in DISCARDED for c in charges)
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
    if question or not (attempt.delivered or _failed(db, actor, goal, root, charges)):
        attempt.personal = "pending"
        return attempt
    attempt.personal = "inactive"
    if check["material"] != _material(db, result) or db.execute(
            "SELECT 1 FROM checkpoints WHERE goal=? AND phase='replan'", (goal,)).fetchone():
        return attempt
    # A failed execution stores its tool receipt inside the failed checkpoint.
    current_local = True
    for tool, in db.execute("""SELECT receipt FROM checkpoints WHERE goal=? AND
            (phase='tool' OR phase='failed' AND json_type(receipt,'$.tool_receipt')='object')""", (goal,)):
        receipt = json.loads(tool)
        ref = receipt.get("tool_receipt", receipt)["usage_ref"]
        try:
            if agent_tools.comparison(db, actor, ref, now=now) != "current":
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


def mail_operation_pointer(request, proposal, stamp=None):
    return ((request.startswith(("mail-answer:","mail-tool:")) or mail_link(request,stamp))
            and isinstance(proposal,dict)
            and set(proposal)=={"operation"} and isinstance(proposal["operation"],str)
            and bool(re.fullmatch(r"action-[0-9a-f]{64}",proposal["operation"])))


def _mail_compacted(row, root):
    """The signed archive settles transport, independently of remembered words."""
    if row["state"]!="completed":
        return False
    raw=row["proposed"]
    if raw is None:
        return not row["text"]
    if row["request_id"]==root and raw==APP_STATUS:
        return not row["text"]
    try:
        proposal=json.loads(raw)
    except (ValueError,TypeError):
        return False
    if isinstance(proposal,dict) and proposal.get("mail_compacted") is True:
        from .agent_inference import operation_proposal
        public=operation_proposal(proposal)
        # This marker is written only by the exact signed archive, retaining
        # private intermediate words but no longer an executable selection.
        retained = isinstance(proposal.get("own_context"),dict) or (
            not row["text"] and ("own_requests" in proposal or "own_effects" in proposal))
        return retained and "own_pending_effect" not in proposal and (
            not public or mail_operation_pointer(row["request_id"],public,row["mail_turn"])
            or row["request_id"]==root and public=={"status_only":True})
    return not row["text"] and mail_operation_pointer(row["request_id"],proposal,row["mail_turn"])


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
                local = (row["mail_turn"]==stamp and mail_link(request,stamp)
                         and turn[0]["state"]=="completed" and turn[0]["mail_turn"] is None
                         and type(turn[0]["started"]) is int and type(turn[0]["ended"]) is int
                         and turn[0]["ended"]>=turn[0]["started"])
                if ((local or request in agent_mail_archive.requests(stamp))
                        and all(row[k] == turn[0][k] for k in ("route", "effort", "payer"))):
                    turn.append(row)
                    continue
        yield row, None
    for stamp, turn in pending.items():
        # Only compact() after the exact signed receipt clears every draft.
        # It can retain an operation pointer on the resource step.
        # A charged, shortened step remains in costs. Only its specific
        # completed replacement can settle that step for this same signed turn.
        from . import model
        settled={r["request_id"] for r in turn if _mail_compacted(r,turn[0]["request_id"])}
        delivered=all(r["request_id"] in settled or (
            r["state"]=="failed" and r["reason"]==model.OUTPUT_LIMIT_REACHED
            and mail_stamp(stamp) and mail_request(stamp,full_answer_key(r["request_id"])) in settled
        ) for r in turn)
        failed = any(r["state"] == "failed" and r["reason"] not in DISCARDED for r in turn)
        # A status-only reply is a delivery. The app couldn't provide a
        # usable result, so it gives no evidence for choosing between models.
        from .agent_inference import operation_proposal
        eligible = failed or (delivered and operation_proposal(
            json.loads(turn[0]["proposed"] or "null"))!={"status_only":True})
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
    # The explicit portable link was validated at reservation and restore.
    # Group its sample before the limit, then match the actual root and scope
    # in _mail_turns. No historical proposal or receipt search is needed.
    fallback = """CASE WHEN r.mail_turn IS NOT NULL AND r.scope='private'
        AND r.kind='ordinary' AND r.check_id IS NULL AND length(r.mail_turn)=64
        AND r.mail_turn NOT GLOB '*[^0-9a-f]*' AND length(r.request_id)=99
        AND r.request_id GLOB 'mail-memory:*:*'
        THEN 'turn:'||r.mail_turn
        WHEN r.scope='private' AND (r.request_id GLOB 'mail-choose:*'
        OR r.request_id GLOB 'mail-app-*:*' OR r.request_id GLOB 'mail-answer:*'
        OR r.request_id GLOB 'mail-tool:*') THEN 'turn:' || substr(r.request_id,-64)
        WHEN r.rowid>=? AND r.scope='private' AND r.request_id GLOB 'mail-result-*'
        THEN coalesce(json_extract(?, '$.'||r.rowid),r.usage_ref)
        ELSE r.usage_ref END"""
    if linked:
        fallback = f"coalesce(s.goal,{fallback})"
    # Select recent cases before loading attempts. A late retry brings its
    # entire original comparison back, even across a long gap in activity.
    rows = db.execute(f"""WITH attempts AS (
        SELECT r.rowid AS seq,c.question,c.expected,c.withdrawn,{fields},
               coalesce(c.question || c.expected,{fallback}) AS sample
        FROM agent_model_runs r {join}
        LEFT JOIN agent_model_checks c ON c.actor=r.actor AND c.check_id={registration}
          AND c.objective=r.objective
        WHERE r.actor=? AND r.objective=? {primary})
        SELECT r.*,a.question,a.expected,a.withdrawn,a.goal,a.task,a.sample
        FROM attempts a JOIN agent_model_runs r ON r.rowid=a.seq
        WHERE a.sample IN (SELECT sample FROM attempts GROUP BY sample ORDER BY max(seq) DESC LIMIT ?)
        ORDER BY a.seq""", (min(reports, default=None), json.dumps(reports), actor, objective, _SAMPLE_LIMIT))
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
        elif row["request_id"].startswith("mail-memory:"):
            # A missing or mismatched explicit parent cannot be an independent
            # delivery. Retain the original attempt and cost without ranking.
            task,attempt="answer",Attempt([_cost(row)],False,False)
        else:
            task = "helper" if row["kind"] == "helper" else "answer"
            delivered = row["state"] == "completed" and not row["proposed"]
            active = row["reason"] not in DISCARDED and (not row["check_id"] or
                row["question"] is not None and not row["withdrawn"] and row["state"] != "unknown")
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
    # Pending checks can resolve the same award precedence as award() in
    # this snapshot, without reopening both optional tables for every goal.
    from .agent_store import _reservations
    shared = "'not_required'"
    if _reservations(db):
        shared = """CASE WHEN EXISTS (SELECT 1 FROM reserved_goals WHERE goal=t.goal)
            THEN 'pending' ELSE 'not_required' END"""
    if has_awards(db):
        shared = f"""coalesce((SELECT state FROM agent_model_awards a
            WHERE a.actor=t.actor AND a.goal=t.goal AND a.check_id=t.check_id),{shared})"""
    result = {}
    # Resolve the same latest root while listing each trial. Pending trials
    # have no model row to hydrate; keep every existing evaluation check.
    for goal, withdrawn, shared_award, step in db.execute(f"""SELECT t.goal,c.withdrawn,{shared},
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
                                shared_award=shared_award, eligible=False)
    return result
