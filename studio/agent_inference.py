"""Personal model policy and receipts. No Studio connection, scheduler or network discovery.

Only the resource owner grants or revokes access, sets independent checks and
reconciles charges. Preference changes and model proposals confer no authority.
Caller owns the SQLite transaction except for infer(), which durably claims a
request before releasing the writer lock and doing any work.
"""
from contextlib import contextmanager
from hashlib import sha256
import hmac
import json
import os
import re
import sqlite3
import time
from uuid import uuid4

from . import agent_models as models, model, org_expenses, text_rules


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS agent_model_grants(
       actor TEXT,route TEXT,payer TEXT,private INTEGER,calls INTEGER,budget INTEGER,
       input_rate INTEGER,output_rate INTEGER,key_env TEXT,pin TEXT,port INTEGER,
       efforts TEXT,tools TEXT,delegate INTEGER,generation TEXT,PRIMARY KEY(actor,route))""",
    """CREATE TABLE IF NOT EXISTS agent_model_preferences(
       id INTEGER PRIMARY KEY,actor TEXT,objective TEXT,route TEXT,effort TEXT,
       policy TEXT,at INTEGER,undone INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS agent_model_runs(
       actor TEXT,request_id TEXT,digest TEXT,objective TEXT,kind TEXT,payer TEXT,route TEXT,
       effort TEXT,scope TEXT,tools TEXT,delegate INTEGER,factors TEXT,usage_ref TEXT UNIQUE,
       started INTEGER,ended INTEGER,state TEXT,reason TEXT,text TEXT DEFAULT '',proposed TEXT,
       elapsed_ms INTEGER,inputs INTEGER,outputs INTEGER,cost INTEGER,estimate INTEGER,
       reserve INTEGER,check_id TEXT,reconciled TEXT,plan_digest TEXT,PRIMARY KEY(actor,request_id))""",
    "CREATE INDEX IF NOT EXISTS agent_model_spend ON agent_model_runs(payer,started)",
    "CREATE INDEX IF NOT EXISTS agent_model_stats ON agent_model_runs(actor,objective,route)",
    """CREATE UNIQUE INDEX IF NOT EXISTS agent_model_reconciled ON agent_model_runs(reconciled)
       WHERE reconciled IS NOT NULL""",
    """CREATE TABLE IF NOT EXISTS agent_model_checks(
       actor TEXT,objective TEXT,check_id TEXT,reviewer TEXT,question TEXT,expected TEXT,
       withdrawn INTEGER DEFAULT 0,PRIMARY KEY(actor,check_id))""",
)
_DEFAULT = models.LOCAL[0]
_POLICIES = ("fixed", "fast", "economy", "measured")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_:.-]{0,99}")


def install(db):
    for sql in _SCHEMA:
        db.execute(sql)
    org_expenses.install(db)


def _id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value) or _unsafe(value):
        raise ValueError("Use a short stable ID.")
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _unsafe(text):
    return (text_rules.CONTROLS.search(text) or text_rules.SECRET.search(text)
            or text_rules.INLINE_SECRET.search(text))


def _positive(n):
    if type(n) is not int or not 1 <= n <= 10**12:
        raise ValueError("Use a positive integer limit.")
    return n


def _tools(names):
    if (not isinstance(names, (list, tuple)) or len(names) > 32 or
            not all(_id(name) for name in names) or len(set(names)) != len(names)):
        raise ValueError("Choose distinct named tools.")
    return tuple(sorted(names))


def _key(db, env, route):
    if env.startswith("@"):
        from .agent_cloud import _read
        key = _read(db, env[1:], route.partition(":")[0])
    else:
        key = os.environ.get(env, "") if env else ""
    return key if re.fullmatch(r"[!-~]{16,1024}", key) else ""


def grant(db, actor, *, route=_DEFAULT, payer="self", key_env="", private=None,
          calls=1000, budget_micros=None, input_rate=None, output_rate=None, port=8080,
          efforts=None, tools=(), delegate=False):
    """Owner-only. Rate ceilings are USD micros per 1,000 input or output tokens.

    Attempts and spend windows are shared across routes on the same payer.
    Re-granting does not reset the rolling window.
    """
    cap = models.capabilities(route)
    _id(actor)
    _id(payer)
    _id(cap["model"])
    _positive(calls)
    private = not cap["external"] if private is None else private
    if type(private) is not bool or type(delegate) is not bool:
        raise ValueError("Choose explicitly whether private content and delegation are permitted.")
    tools = _tools(tools)
    efforts = cap["efforts"] if efforts is None else efforts
    if (not isinstance(efforts, (list, tuple)) or not efforts or
            not set(efforts) <= set(cap["efforts"]) or tools and not cap["tools"]
            or delegate and not cap["delegate"]):
        raise ValueError("The selected route lacks that capability.")
    pin = ""
    if cap["provider"] in ("openai", "anthropic"):
        if not isinstance(key_env, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}|@[A-Za-z0-9][A-Za-z0-9._:-]{0,99}", key_env):
            raise ValueError("Set a credential reference for this provider.")
        key = _key(db, key_env, route)
        if not key:
            raise ValueError("The approved credential is unavailable.")
        pin = _digest([route, key])
        _positive(input_rate)
        _positive(output_rate)
        _positive(budget_micros)
    elif key_env or input_rate or output_rate:
        raise ValueError("Local routes do not accept hosted keys or prices.")
    if budget_micros is not None:
        _positive(budget_micros)
    if cap["provider"] == "llama" and (type(port) is not int or not 1 <= port <= 65535):
        raise ValueError("Use a loopback port.")
    db.execute("INSERT OR REPLACE INTO agent_model_grants VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (actor, route, payer, private, calls, budget_micros, input_rate, output_rate,
                key_env, pin, port if cap["provider"] == "llama" else 0,
                _json(efforts), _json(tools), delegate, uuid4().hex))


def revoke(db, actor, route):
    db.execute("DELETE FROM agent_model_grants WHERE actor=? AND route=?", (actor, route))


def _ready(db, row):
    if not row["key_env"]:
        return True
    key = _key(db, row["key_env"], row["route"])
    return bool(key and hmac.compare_digest(_digest([row["route"], key]), row["pin"]))


def discover(db, actor):
    """No tokens, inference requests, environment names or internet probes."""
    result = []
    for row in db.execute("SELECT * FROM agent_model_grants WHERE actor=? ORDER BY route", (actor,)):
        result.append(dict(models.capabilities(row["route"]), efforts=json.loads(row["efforts"]),
                           tools=json.loads(row["tools"]), delegate=bool(row["delegate"]),
                           private=bool(row["private"]), available=_ready(db, row), payer=row["payer"],
                           input_rate=row["input_rate"], output_rate=row["output_rate"],
                           calls=row["calls"], budget_micros=row["budget"]))
    return result


def prefer(db, actor, *, route, now, objective="", effort="", policy="fixed"):
    """An objective or global preference. Never silently change the authorized payer."""
    if objective:
        _id(objective)
    if policy not in _POLICIES:
        raise ValueError("Unknown selection policy.")
    target = next((c for c in discover(db, actor) if c["route"] == route), None)
    if not target or effort and effort not in target["efforts"]:
        raise ValueError("Choose a granted route and effort.")
    return db.execute("""INSERT INTO agent_model_preferences(actor,objective,route,effort,policy,at)
                       VALUES(?,?,?,?,?,?)""", (actor, objective, route, effort, policy, now)).lastrowid


def undo(db, actor, *, now, objective=""):
    return bool(db.execute("""UPDATE agent_model_preferences SET undone=?
             WHERE id=(SELECT max(id) FROM agent_model_preferences WHERE actor=? AND objective=? AND undone=0)""",
             (max(now, 1), actor, objective)).rowcount)


def benchmark(db, actor, *, objective, check_id, reviewer, prompt, expected):
    """An independent evaluator pins a blind exact-answer check before either run."""
    if (reviewer == actor or not isinstance(expected, str) or not expected.strip() or
            not isinstance(prompt, str) or not prompt.strip()):
        raise ValueError("Use an independent reviewer and nonempty test.")
    db.execute("""INSERT INTO agent_model_checks(actor,objective,check_id,reviewer,question,expected)
               VALUES(?,?,?,?,?,?)""", (_id(actor), _id(objective), _id(check_id), _id(reviewer),
                                        _digest(prompt), _digest(expected.strip())))


def withdraw(db, actor, check_id):
    db.execute("UPDATE agent_model_checks SET withdrawn=1 WHERE actor=? AND check_id=?", (actor, check_id))


def _measurements(db, actor, objective, routes):
    stats = {r: dict(samples=0, successes=0, total_ms=0, cost=0, priced=0, estimate=0, checks={}) for r in routes}
    rows = db.execute("""SELECT r.route,r.elapsed_ms,r.cost,r.state,r.text,c.expected,c.check_id,
            coalesce(r.cost,r.estimate,r.reserve)
            FROM agent_model_runs r LEFT JOIN agent_model_checks c ON c.actor=r.actor
            AND c.check_id=r.check_id AND c.objective=r.objective AND NOT c.withdrawn
            WHERE r.actor=? AND r.objective=? ORDER BY r.rowid DESC LIMIT 256""", (actor, objective))
    for route, elapsed, cost, state, text, expected, check, estimate in rows:
        if route not in stats:
            continue
        s = stats[route]
        s["samples"] += 1
        s["successes"] += state == "completed"
        s["total_ms"] += elapsed or 0
        s["estimate"] += estimate
        if cost is not None:
            s["cost"] += cost
            s["priced"] += 1
        if check:
            # One score per blind check and route. A retry cannot multiply the evidence.
            s["checks"][check] = int(state == "completed" and _digest(text.strip()) == expected)
    return stats


def measurements(db, actor, objective):
    """Return compact policy evidence without inputs, answers or independent answer keys."""
    routes = [c["route"] for c in discover(db, actor)]
    return [dict(route=route, attempts=s["samples"], completed=s["successes"],
                 mean_ms=s["total_ms"] // s["samples"], known_micros=s["cost"] if s["priced"] else None,
                 missing_prices=s["samples"]-s["priced"], checked=len(s["checks"]), passed=sum(s["checks"].values()))
            for route, s in _measurements(db, actor, objective, routes).items() if s["samples"]]


def _pick(db, actor, objective, candidates, anchor, policy):
    stats = _measurements(db, actor, objective, candidates)
    common = set(stats[anchor]["checks"])
    if policy == "measured":
        if not common:
            return anchor, "No current paired checks. Kept the configured route."
        candidates = {route: c for route, c in candidates.items() if common <= stats[route]["checks"].keys()}
        if not any(stats[route]["checks"][check] for check in common for route in candidates):
            return anchor, "No candidate passed an independent check. Kept the configured route."

    def rank(route):
        s = stats[route]
        count = s["samples"] or 1
        quality = sum(s["checks"].get(check, 0) for check in common)
        reliable = s["successes"]/count if s["samples"] else 0.5
        price = ((s["estimate"]/count) if s["samples"] else
                 (candidates[route]["input_rate"] or 0) + (candidates[route]["output_rate"] or 0))
        latency = s["total_ms"]/count if s["samples"] else float("inf")
        metrics = (latency, price) if policy == "fast" else (price, latency)
        return (-quality, -reliable, *metrics, route != anchor, route)

    best = min(candidates, key=rank)
    s = stats[best]
    return best, (f"{policy} policy · {len(common)} paired checks · "
                  f"{s['successes']}/{s['samples']} completed · price and latency considered")


def choose(db, actor, *, objective="", route="", effort="", context="minimal",
           tools=(), delegate=False, modality="text", now=None, allow_external=True):
    """Read-only decision. Selection happens before the first call, including on a cold machine."""
    tools = _tools(tools)
    if (type(delegate) is not bool or type(allow_external) is not bool
            or context not in ("minimal", "private") or not isinstance(route, str)):
        raise ValueError("Choose a supported inference scope.")
    if objective:
        _id(objective)
    pref = db.execute("""SELECT route,effort,policy FROM agent_model_preferences
              WHERE actor=? AND objective IN ('',?) AND undone=0
              ORDER BY objective!='' DESC,id DESC LIMIT 1""", (_id(actor), objective)).fetchone()
    chosen = route or (pref["route"] if pref else _DEFAULT)
    policy = "fixed" if route or not pref else pref["policy"]
    effort = effort or (pref["effort"] if pref and not route else "")
    routes = {c["route"]: c for c in discover(db, actor)}
    selected = routes.get(chosen)
    base = dict(route=chosen, available=False, external=chosen not in models.LOCAL)
    if not selected:
        return dict(base, reason="Grant the selected route on this machine or choose another one.")

    def held(c):
        if c["external"] and not allow_external:
            return "Authorize this instance before using an external adapter."
        if not c["available"]:
            return "Review the selected credential before continuing."
        if context == "private" and not c["private"]:
            return "Private data is not approved for this destination."
        if modality not in c["modalities"]:
            return "The selected model cannot process this modality."
        if not set(tools) <= set(c["tools"]) or delegate and not c["delegate"]:
            return "Request compatible tools and delegation or select a different route."
        if effort and effort not in c["efforts"]:
            return "The selected effort is not supported."
        return ""

    if reason := held(selected):
        return dict(base, reason=reason)
    reason = "Explicit turn override." if route else "Agent preference." if pref else "Fast local default."
    if policy != "fixed":
        candidates = {k: c for k, c in routes.items() if c["payer"] == selected["payer"] and not held(c)}
        chosen, reason = _pick(db, actor, objective, candidates, chosen, policy)
        selected = candidates[chosen]
    return dict(selected, effort=effort or selected["efforts"][0], tools=list(tools), delegate=delegate,
                context=context, reason=reason)


def _receipt(row):
    return dict(state=row["state"], reason=row["reason"], text=row["text"], route=row["route"],
                usage_ref=row["usage_ref"], charge_ref=row["usage_ref"], effort=row["effort"],
                factors=row["factors"], context=row["scope"], tools=json.loads(row["tools"]),
                plan_digest=row["plan_digest"] if "plan_digest" in row.keys() else None,
                delegate=bool(row["delegate"]), proposal=json.loads(row["proposed"] or "null"),
                elapsed_ms=row["elapsed_ms"], cost_micros=row["cost"], estimate_micros=row["estimate"],
                tokens=dict(input_tokens=row["inputs"], output_tokens=row["outputs"]))


def receipt(db, actor, request_id):
    row = db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?", (actor, request_id)).fetchone()
    return _receipt(row) if row else None


def _record(db, actor, request_id):
    row = db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?", (actor, request_id)).fetchone()
    org_expenses.record(db, row["started"], objective=row["objective"], kind=row["kind"], actor=actor,
                        usage_ref=row["usage_ref"], cost_micros=row["cost"], state=row["state"],
                        inputs=row["inputs"], outputs=row["outputs"])
    return _receipt(row)


@contextmanager
def _write(db):
    if not isinstance(db, sqlite3.Connection):
        from .agent_postgres import Postgres
        if not isinstance(db, Postgres):
            raise ValueError("Choose a personal inference store.")
        with db.transaction(write=True) as current:
            yield current
        return
    if db.in_transaction:
        raise ValueError("Finish pending changes before invoking a model.")
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def _hold(route, reason):
    return dict(state="held", route=route, reason=reason, text="", usage_ref=None, charge_ref=None, cost_micros=None,
                tokens=dict(input_tokens=None, output_tokens=None))


def _price(row, inputs, outputs):
    return ((row["input_rate"] or 0)*inputs + (row["output_rate"] or 0)*outputs + 999)//1000


def _contract(tools, delegate):
    if not tools and not delegate:
        return "", None
    # A model may propose a named operation, never execute it or grant a collaborator access.
    fields = dict(text={"type": "string"}, action={"type": "string",
                  "enum": ["answer", *(["delegate"] if delegate else []), *(["tool"] if tools else [])]},
                  name={"type": "string", "enum": ["", *tools]}, argument={"type": "string"})
    return ("Choose answer, or propose one explicitly permitted operation. For delegation put a brief in "
            "argument. For a tool choose its name and supply an argument. No action has happened yet.",
            dict(type="object", properties=fields, required=list(fields), additionalProperties=False))


def infer(db, actor, prompt, *, objective, request_id, now, route="", effort="", context="minimal",
          tools=(), delegate=False, modality="text", allow_external=True, check_id="", kind="ordinary",
          output_limit=1024, before_send=None, plan_digest=None, select_line=False, personal=None):
    """Reserve once. Repeating a request, including after a crash, only returns the existing receipt."""
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 64000 or _unsafe(prompt)
            or kind not in ("ordinary", "helper") or type(now) is not int or now < 0
            or type(output_limit) is not int or not 16 <= output_limit <= 8192):
        raise ValueError("Check the prompt, usage type and limits.")
    _id(actor)
    _id(objective)
    _id(request_id)
    tools = _tools(tools)
    options = dict(objective=objective, route=route, effort=effort, context=context, tools=tools,
                   delegate=delegate, modality=modality)
    if plan_digest is not None:
        if not re.fullmatch("[0-9a-f]{64}", plan_digest) or check_id or tools or delegate:
            raise ValueError("Choose a single tested local tool for this plan.")
    elif select_line:
        raise ValueError("Choose a local tool before selecting its input.")
    request = [prompt, options, kind, check_id, output_limit]
    if plan_digest:
        request.extend([plan_digest, select_line])
    instructions, schema = _contract(tools, delegate)
    if personal is not None:
        from .agent_decisions import Choices
        if (not isinstance(personal, Choices) or plan_digest or tools or check_id or kind != "ordinary"
                or delegate != bool(personal.peers) or context != "private"):
            raise ValueError("Choose one authorized personal decision.")
        instructions, schema = personal.contract()
        request.extend([instructions, schema, personal.pin])
    digest = _digest(request)
    if select_line:
        instructions = ("Select a single source line for the tool input. Return the most relevant "
                        "line verbatim, with no explanation or formatting. The first line is "
                        "the question. Use only the evidence after it. The tool will extract the answer.")
    store = db
    with _write(store) as db:
        previous = db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?",
                              (actor, request_id)).fetchone()
        if previous:
            if previous["digest"] != digest:
                raise ValueError("That request ID belongs to a different inference.")
            return _receipt(previous)
        decision = choose(db, actor, **options, allow_external=allow_external, now=now)
        target = decision["route"]
        if not decision["available"]:
            return _hold(target, decision["reason"])
        if personal is not None and not decision["structured"]:
            return _hold(target, "Choose a structured model for a decision or run the goal directly.")
        row = db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?", (actor, target)).fetchone()
        if check_id and not db.execute("""SELECT 1 FROM agent_model_checks WHERE actor=? AND objective=?
                  AND check_id=? AND question=? AND NOT withdrawn""",
                  (actor, objective, _id(check_id), _digest(prompt))).fetchone():
            return _hold(target, "The independent check is unavailable for this input.")
        if check_id and db.execute("""SELECT 1 FROM agent_model_runs
                WHERE actor=? AND objective=? AND route=? AND check_id=?""",
                (actor, objective, target, check_id)).fetchone():
            return _hold(target, "This model has already attempted that check. Use its original receipt.")
        key = _key(db, row["key_env"], row["route"])
        if row["pin"] and (not key or _digest([target, key]) != row["pin"] or key in prompt):
            return _hold(target, "Check the approved provider settings.")
        calls, used, unresolved = db.execute("""SELECT count(*),coalesce(sum(coalesce(cost,reserve)),0),
             count(*) FILTER (WHERE state='unknown' AND reserve>0)
             FROM agent_model_runs WHERE payer=? AND
             (max(started,coalesce(ended,started))>? OR state='unknown')""", (row["payer"], now-86400)).fetchone()
        # A byte per token plus a framing allowance is a conservative admission estimate.
        # Retain this full reservation until the provider price is known.
        size = len(_json([prompt, instructions, schema]).encode()) + 512
        reserve = _price(row, size, output_limit)
        if unresolved and reserve:
            return _hold(target, "Reconcile the previous provider request first.")
        if calls >= row["calls"] or row["budget"] is not None and used + reserve > row["budget"]:
            return _hold(target, "The rolling call or spend allowance is exhausted.")
        if before_send is not None:
            if (before_send(db) is False or not _ready(db, row) or row != db.execute(
                    "SELECT * FROM agent_model_grants WHERE actor=? AND route=?", (actor, target)).fetchone()):
                return _hold(target, "Authorization changed before dispatch.")
        ref = "personal:" + _digest([actor, request_id])
        if plan_digest and not any(c[1] == "plan_digest" for c in db.execute("PRAGMA table_info(agent_model_runs)")):
            db.execute("ALTER TABLE agent_model_runs ADD COLUMN plan_digest TEXT")
        db.execute("""INSERT INTO agent_model_runs(actor,request_id,digest,objective,kind,payer,route,effort,
            scope,tools,delegate,factors,usage_ref,started,state,reason,reserve,check_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'unknown','Awaiting a confirmed receipt.',?,?)""",
            (actor, request_id, digest, objective, kind, row["payer"], target, decision["effort"], context,
             _json(tools), delegate, decision["reason"], ref, now, reserve, check_id or None))
        if plan_digest:
            db.execute("UPDATE agent_model_runs SET plan_digest=? WHERE actor=? AND request_id=?",
                       (plan_digest, actor, request_id))
        _record(db, actor, request_id)
    start = time.monotonic_ns()
    unspent = False
    counts = None
    text, proposal = "", None
    try:
        answer, counts = models.complete(target, prompt, effort=decision["effort"], key=key, port=row["port"],
                                         limit=output_limit, instructions=instructions, schema=schema)
        if (not isinstance(answer, str) or not answer.strip() or _unsafe(answer) or key and key in answer
                or len(answer.encode()) > 64000 or counts[1] > output_limit):
            raise ValueError
        if schema:
            from .cloud_provider import _unique
            value = json.loads(answer, object_pairs_hook=_unique)
            if (not model._matches(value, schema)
                    or personal is None and (value["action"] == "tool") != bool(value["name"])
                    or key and key in _json(value) or _unsafe(_json(value))):
                raise ValueError
            if personal is not None:
                answer, selection = personal.unpack(value)
                proposal = _json(selection)
            else:
                answer = value["text"]
                if not answer.strip():
                    raise ValueError
                if value["action"] != "answer":
                    proposal = _json({k: value[k] for k in ("action", "name", "argument")})
        state, reason, text = "completed", "", answer.strip()
    except model.StepError as exc:
        counts = exc.usage
        state = "unknown" if exc.uncertain or (not counts and not exc.unspent) else "failed"
        reason = "No confirmed response. Check provider receipts." if state == "unknown" else "Model request failed."
        if exc.unspent and not counts:
            unspent = True
            counts = (0, 0)
    except (ValueError, TypeError, KeyError, RecursionError):
        state, reason = ("failed" if counts else "unknown"), "No usable model answer. Check the receipt."
    except Exception:
        state, reason = "unknown", "Connection interrupted. Reconcile before retrying."
    elapsed = (time.monotonic_ns() - start)//1_000_000
    if counts is not None and (not isinstance(counts, tuple) or len(counts) != 2
            or any(type(n) is not int or n < 0 or n > org_expenses.MAX for n in counts)):
        counts, text, proposal = None, "", None
        state, reason = "unknown", "Reconcile the invalid usage receipt."
    inputs, outputs = counts or (None, None)
    estimate = min(org_expenses.MAX, _price(row, inputs, outputs)) if counts else None
    cost = 0 if not row["pin"] or unspent else getattr(counts, "cost_micros", None)
    if type(cost) is not int or cost < 0 or cost > org_expenses.MAX:
        cost = None
    with _write(store) as db:
        current = db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?", (actor, target)).fetchone()
        if state == "completed" and (current != row or not _ready(db, row)):
            state, reason, text, proposal = "failed", "Provider grant changed before completion.", "", None
        db.execute("""UPDATE agent_model_runs SET ended=?,state=?,reason=?,text=?,proposed=?,elapsed_ms=?,
                 inputs=?,outputs=?,cost=?,estimate=?,reserve=max(reserve,?) WHERE actor=? AND request_id=?
                 AND state='unknown' AND ended IS NULL""",
                 (now+elapsed//1000, state, reason, text, proposal, elapsed, inputs, outputs, cost,
                  estimate, estimate or 0, actor, request_id))
        return _record(db, actor, request_id)


def reconcile(db, actor, request_id, *, now, evidence, spent_micros, text="", inputs=None, outputs=None):
    """Trusted receipt import. No inference or retry. A billed failure may have no usable text."""
    row = db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?", (actor, request_id)).fetchone()
    ref = _digest(_id(evidence))
    if (not row or row["reconciled"] not in (None, ref) or row["cost"] not in (None, spent_micros)
            or type(now) is not int or not row["started"] <= now <= org_expenses.MAX
            or type(spent_micros) is not int or not 0 <= spent_micros <= org_expenses.MAX
            or not isinstance(text, str) or len(text.encode()) > 64000 or _unsafe(text) or text and not text.strip()
            or row["state"] != "unknown" and text and text != row["text"]
            or any(n is not None and (type(n) is not int or not 0 <= n <= org_expenses.MAX)
                   for n in (inputs, outputs))
            or row["inputs"] is not None and inputs not in (None, row["inputs"])
            or row["outputs"] is not None and outputs not in (None, row["outputs"])):
        raise ValueError("Receipt does not match that attempt.")
    if row["reconciled"]:
        return _receipt(row)
    if db.execute("SELECT 1 FROM agent_model_runs WHERE reconciled=?", (ref,)).fetchone():
        raise ValueError("This receipt already reconciled a different request.")
    state = ("completed" if text else "failed") if row["state"] == "unknown" else row["state"]
    db.execute("""UPDATE agent_model_runs SET cost=?,state=?,reason=?,text=?,ended=max(?,coalesce(ended,started)),
               inputs=coalesce(inputs,?),outputs=coalesce(outputs,?),reconciled=?
               WHERE actor=? AND request_id=?""",
               (spent_micros, state, "" if state=="completed" else "No final answer.", text or row["text"],
                now, inputs, outputs, ref, actor, request_id))
    return _record(db, actor, request_id)


_PORTABLE = ("agent_model_preferences", "agent_model_checks", "agent_model_runs")


def export_state(db, actor):
    """For the agent's private backup only. Includes final answers, no raw prompts, grants or keys."""
    return {table: [{k: row[k] for k in row.keys() if k != "id"} for row in db.execute(
            f"SELECT * FROM {table} WHERE actor=? ORDER BY rowid", (actor,))] for table in _PORTABLE}


def restore_state(db, actor, data):
    """Caller authenticates the export and holds a transaction on a fresh database."""
    if not isinstance(data, dict) or set(data) != set(_PORTABLE):
        raise ValueError("Expected a personal inference snapshot.")
    for table in _PORTABLE:
        columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[1] != "id"]
        for record in data[table]:
            if table == "agent_model_runs" and isinstance(record, dict):
                record = {"plan_digest": None, **record}
            if not isinstance(record, dict) or set(record) != set(columns) or record["actor"] != actor:
                raise ValueError("Invalid model history.")
            params = [record[k] for k in columns]
            db.execute(f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})", params)
            if table == "agent_model_runs":
                if record["usage_ref"] != "personal:" + _digest([actor, record["request_id"]]):
                    raise ValueError("Invalid usage identity.")
                _record(db, actor, record["request_id"])
