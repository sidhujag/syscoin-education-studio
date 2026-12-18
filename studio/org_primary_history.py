"""Member-local inference outcomes. One attempt can require several paid requests."""

from contextlib import contextmanager
from dataclasses import dataclass, field

from . import org_expenses, org_replies, org_store as store


def task(context):
    """Use the actual work channel, without retaining owner text or inferring a topic from prose."""
    if context.get("simulation"):
        return "simulation"
    if org_replies.questions(context) or context.get("owner_followups"):
        return "owner"
    for name in ("group_request", "voice_request", "decision_request"):
        if context.get(name):
            return name.removesuffix("_request")
    if context.get("messages") or context.get("team_result"):
        return "team"
    if context.get("quality_inbox") or context.get("review_cycle"):
        return "review"
    return "routine"


def begin(db, turn, context, exchange):
    """Bind the task at first dispatch, even if the response never arrives."""
    db.execute("CREATE INDEX IF NOT EXISTS org_primary_children ON org_cost_usage(parent_ref) WHERE parent_ref!=''")
    db.execute("""CREATE TABLE IF NOT EXISTS org_primary_attempts(
        turn INTEGER PRIMARY KEY REFERENCES org_primary_uses(turn),
        task TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0)""")
    if exchange:
        kind = "calendar" if "calendar_changes" in context else "exchange"
    else:
        kind = context.get("primary_inference", {}).get("task") or task(context)
        if questions := org_replies.questions(context):
            # Unanswered after a failed send does not mean unseen. An evaluator
            # must not be able to set the answer key after that first dispatch.
            db.execute("""CREATE TABLE IF NOT EXISTS org_primary_presented(
                question INTEGER PRIMARY KEY, turn INTEGER REFERENCES org_primary_uses(turn))""")
            db.executemany("INSERT OR IGNORE INTO org_primary_presented VALUES(?,?)",
                           ((q, turn) for q in questions))
    db.execute("INSERT INTO org_primary_attempts(turn,task) VALUES(?,?)", (turn, kind))


@contextmanager
def tool_charges(db, turn, actor):
    """Attach only new receipts from this synchronous step of the writer transaction."""
    if turn:
        cursor = db.execute("SELECT coalesce(max(rowid),0) FROM org_cost_usage").fetchone()[0]
    yield
    if turn:
        # Recalled results and idempotent replays have no new usage. Tools
        # invoked mid-turn already supply a parent directly at execution.
        db.execute("""UPDATE org_cost_usage SET parent_ref=? WHERE rowid>? AND actor=?
                      AND kind IN ('tools','tool_runs') AND parent_ref=''""", (f"turn:{turn}", cursor, actor))


def skill_receipts(db, actor, turn):
    """Pin only skills executed for this answer, including intermediate calls."""
    from . import org_skills
    if not org_skills.installed(db):
        return []
    return [tuple(row) for row in db.execute("""WITH RECURSIVE calls(ref) AS (
        VALUES(?) UNION SELECT u.usage_ref FROM calls c JOIN org_cost_usage u ON u.parent_ref=c.ref
        WHERE u.parent_ref!='' AND u.actor=? AND u.kind IN ('ordinary','helper'))
        SELECT u.usage_ref,t.artifact FROM calls c JOIN org_cost_usage u ON u.parent_ref=c.ref
        JOIN org_skill_trials t ON t.id=CAST(substr(u.usage_ref,6) AS INTEGER)
        WHERE u.parent_ref!='' AND u.actor=? AND u.kind='tool_runs' AND t.actor=u.actor AND t.phase='run'""",
        (f"turn:{turn}", actor, actor))]


def delivered(db, turn):
    """Called only in the transaction committing the final result."""
    db.execute("UPDATE org_primary_attempts SET delivered=1 WHERE turn=?", (turn,))


def commit(db, turn, context, reports, group_answer, accepted):
    # Bind to this turn's actual replies. Sending a report to a different
    # audience or answering only one of two DMs cannot complete the attempt.
    addressed = org_replies.questions(context) or [r["id"] for r in context.get("owner_followups", ())]
    if addressed:
        answered = db.execute("""SELECT count(DISTINCT message) FROM org_chat_answers
            WHERE message IN (SELECT value FROM json_each(?))
            AND report IN (SELECT value FROM json_each(?))""",
            (store.compact(addressed), store.compact(reports))).fetchone()[0]
        accepted = answered == len(set(addressed))
    elif context.get("group_request"):
        accepted = bool(group_answer)
    if accepted:
        delivered(db, turn)
    return accepted


@dataclass
class _Attempt:
    calls: list = field(default_factory=list)
    tools: dict = field(default_factory=dict)

    @property
    def root(self):
        return self.calls[0]

    @property
    def last(self):
        return self.calls[-1]


def _attempts(db, actor, epoch):
    # Start at the oldest of the last 32 charged primary requests. Child and
    # continuation links are durable even when they share a model and effort,
    # and even when the last reservation never reached the transport.
    first = db.execute("""SELECT min(id) FROM (
        SELECT t.id FROM org_turns t JOIN org_primary_uses p ON p.turn=t.id
        WHERE t.epoch=? AND t.member_id=? AND t.charged ORDER BY t.id DESC LIMIT 32)""",
        (epoch, actor)).fetchone()[0]
    if first is None:
        return []
    charges, results, joins = "NULL parent,NULL price", "NULL task,NULL delivered", []
    ledger = org_expenses.installed(db)
    if ledger:
        charges = "u.parent_ref parent,c.cost_micros price"
        joins.append("""LEFT JOIN org_cost_usage u ON u.usage_ref='turn:'||t.id
            AND u.state='native' AND u.actor=t.member_id AND u.kind IN ('ordinary','helper')
            LEFT JOIN org_cost_receipts c ON c.charge_ref=u.charge_ref""")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_primary_attempts'").fetchone():
        results = "a.task,a.delivered"
        joins.append("LEFT JOIN org_primary_attempts a ON a.turn=t.id")
    rows = db.execute(f"""SELECT t.id,p.route,r.effort,t.status,t.sent_at,t.finished_at,t.charged,
        {charges},{results}
        FROM org_turns t JOIN org_reasoning r ON r.turn_id=t.id
        LEFT JOIN org_primary_uses p ON p.turn=t.id {' '.join(joins)}
        WHERE t.member_id=? AND t.epoch=? AND t.id>=? ORDER BY t.id""", (actor, epoch, first))
    attempts, by_ref = [], {}
    for row in rows:
        if row["route"] and row["charged"]:
            attempt = _Attempt()
            attempts.append(attempt)
        elif row["parent"] in by_ref:
            attempt = by_ref[row["parent"]]
        else:
            continue
        attempt.calls.append(row)
        by_ref[f"turn:{row['id']}"] = attempt
    if by_ref and ledger:
        rows = db.execute("""SELECT u.parent_ref,u.charge_ref,c.cost_micros FROM org_cost_usage u
            LEFT JOIN org_cost_receipts c ON c.charge_ref=u.charge_ref
            WHERE u.parent_ref!='' AND u.actor=? AND u.kind IN ('tools','tool_runs')
            AND u.parent_ref IN (SELECT value FROM json_each(?))""", (actor, store.compact(list(by_ref))))
        for ref, charge, price in rows:
            by_ref[ref].tools[charge] = price
    return attempts


def measurements(db, actor, plan, *, current=None):
    """Rank within a task by fresh blind checks, deliveries, then fully priced cost per delivery."""
    checks = {c.turn: c.passed for c in plan.checks}
    groups = {}
    for attempt in _attempts(db, actor, plan.epoch):
        root = attempt.root
        key = root["route"], root["effort"], root["task"] or "legacy"
        groups.setdefault(key, []).append(attempt)
    result = []
    for (route, effort, kind), attempts in groups.items():
        requests = [r for a in attempts for r in a.calls if r["charged"]]
        local = {ref: price for a in attempts for ref, price in a.tools.items()}
        charges = [r["price"] for r in requests] + list(local.values())
        prices = [p for p in charges if p is not None]
        scores, elapsed = [], []
        completed = pending = unknown = 0
        for attempt in attempts:
            root, last = attempt.root, attempt.last
            if root["id"] in checks:
                scores.append(checks[root["id"]])
            if last["finished_at"] is not None and root["sent_at"] is not None:
                elapsed.append(max(0, last["finished_at"] - root["sent_at"]) * 1000)
            if last["status"] in ("preparing", "working"):
                pending += 1
            elif last["status"] == "completed":
                if root["delivered"] or (root["delivered"] is None and root["id"] in checks):
                    completed += 1
                elif root["delivered"] is None:
                    # Pre-upgrade request statuses alone cannot prove delivery.
                    unknown += 1
        missing = len(charges) - len(prices)
        cost = sum(prices) if prices else None
        result.append(dict(route=route, effort=effort, task=kind, attempts=len(attempts),
            completed=completed, failed=len(attempts)-completed-pending-unknown, pending=pending,
            unknown_delivery=unknown, charges=len(charges), charged_calls=len(requests),
            completed_calls=sum(r["status"] == "completed" for r in requests),
            mean_ms=sum(elapsed)//len(elapsed) if elapsed else None,
            known_micros=cost, missing_prices=missing,
            per_delivery_micros=(cost + completed//2)//completed if completed and not (
                missing or pending or unknown) else None,
            checked=len(scores), passed=sum(scores)))

    def rank(row):
        price = row["per_delivery_micros"]
        return (row["task"] != current, row["task"], -row["passed"]/max(1, row["checked"]),
                -row["completed"]/row["attempts"], price is None, price, row["route"], row["effort"])

    return sorted(result, key=rank)
