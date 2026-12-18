"""Actor-scoped primary models on a hosted Start. No network calls during selection.

A primary grant covers role-filtered private text. A check-only grant does
not. Neither replaces the authorities for paid sessions, speech or originals.
"""
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json

from . import cloud_provider as api, model, org_growth, org_primary_history, org_routes as routes, org_store as store
from .org_primary_history import measurements


@dataclass(frozen=True)
class Check:
    question: int
    turn: int
    route: str
    effort: str
    passed: bool


@dataclass(frozen=True)
class Selection:
    route: routes.Route
    options: tuple
    epoch: int
    revision: str
    preference: int
    effort: str
    context: str
    lookup: bool
    delegate: bool
    reason: str
    available: bool
    driver: routes.Adapter | None = field(repr=False)
    # Re-check the effective preference and all its permissions in flight.
    # A score used only to offer a future choice cannot veto today's answer.
    checks: tuple = field(default=(), compare=False)

    @property
    def model(self):
        return self.route.model


def install(db, active, revision):
    starts = [r for r in active if r.initial]
    for row in db.execute("SELECT id,sector,active FROM org_members WHERE active"):
        if sum(r.includes(row) for r in starts) > 1:
            raise ValueError("Choose one initial primary per member.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_primary_approval(
        id INTEGER PRIMARY KEY CHECK(id=1),epoch INTEGER,revision TEXT,routes TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_primary_preferences(
        id INTEGER PRIMARY KEY,epoch INTEGER,actor TEXT,at INTEGER,route TEXT,effort TEXT,
        context TEXT,lookup INTEGER,delegate INTEGER,scope TEXT,checks TEXT,retired INTEGER DEFAULT 0)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_primary_actor
              ON org_primary_preferences(epoch,actor,id DESC) WHERE retired=0""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_primary_uses(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id),route TEXT,context TEXT,
        lookup INTEGER,delegate INTEGER,reason TEXT,revision TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_primary_checks(
        question INTEGER PRIMARY KEY REFERENCES org_events(id),actor TEXT,epoch INTEGER,expected TEXT,
        reviewer TEXT,turn INTEGER UNIQUE REFERENCES org_primary_uses(turn),report INTEGER,
        withdrawn INTEGER DEFAULT 0)""")
    db.execute("INSERT OR REPLACE INTO org_primary_approval VALUES(1,?,?,?)",
               (store.settings(db)["epoch"], revision, store.compact([asdict(r) for r in active])))


def _approval(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_primary_approval'").fetchone():
        return db.execute("""SELECT a.* FROM org_primary_approval a JOIN org_control c USING(epoch)
                             WHERE c.enabled""").fetchone()


def _saved(db, epoch, actor, checks=()):
    current = {(c.question, c.route): c.effort for c in checks if c.passed}
    for row in db.execute("""SELECT * FROM org_primary_preferences WHERE epoch=? AND actor=? AND retired=0
                      ORDER BY scope='next' DESC,id DESC""", (epoch, actor)):
        bound = json.loads(row["checks"])
        if row["scope"] != "measured":
            return row
        # Old preferences could leave effort automatic. Only reuse one if
        # every supporting receipt establishes the same actual effort.
        efforts = {current.get((q, row["route"])) for q in bound}
        if len(efforts) == 1 and None not in efforts and (not row["effort"] or row["effort"] in efforts):
            return dict(row, effort=next(iter(efforts)))


def resolve(db, swarm, actor, now):
    """No primary grant preserves the existing reviewed defaults and one-off checks."""
    from .org_runtime import api_authorized
    approval = _approval(db)
    if not approval:
        return routes.reviewed(db, swarm, actor, now)
    who = store.member(db, actor, active=False)
    pinned = [routes.Route(**p) for p in json.loads(approval["routes"])]
    options = [r for r in pinned if r.includes(who)]
    checks = scored(db, approval["epoch"], actor, now)
    pref = _saved(db, approval["epoch"], actor, checks)
    if not options and not pref:
        return routes.reviewed(db, swarm, actor, now)
    default = routes.Route("openai", swarm.org_api_model, actors=(actor,), primary=True, private=True)
    choices = ()
    if api_authorized(db, swarm):
        allowed = routes.offer(db, swarm, who)
        choices = (default, *(r for r in options if r in allowed))
    selected = next((r for r in options if r.initial), default)
    reason = "Initial approved route." if selected != default else "Fast default."
    if pref:
        selected = next((r for r in (*pinned, default) if r.id == pref["route"]), None)
        if selected is None:
            # A saved default can outlive the deployment that supplied it.
            # Keep its identity for inspection without restoring any grant.
            provider, name = pref["route"].split(":", 1)
            selected = routes.Route(provider, name, actors=(actor,))
        reason = "Next turn override." if pref["scope"] == "next" else "Member preference."
    if pref and pref["scope"] == "measured":
        reason = "Member choice supported by independent checks."
    available = selected in choices and bool(who["active"])
    if not available:
        reason = "Selected provider unavailable. Restore its grant or choose an approved route."
    effort = pref["effort"] if pref else ""
    lookup = bool(pref["lookup"]) if pref else selected.provider == "openai"
    return Selection(selected, choices, approval["epoch"], approval["revision"], pref["id"] if pref else 0,
                     effort, pref["context"] if pref else "full", lookup,
                     bool(pref["delegate"]) if pref else lookup, reason, available,
                     routes.adapter(swarm, selected) if available else None, checks)


def current(db, swarm, actor, now, original):
    plan = resolve(db, swarm, actor, now)
    return plan == original and (not isinstance(plan, Selection) or
                                 (plan.available and plan.driver is original.driver))


def unavailable(db, swarm, now):
    """A cold worker missing an approved implementation must never fall through to the base."""
    approval = _approval(db)
    if not approval:
        return set()
    pinned = [routes.Route(**p) for p in json.loads(approval["routes"])]
    revision, _ = routes._catalog(db, swarm)
    allowed = set(routes._approved(db, swarm, revision))
    prefs = {r[0] for r in db.execute("""SELECT DISTINCT actor FROM org_primary_preferences
                      WHERE epoch=? AND retired=0""", (approval["epoch"],))}
    held = set()
    for row in db.execute("SELECT id,sector,active FROM org_members WHERE active"):
        actor = row["id"]
        pref = None
        if actor in prefs:
            checks = scored(db, approval["epoch"], actor, now)
            if saved := _saved(db, approval["epoch"], actor, checks):
                pref = saved["route"]
                if pref != "openai:" + swarm.org_api_model and not any(r.id == pref for r in pinned):
                    held.add(actor)
        for r in pinned:
            if (r.id == pref if pref else r.initial and r.includes(row)):
                if r.id not in allowed or not r.includes(row):
                    held.add(row["id"])
    return held


def _effort(plan, initial):
    return plan.effort or (initial if initial in plan.route.efforts else plan.route.efforts[0])


def bind(db, turn, plan):
    if not isinstance(plan, Selection):
        return
    db.execute("INSERT INTO org_primary_uses VALUES(?,?,?,?,?,?,?)",
               (turn, plan.route.id, plan.context, plan.lookup, plan.delegate, plan.reason, plan.revision))
    original = db.execute("SELECT effort FROM org_reasoning WHERE turn_id=?", (turn,)).fetchone()[0]
    db.execute("UPDATE org_reasoning SET effort=?,reason=? WHERE turn_id=?",
               (_effort(plan, original), plan.reason, turn))


def _targets(plan):
    return [dict(route=r.id, efforts=list(r.efforts), tools=r.provider == "openai",
                 measured=[e for e in r.efforts if any(c.passed and c.route == r.id and c.effort == e
                                                       for c in plan.checks)],
                 modalities=(["text", "image"] if r.provider == "openai" else ["text"]))
            for r in plan.options]


def _choices(targets, *, compact=False):
    """Only offer approved route/effort pairs and supported tool combinations."""
    groups = {}
    for target in targets:
        for measured, levels in ((False, ["", *target["efforts"]]), (True, target["measured"])):
            if not levels:
                continue
            for lookup in ([False, True] if target["tools"] else [False]):
                names = groups.setdefault((measured, lookup, () if compact else tuple(levels)), [])
                if compact:
                    names.extend(target["route"] + "/" + level for level in levels)
                else:
                    names.append(target["route"])
    # Strict Responses requires a different leading key for each object
    # alternative. Even eight distinct grants fit four compact alternatives.
    if len(groups) > 6:
        return _choices(targets, compact=True)
    branches = [{"type": "null"}]
    for (measured, lookup, levels), names in groups.items():
        if compact:
            fields = dict(route_effort={"type": "string", "enum": names})
        else:
            fields = dict(route={"type": "string", "enum": names},
                          effort={"type": "string", "enum": list(levels)})
        fields.update(context={"type": "string", "enum": ["full", "current"]},
                      lookup={"type": "boolean", "enum": [lookup]},
                      delegate={"type": "boolean"} if lookup else {"type": "boolean", "enum": [False]},
                      scope={"type": "string", "enum": ["measured"] if measured else ["next", "objective", "undo"]})
        branches.append(dict(type="object", properties=fields, required=list(fields), additionalProperties=False))
    return {"anyOf": branches}


def offer(db, plan, context, schema):
    if not isinstance(plan, Selection):
        return routes.offer_choice(plan, context, schema)
    if context.get("simulation"):
        return ""
    task = org_primary_history.task(context)
    context["primary_inference"] = dict(route=plan.route.id, task=task, context=plan.context, lookup=plan.lookup,
                                        delegate=plan.delegate, options=_targets(plan))
    observed = measurements(db, context["you"]["id"], plan, current=task)
    if observed:
        context["primary_inference"]["recent_primary_calls"] = observed
    schema["properties"]["next_inference"] = _choices(context["primary_inference"]["options"])
    return ("\nChoose next_inference for your next turn or this objective, null to keep the current policy. "
            "Use an offered route and effort, combined as route_effort if shown (empty effort uses your "
            "normal level). Current context omits older "
            "history. Set lookup for on-demand search and delegate for optional child inference. "
            "Set both false for text-only models. Managed evaluation has a separate permission. "
            "Use scope undo to revert your last preference, or measured when offered to tie a choice to "
            "current independent passes for that route and effort. Compare like tasks by independent checks, "
            "delivered results and whole-attempt cost. Unpriced calls have unknown costs.")


def propose(db, actor, now, config, option):
    """Reject an invalid proposal before retiring any existing choice."""
    if not model._matches(option, _choices(config["options"])):
        return False
    if option and "route_effort" in option:
        route, effort = option["route_effort"].split("/")
        option = dict(option, route=route, effort=effort)
    try:
        remember(db, actor, now, config, option)
    except ValueError:
        # A passing check may have retired since preparation.
        return False
    return True


def remember(db, actor, now, config, option):
    """Only a validated reply can select a future route. No prompt or rationale is retained."""
    epoch = store.settings(db)["epoch"]
    if option and option["scope"] == "undo":
        undo(db, actor, now)
        return
    checks = []
    if option:
        selected = next((r for r in config["options"] if r["route"] == option["route"]), None)
        if (not selected or option["effort"] and option["effort"] not in selected["efforts"]
                or option["lookup"] and not selected["tools"] or option["delegate"] and not option["lookup"]):
            raise ValueError("Invalid primary route capabilities.")
        if option["scope"] == "measured":
            support = [c for c in scored(db, epoch, actor, now) if c.passed and c.route == option["route"]
                       and (not option["effort"] or c.effort == option["effort"])]
            levels = {c.effort for c in support}
            if len(levels) != 1:
                raise ValueError("Choose an effort supported by an independent check.")
            option = dict(option, effort=next(iter(levels)))
            checks = [c.question for c in support]
    db.execute("""UPDATE org_primary_preferences SET retired=1
                  WHERE actor=? AND epoch=? AND scope='next' AND retired=0""", (actor, epoch))
    if not option:
        return
    db.execute("""INSERT INTO org_primary_preferences(epoch,actor,at,route,effort,context,lookup,delegate,scope,checks)
                 VALUES(?,?,?,?,?,?,?,?,?,?)""", (epoch, actor, now, option["route"], option["effort"],
                  option["context"], option["lookup"], option["delegate"], option["scope"], store.compact(checks)))


def prefer(db, swarm, actor, now, *, route, effort="", context="full", lookup=False, delegate=False,
           scope="objective"):
    """Trusted per-agent policy hook, usable before the first send. The Start grant is still required."""
    plan = resolve(db, swarm, actor, now)
    if (not isinstance(plan, Selection) or context not in ("full", "current") or type(effort) is not str
            or scope not in ("next", "objective", "measured") or type(delegate) is not bool or type(lookup) is not bool
            or not any(r.id == route for r in plan.options)):
        raise ValueError("Select a current primary route.")
    remember(db, actor, now, {"options": _targets(plan)}, dict(route=route, effort=effort, context=context,
             lookup=lookup, delegate=delegate, scope=scope))


def undo(db, actor, now):
    if not _approval(db):
        return False
    epoch = store.settings(db)["epoch"]
    if pref := _saved(db, epoch, actor, scored(db, epoch, actor, now)):
        db.execute("UPDATE org_primary_preferences SET retired=1 WHERE id=?", (pref["id"],))
        return True
    return False


def inspect(db, swarm, actor, now):
    """Authenticated profile summary. No credentials, prompts, reasoning text or account identifiers."""
    who = store.member(db, actor, active=False)
    plan = resolve(db, swarm, actor, now)
    active = isinstance(plan, Selection)
    name = plan.model if plan else swarm.org_api_model
    provider = plan.route.provider if active else "openai"
    effort, reason = org_growth.choose(db, who)
    if active:
        effort, reason = _effort(plan, effort), plan.reason
    lookup = plan.lookup if active else True
    delegate = plan.delegate if active else True
    tables = {row[0] for row in db.execute("""SELECT name FROM sqlite_master WHERE name IN
                             ('org_primary_uses','org_cost_receipts','org_route_uses')""")}
    route, joins = [], []
    if "org_primary_uses" in tables:
        joins.append("LEFT JOIN org_primary_uses p ON p.turn=t.id")
        route.append("p.route")
    if "org_route_uses" in tables:
        joins.append("LEFT JOIN org_route_uses c ON c.turn=t.id")
        route.append("c.route")
    cost = "NULL"
    if "org_cost_receipts" in tables:
        joins.append("LEFT JOIN org_cost_receipts e ON e.charge_ref='turn:'||t.id")
        cost = "e.cost_micros"
    display = "'openai:'||t.model"
    if route:
        display = f"coalesce({','.join(route)},{display})"
    recent = [dict(row) for row in db.execute(f"""SELECT t.id AS turn,{display} AS route,r.effort,t.status,
              t.input_tokens,t.output_tokens,(t.finished_at-t.sent_at)*1000 AS elapsed_ms,{cost} AS cost_micros
              FROM org_turns t JOIN org_reasoning r ON r.turn_id=t.id {' '.join(joins)}
              WHERE t.member_id=? AND t.charged ORDER BY t.id DESC LIMIT 8""", (actor,))]
    return dict(provider=provider, model=name, route=provider+":"+name, recent=recent,
                available=bool(who["active"] and (not active or plan.available)),
                effort=effort, context=plan.context if active else "full", reason=reason,
                tools=(["search_studio"] if lookup else []) + (["infer"] if delegate else []),
                delegate=delegate, options=_targets(plan) if active else [],
                measurements=measurements(db, actor, plan) if active else [])


class Request:
    """The pod binds each parent, child and continuation to an approved implementation."""

    def __init__(self, provider, plan, sector):
        self.provider = provider
        self.plan = plan
        self.sector = sector

    def infer(self, call, **kw):
        # A blank child target inherits the parent's model and its effort limit.
        # Explicitly routed children are independently checked by org_routes.bind.
        if not self.plan.delegate or (not call.route and kw["effort"] not in self.plan.route.efforts):
            raise model.StepError(api._CONFIG, unspent=True)
        return self.provider.infer(call, **kw)

    def __call__(self, name, selected, packet, schema, instructions, **kw):
        plan = self.plan
        if (not plan.available or name != "organization_turn" or selected != plan.model
                or kw.get("effort") not in plan.route.efforts or kw.get("lookup") and not plan.lookup):
            raise model.StepError(api._CONFIG, unspent=True)
        if plan.context == "current":
            # Ordinary turns already skipped recall. Keep the same boundary on
            # dedicated packets (e.g. calendar reviews). Pending spoken follow-ups
            # are new commitments and must be visible before being acknowledged.
            packet = {k: v for k, v in packet.items() if k not in (
                "direct_history", "earlier_owner_messages", "earlier_studio", "last_moves", "memory", "matches",
                "earlier_view", "private_dialogue")}
        if plan.route.provider == "openai":
            if not plan.delegate:
                kw.pop("infer", None)
            return self.provider(name, selected, packet, schema, instructions, **kw)
        if not plan.driver or kw.get("recording") or kw.get("continuation") or kw.get("infer"):
            raise model.StepError(api._CONFIG, unspent=True)
        if kw.get("images"):
            instructions += "\nThis is a text-only route. No attachment was supplied. Say so if asked."
        prompt = store.compact(packet)
        limit = kw["output_tokens"]
        if kw["before_send"]() is False:
            raise model.StepError(api._STOP, unspent=True)
        try:
            text, counts = plan.driver.primary(sector=self.sector, model=selected, prompt=prompt,
                                               instructions=instructions, schema=schema, effort=kw["effort"],
                                               limit=limit, timeout=kw["timeout"])
        except model.StepError:
            raise
        except TimeoutError:
            raise model.StepError(api._TIMEOUT, uncertain=True) from None
        except Exception:
            raise model.StepError(api._NETWORK, uncertain=True) from None
        usage = model._usage(counts)
        if usage is None:
            raise model.StepError(api._USAGE, uncertain=True)
        from .cloud_usage import Usage
        details = counts.get("input_tokens_details")
        usage = Usage(usage, details if isinstance(details, dict) else {})
        price = counts.get("cost_micros")
        if type(price) is int and 0 <= price <= 2**53-1:
            usage.cost_micros = price
        if usage[1] > limit:
            raise model.StepError(api._LIMIT, usage=usage)
        try:
            if not isinstance(text, str) or len(text.encode()) > model.MAX_RESPONSE_BYTES:
                raise ValueError
            result = json.loads(text, object_pairs_hook=api._unique)
            store.compact(result).encode()
            if not api.matches_reply(result, schema):
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            raise model.StepError(api._REPLY, usage=usage) from None
        return result, usage


def llama(catalog, env):
    """One named llama.cpp server on loopback. Endpoints are never model inputs."""
    from .agent_models import generated
    name = env.get("CLOUD_LLAMA_MODEL")
    setting = env.get("CLOUD_LLAMA_PORT", "")
    entry = next((r for r in catalog if r.provider == "llama" and r.model == name and r.efforts == ("low",)), None)
    if not entry or not setting.isascii() or not setting.isdigit() or len(setting) > 5 or not 1 <= int(setting) <= 65535:
        return
    port = int(setting)

    def available(model, sector):
        return (model == name and (not entry.sectors or sector in entry.sectors)
                and env.get("CLOUD_LLAMA_MODEL") == name and env.get("CLOUD_LLAMA_PORT") == setting)

    def primary(*, sector, model, **packet):
        if not entry.primary or not available(model, sector):
            raise ValueError
        text, counts = generated(provider="llama", name=model, key="", port=port, **packet)
        return text, dict(counts, cost_micros=0)

    def infer(*, sector, model, system, input, notes, effort, max_output_tokens, timeout):
        if not available(model, sector):
            raise ValueError
        prompt = store.compact(dict(notes=notes, input=input)) if notes else input
        text, counts = generated(provider="llama", name=model, key="", port=port,
                                 instructions=system, prompt=prompt, effort=effort,
                                 limit=max_output_tokens, timeout=timeout)
        return text, dict(counts, cost_micros=0)

    return routes.Adapter(f"llama-v1:{name}:{port}", available, infer, primary)


def benchmark(db, actor, question, *, expected, reviewer="owner"):
    """Trusted evaluator pins the exact answer to an unread DM before the actor starts."""
    approval = _approval(db)
    who = store.member(db, actor)
    if (not approval or reviewer == actor or reviewer not in ("owner", who["parent_id"])
            or not reviewer or type(question) is not int):
        raise ValueError("Select a fresh owner question before dispatch.")
    digest = sha256(store.clean(expected, 2000).encode()).hexdigest()
    registration = (actor, approval["epoch"], digest, reviewer)
    old = db.execute("""SELECT actor,epoch,expected,reviewer,withdrawn FROM org_primary_checks
                      WHERE question=?""", (question,)).fetchone()
    if old:
        if tuple(old) != (*registration, 0):
            raise ValueError("That question already has a different or retired check.")
        return
    presented = db.execute("SELECT 1 FROM sqlite_master WHERE name='org_primary_presented'").fetchone()
    if (presented and db.execute("SELECT 1 FROM org_primary_presented WHERE question=?", (question,)).fetchone()
            or not db.execute("""SELECT 1 FROM org_events
            WHERE id=? AND kind='message' AND member_id='owner' AND peer_id=? AND unread=1
            AND NOT EXISTS(SELECT 1 FROM org_turns WHERE member_id=? AND status IN ('preparing','working'))""",
            (question, actor, actor)).fetchone()):
        raise ValueError("Select a fresh owner question before dispatch.")
    db.execute("INSERT INTO org_primary_checks(question,actor,epoch,expected,reviewer) VALUES(?,?,?,?,?)",
               (question, *registration))


def evaluate(db, turn, report, tools=()):
    # A coalesced reply or an ambiguous multi-answer is not a quality measurement.
    check = db.execute("""UPDATE org_primary_checks SET turn=?,report=? WHERE turn IS NULL AND NOT withdrawn
               AND epoch=(SELECT epoch FROM org_turns WHERE id=?)
               AND actor=(SELECT member_id FROM org_events WHERE id=?)
               AND question=(SELECT min(message) FROM org_chat_answers WHERE report=? HAVING count(*)=1)
               RETURNING question,actor""", (turn, report, turn, report, report)).fetchone()
    if check:
        # Pin actual executions and explicit result reads. Merely seeing a
        # catalogue entry must not invalidate an otherwise independent answer.
        question, actor = check
        receipts = [pin for member, kind, pin in tools if member == actor and kind == "result"]
        receipts.extend(org_primary_history.skill_receipts(db, actor, turn))
        db.execute("""CREATE TABLE IF NOT EXISTS org_primary_sources(
            question INTEGER PRIMARY KEY REFERENCES org_primary_checks(question), receipts TEXT NOT NULL)""")
        db.execute("INSERT INTO org_primary_sources VALUES(?,?)", (question, store.compact(receipts)))


def withdraw(db, question):
    db.execute("UPDATE org_primary_checks SET withdrawn=1 WHERE question=?", (question,))


def _supported(db, actor, receipts, now):
    from . import org_generated_tools, org_skills
    try:
        pins = json.loads(receipts)
        if not isinstance(pins, list) or any(not isinstance(p, list) or len(p) != 2
                or not all(isinstance(x, str) for x in p) for p in pins):
            return False
        generated = []
        for ref, proof in pins:
            if ref.startswith("tool:"):
                trials = org_skills.recent(db, actor, now, trial_ids=[int(ref[5:])])
                if not trials or trials[0]["phase"] != "run" or trials[0]["artifact_sha256"] != proof:
                    return False
            else:
                generated.append((actor, "result", (ref, proof)))
        return org_generated_tools.current(db, generated, now)
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        return False


def scored(db, epoch, actor, now):
    """Score committed replies only. If either side is held, remove the endorsement again."""
    from . import org_chat
    # Prior checks retain their historical report but cannot prove which
    # sources backed it. An explicit empty list means an independent answer.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_primary_sources'").fetchone():
        return ()
    rows = list(db.execute("""SELECT c.question,c.report,c.expected,e.body,u.route,s.receipts,c.turn,r.effort
         FROM org_primary_checks c JOIN org_primary_uses u USING(turn)
         JOIN org_primary_sources s USING(question)
         JOIN org_reasoning r ON r.turn_id=c.turn
         JOIN org_events e ON e.id=c.report JOIN org_chat_answers a ON a.report=c.report AND a.message=c.question
         WHERE c.epoch=? AND c.actor=? AND NOT c.withdrawn ORDER BY c.question DESC LIMIT 32""", (epoch, actor)))
    if not rows:
        return ()
    held = org_chat._held(db, now, [item for row in rows for item in row[:2]])
    return tuple(Check(q, turn, route, effort, sha256(body.strip().encode()).hexdigest() == expected)
                 for q, report, expected, body, route, receipts, turn, effort in rows
                 if q not in held and report not in held
                 and _supported(db, actor, receipts, now))
