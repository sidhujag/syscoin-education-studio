"""Personal turn adapter. Model calls run outside SQLite write transactions."""
import json
import time
from uuid import uuid4

from . import agent_inference, agent_tools, org_expenses
from .agent_core import Step, Turn
from .agent_store import database, digest, encode, text


def now():
    return int(time.time())


def checkpoint(db, goal, number):
    row = db.execute("SELECT value FROM checkpoints WHERE goal=? AND step=?", (goal, number)).fetchone()
    if row is None:
        raise ValueError("Missing agent checkpoint.")
    return json.loads(row[0])


def _step(identity, row):
    key = digest([identity, row["id"], row["step"]])
    if row["phase"] == "tool":
        return Step(key, "tool", row["tool"])
    return Step(key)


def decision_key(identity, goal):
    return digest([identity, "decision", goal])


def routing(db, goal):
    # Persist the handoff before releasing the selection or lease transaction.
    # No route or authority is copied. A real receipt can recover the step.
    db.execute("UPDATE goals SET state='routing',reason='Check the selected model.' WHERE id=?", (goal,))


def require_route(db, goal, key):
    # Consume the automatic wake once. Only a named, explicit selection may
    # replace an interrupted override that never reached its reservation.
    reason = "No model receipt was saved. Name this goal and choose its route to continue."
    db.execute("UPDATE goals SET state='route_check',reason=? WHERE id=?", (reason, goal))
    return dict(state="held", goal=goal, request_id=key, reason=reason)


def _prompt(db, row):
    lines = [" ".join(row["objective"].split())]
    if row["phase"] == "summarize":
        # A separately metered route sees only the requested operation's
        # observation. Never silently forward the full earlier transcript.
        index = db.execute("SELECT max(step) FROM checkpoints WHERE goal=? AND phase='tool'",
                           (row["id"],)).fetchone()[0]
        result = checkpoint(db, row["id"], index)
        lines.append(result if isinstance(result, str) else encode(result))
    else:
        lines.append(row["brief"])
        for key in json.loads(row["memories"]):
            found = db.execute("SELECT text FROM memories WHERE id=?", (key,)).fetchone()
            if not found:
                raise ValueError("A selected memory is missing.")
            lines.append(found[0])
    return text("\n".join(lines), 64000)


def _candidate(db, row, actor):
    # Evaluate local tools only. Shared discovery is separately authorized.
    options = [item for item in agent_tools.discover(db, actor) if item["author"] == actor]
    if row["tool"] == "auto":
        words = set(row["objective"].casefold().split())
        def relevance(item):
            return len(words.intersection(f"{item['name']} {item['purpose']}".casefold().split()))
        options.sort(key=relevance, reverse=True)
        if not options or not relevance(options[0]) or len(options) > 1 and relevance(options[0]) == relevance(options[1]):
            return None
    else:
        options = [item for item in options if row["tool"] in (item["id"], item["name"])]
        if len(options) != 1:
            return None
    candidate = {key: options[0][key] for key in ("id", "version", "digest", "name")}
    if row["phase"] == "plan" and row["step"]:
        previous = db.execute("""SELECT phase,value FROM checkpoints WHERE goal=? AND step<?
                                 AND phase!='failed' ORDER BY step DESC LIMIT 1""",
                              (row["id"], row["step"])).fetchone()
        if previous and previous["phase"] == "learn":
            observed = json.loads(previous["value"])
            if any(candidate[key] != observed[key] for key in ("id", "version", "digest")):
                raise _Wait("help", "The tested method changed. Check the new version before replanning.")
        failure = db.execute("""SELECT receipt FROM checkpoints WHERE goal=? AND step=? AND phase='failed'""",
                             (row["id"], row["step"] - 1)).fetchone()
        if failure and (pin := json.loads(failure["receipt"]).get("plan_digest")) and digest(candidate) != pin:
            raise _Wait("help", "The previous attempt used a different tool. Review it and replan.")
    return candidate


def _observation(db, row, actor):
    # Even a confirmed result must still belong to the effective tool when
    # reusing a summary receipt or committing after a concurrent rollback.
    last = db.execute("""SELECT value,receipt FROM checkpoints
        WHERE goal=? AND phase='tool' ORDER BY step DESC LIMIT 1""", (row["id"],)).fetchone()
    if last is None:
        raise _Wait("help", "No tool observation is available. Inspect the history and replan.")
    pin = json.loads(last["receipt"]).get("tool")
    if not pin or _candidate(db, row, actor) != pin:
        raise _Wait("help", "The source tool changed. Replan using the current version.")
    value = json.loads(last["value"])
    if value is None or isinstance(value, str) and not value.strip() or value in ([], {}):
        raise _Wait("help", "The tool found no usable evidence. Replan with a different input or tool.")


class _Wait(Exception):
    def __init__(self, state, reason):
        self.state, self.reason = state, reason


class Personal:
    def __init__(self, agent, row, lease, route, effort):
        self.agent, self.goal, self.lease = agent, row["id"], lease
        self.objective = org_expenses.objective_id(row["objective"])
        self.route, self.effort = route, effort
        self.candidate = None

    def _current(self, db, step, receipt=None):
        row = db.execute("""SELECT g.* FROM goals g,person p WHERE g.id=? AND g.lease=?
            AND NOT p.paused AND p.identity=?""", (self.goal, self.lease, self.agent.identity)).fetchone()
        if not row or _step(self.agent.identity, row) != step:
            raise _Wait("interrupted", "The agent paused or another run took over. Inspect the latest checkpoint.")
        # A rollback can invalidate a tool result but cannot cancel a request
        # already made. Resolve its outcome before offering a different plan.
        if receipt and receipt["state"] == "unknown":
            raise _Wait("unknown", receipt["reason"] or "Reconcile the outstanding request first.")
        if row["phase"] == "summarize":
            _observation(db, row, self.agent.actor)
        elif row["phase"] == "plan" and self.candidate and _candidate(db, row, self.agent.actor) != self.candidate:
            raise _Wait("help", "The selected tool changed during planning. Check the current version and replan.")
        return row

    def infer(self, step):
        with self.agent.store() as db:
            receipt = agent_inference.receipt(db, self.agent.actor, step.key)
            row = self._current(db, step, receipt)
            if row["phase"] == "plan":
                self.candidate = _candidate(db, row, self.agent.actor)
                if self.candidate is None:
                    raise _Wait("help", "No single matching local tool. Author one or choose its exact name.")
            prompt = _prompt(db, row)
            pin = digest(self.candidate) if self.candidate else None
            select_line = pin is not None and json.loads(row["arguments"]) is None
            if select_line and not prompt.partition("\n")[2].strip():
                raise _Wait("help", "Use provide GOAL TEXT to supply evidence for the local tool.")
            external = bool(db.execute("SELECT 1 FROM originated WHERE goal=?", (self.goal,)).fetchone())
            if not receipt and row["phase"] == "answer" and not row["brief"].strip() and row["memories"] == "[]":
                route = agent_inference.choose(db, self.agent.actor, objective=self.objective,
                    route=self.route, effort=self.effort, context=row["context"], allow_external=external)
                if route["available"] and not route["external"]:
                    raise _Wait("help", "Supply evidence for the local model with provide GOAL TEXT.")
        if receipt is None:
            with database(self.agent.path, detached=True) as db:
                receipt = agent_inference.infer(db, self.agent.actor, prompt,
                    objective=self.objective, request_id=step.key, now=now(), route=self.route,
                    effort=self.effort, context=row["context"], allow_external=external,
                    plan_digest=pin, select_line=select_line,
                    before_send=lambda tx: self._current(tx, step))
        if receipt["state"] != "completed":
            raise _Wait(receipt["state"], receipt["reason"] or "Check the original inference receipt before retrying.")
        if pin and receipt.get("plan_digest") != pin:
            raise _Wait("help", "The saved plan uses another tool version. Check the current version and replan.")
        result = text(receipt["text"], 64000)
        if select_line:
            source = prompt.partition("\n")[2].splitlines()
            if result not in source:
                matches = {line for line in source if result in line}
                if len(matches) != 1:
                    raise _Wait("help", "No unique source line matched. Replan with an explicit tool input.")
                result = matches.pop()
        return result, {k: receipt[k] for k in ("route", "effort", "usage_ref", "tokens",
                        "cost_micros", "elapsed_ms", "factors") if k in receipt}

    def operation(self, step, result):
        if self.candidate:
            return dict(tool=self.candidate, plan=result)

    def observe(self, step):
        with self.agent.store(write=True) as db:
            row = self._current(db, step)
            plan = checkpoint(db, self.goal, row["step"] - 1)
            tool = plan["tool"]
            if _candidate(db, row, self.agent.actor) != tool:
                raise _Wait("help", "The chosen tool changed. Inspect and replan with a current version.")
            value = json.loads(row["arguments"])
            if value is None:
                value = plan["plan"]
            try:
                record = agent_tools.execute(db, self.agent.actor, tool["id"], tool["version"], value,
                                             objective=self.objective, request_id=step.key, now=now())
            except ValueError:
                raise _Wait("help", "Choose an active tool compatible with the input type and size.") from None
        if not record["ok"]:
            raise _Wait("failed", record["error"])
        return record["value"], dict(tool=tool, usage_ref=record.get("usage_ref"))

    def _save(self, step, value, receipt, following):
        text(encode(value), 131072, empty=True)
        with self.agent.store(write=True) as db:
            row = self._current(db, step)
            db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)",
                       (self.goal, row["step"], row["phase"], encode(value), encode(receipt), now()))
            db.execute("""UPDATE goals SET step=step+1, phase=?, state=?, reason='', result=?
                WHERE id=?""", (following, "completed" if following == "done" else "ready",
                                value if following == "done" else "", self.goal))
            # Checkpoint the still-unused selection with the tool result.
            # A preceding model step already cleared its own override.
            if following == "summarize" and (self.route or self.effort):
                routing(db, self.goal)
            current = db.execute("SELECT * FROM goals WHERE id=?", (self.goal,)).fetchone()
            return _step(self.agent.identity, current)

    def advance(self, step, action, usage, observation):
        if step.kind == "tool":
            self.candidate = None
            return self._save(step, observation, usage, "summarize")
        # A route override authorizes one model step. In particular it must
        # not also select a paid or external destination for the tool output.
        self.route = self.effort = ""
        return self._save(step, action, usage, "tool")

    def finish(self, step, result, usage):
        self._save(step, result, usage, "done")
        return {"state": "completed", "goal": self.goal, "text": result, "receipt": usage}

    def pending(self, step):
        return {"state": "ready", "goal": self.goal, "next": step.kind, "request_id": step.key}


def run(agent, *, goal, route, effort, steps):
    if type(steps) is not int or steps < 1:
        raise ValueError("Choose a positive number of steps.")
    lease = uuid4().hex
    with agent.store(write=True) as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            return {"state": "paused", "reason": "Resume the agent to continue."}
        if goal:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            if not row:
                raise ValueError("No such personal objective.")
        else:
            row = db.execute("""SELECT * FROM goals WHERE state IN ('ready','routing') AND deadline<=?
                             ORDER BY rowid LIMIT 1""", (now(),)).fetchone()
            if not row:
                return {"state": "idle", "reason": "Add a goal or inspect held work."}
        if row["state"] == "completed":
            return {"state": "completed", "goal": row["id"], "text": row["result"]}
        if row["deadline"] > now():
            return {"state": "busy", "goal": row["id"], "reason": "This step is already claimed."}
        if not row["step"]:
            # A named regular run must not make a second request under the
            # ordinary step ID while a decision awaits recovery. Older
            # workers could mark the goal as needing help after a switch.
            key = decision_key(agent.identity, row["id"])
            prior = agent_inference.receipt(db, agent.actor, key)
            if prior and prior["state"] == "unknown":
                return dict(state="unknown", goal=row["id"], request_id=key,
                            reason="Reconcile the original decision before continuing.")
            if row["state"] == "deciding" or (row["state"] in ("unknown", "held") and prior and prior["proposal"]):
                return dict(state="held", goal=row["id"], request_id=key,
                            reason="Recover the personal decision with the original options first.")
        if row["state"] in ("routing", "route_check") and (not goal or not route):
            key = _step(agent.identity, row).key
            if not agent_inference.receipt(db, agent.actor, key):
                return require_route(db, row["id"], key)
        # A tool or learning step can precede this run's first model call.
        # Never carry a selection beyond the requested step limit.
        if steps == 1 and row["phase"] in ("learn", "tool"):
            route = effort = ""
        if (route or effort) and row["state"] != "routing":
            routing(db, row["id"])
        db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?", (lease, now() + 300, row["id"]))
    driver = Personal(agent, row, lease, route, effort)
    turn = Turn(_step(agent.identity, row))
    try:
        if row["phase"] == "learn":
            from .agent_practice import learn
            with agent.store(write=True) as db:
                active = driver._current(db, turn.step)
                try:
                    method = learn(db, agent.actor, active, driver.objective, turn.key, now())
                except ValueError as exc:
                    raise _Wait("help", str(exc)) from exc
                if method["ok"]:
                    if route or effort:
                        routing(db, driver.goal)
                    row = db.execute("SELECT * FROM goals WHERE id=?", (driver.goal,)).fetchone()
            if not method["ok"]:
                raise _Wait("help", method["error"])
            turn = Turn(_step(agent.identity, row))
            if steps == 1:
                return dict(driver.pending(turn.step), method=method)
            steps -= 1
        return turn.run(driver, limit=steps)
    except _Wait as wait:
        with agent.store(write=True) as db:
            db.execute("UPDATE goals SET state=?,reason=? WHERE lease=?", (wait.state, wait.reason, lease))
        return {"state": wait.state, "goal": row["id"], "reason": wait.reason, "request_id": turn.key}
    finally:
        with agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease='',deadline=0 WHERE lease=?", (lease,))
