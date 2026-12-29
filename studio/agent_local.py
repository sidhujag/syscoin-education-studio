"""Personal turn adapter. Model calls run outside SQLite write transactions."""
import json
import sqlite3
import time
from uuid import uuid4

from . import agent_discovery, agent_inference, agent_models, agent_tools, agent_wasm, client_expenses, source_ref
from .client_connector import WorkspaceOffline
from .agent_core import Step, Turn
from .agent_store import database, digest, encode, identifier, local_only, next_goal, text, task_title


def now():
    return int(time.time())


def route_notice(db, actor, goal):
    """Explain a return to the funded preference without reserving or pinning it."""
    from . import agent_outcomes
    if local_only(db, goal):
        return {"local_only": True}
    if not agent_outcomes.installed(db):
        return {}
    row = db.execute("""SELECT g.objective,g.context,g.phase,g.state,s.task,r.route FROM goals g
        JOIN originated o ON o.goal=g.id JOIN agent_model_steps s ON s.goal=g.id
        JOIN agent_model_runs r USING(actor,usage_ref)
        WHERE g.id=? AND s.actor=? AND s.task!='tool'
        ORDER BY s.rowid DESC LIMIT 1""", (goal, actor)).fetchone()
    if (not row or row["state"] not in ("ready", "failed")
            or row["route"] not in agent_models.LOCAL and not row["route"].startswith("llama:")
            or row["state"] == "failed" and row["task"] == "decision"
            or row["phase"] in ("tool", "summarize") and agent_discovery.exact(db, goal)):
        return {}
    task = "summarize" if row["phase"] == "tool" else row["phase"]
    choice = agent_inference.choose(db, actor, objective=client_expenses.objective_id(row["objective"]),
                                    context=row["context"], task=task, now=now())
    if not choice["available"] or not choice["input_rate"]:
        return {}
    return {"next_inference": dict(route=choice["route"], effort=choice["effort"],
        notice="The local choice was for one step. The next inference may incur charges.")}


def checkpoint(db, goal, number):
    row = db.execute("SELECT value FROM checkpoints WHERE goal=? AND step=?", (goal, number)).fetchone()
    if row is None:
        raise ValueError("Missing agent checkpoint.")
    return json.loads(row[0])


def _step(identity, row):
    key = digest([identity, row["id"], row["step"]])
    if row["phase"] == "iterate":
        return Step(decision_key(identity, row["id"], row["step"]))
    if row["phase"] in ("tool", "iterate_tool"):
        return Step(key, "tool", row["tool"])
    return Step(key)


def decision_key(identity, goal, step=0):
    # Keep the original key for existing goals and archived receipts.
    values = [identity, "decision", goal]
    return digest(values + [step] if step else values)


def initial_plan(db, row):
    """Only an original goal or a deliberate replan can request a fresh choice."""
    return not row["step"] or bool(db.execute("""SELECT 1 FROM checkpoints
        WHERE goal=? AND step=? AND phase IN ('input','replan')""", (row["id"], row["step"]-1)).fetchone())


def decision_usage(receipt):
    return {k: receipt[k] for k in ("route", "effort", "usage_ref", "tokens", "cost_micros",
            "estimate_micros", "elapsed_ms", "factors") if k in receipt}


def _completed(db, row):
    """Build the same result from the committed plan on first delivery and replay."""
    result = dict(state="completed", goal=row["id"], text=row["result"])
    for phase, value, receipt in db.execute("""SELECT phase,value,receipt FROM checkpoints
            WHERE goal=? AND step<? AND phase!='failed' ORDER BY step DESC""", (row["id"], row["step"])):
        if phase == "decision":
            choice = dict(json.loads(value), receipt=json.loads(receipt))
            if choice["state"] == "completed":
                return choice
            result["decision"] = choice
            break
        if "receipt" not in result:
            result["receipt"] = json.loads(receipt)
        if phase not in ("tool", "summarize"):
            break
    return result


def latest_decision(db, goal):
    return db.execute("""SELECT step,value,receipt FROM checkpoints WHERE goal=? AND phase='decision'
                         ORDER BY step DESC LIMIT 1""", (goal,)).fetchone()


def settled_decision(row, saved):
    """A regular resume and a model-driven resume must honor the same decision."""
    if saved and saved["step"] + 1 == row["step"] and row["state"] in ("completed", "help"):
        decision = json.loads(saved["value"])
        # Providing evidence can replace a question with new help at the same step.
        if decision["state"] == row["state"] and (row["state"] != "help" or decision["text"] == row["reason"]):
            return dict(decision, receipt=json.loads(saved["receipt"]))


def decision_retry(db, row):
    """Only an explicit retry of a confirmed failed decision reopens the choice."""
    if row["step"]:
        last = db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND step=? AND phase='failed'",
                          (row["id"], row["step"] - 1)).fetchone()
        if last:
            return json.loads(last["receipt"]).get("decision")


def routing(db, goal):
    # Persist the handoff before releasing the selection or lease transaction.
    # No route or authority is copied. A real receipt can recover the step.
    db.execute("UPDATE goals SET state='routing',reason='Check the selected model.' WHERE id=?", (goal,))


def require_route(db, goal, key):
    # Consume the automatic wake once. Only a named, explicit selection may
    # replace an interrupted override that never reached its reservation.
    reason = "No model receipt was saved. Name this goal and choose its route to continue."
    db.execute("UPDATE goals SET state='route_check',reason=?,lease='',deadline=0 WHERE id=?", (reason, goal))
    return dict(state="held", goal=goal, request_id=key, reason=reason)


def memory_texts(db, keys, *, creating=False):
    """Read only the selected memories, in the original prompt order."""
    if not keys:
        return []
    invalid = None
    valid = keys
    if creating:
        valid = []
        for key in keys:
            try:
                valid.append(identifier(key))
            except ValueError as exc:
                invalid = exc
                break
    found = dict(db.execute("""SELECT id,text FROM memories WHERE id IN
        (SELECT value FROM json_each(?))""", (encode(valid),))) if valid else {}
    result = []
    for key in valid:
        if key not in found:
            raise ValueError("Choose a memory from this agent." if creating else "A selected memory is missing.")
        result.append(found[key])
    if invalid:
        raise invalid
    return result


def _prompt(db, row, *, selected=None):
    lines = [task_title(row["objective"])]
    if row["phase"] == "summarize":
        # A separately metered route sees only the requested operation's
        # observation. Never silently forward the full earlier transcript.
        index = db.execute("SELECT max(step) FROM checkpoints WHERE goal=? AND phase='tool'",
                           (row["id"],)).fetchone()[0]
        result = checkpoint(db, row["id"], index)
        lines.append(result if isinstance(result, str) else encode(result))
    else:
        lines.append(row["brief"])
        lines.extend(memory_texts(db, json.loads(row["memories"])) if selected is None else selected)
    return text("\n".join(lines), 64000)


def _candidate(db, row, actor, agent=None, *, offer=False, scope=None):
    try:
        options = agent_discovery.ranked(db, actor, row, agent_discovery.argument(db, row), agent, scope=scope)
    except WorkspaceOffline as exc:
        raise _Wait("held", str(exc), catalog_offline=True) from None
    if not options or len(options) > 1 and (row["tool"] != "auto" or options[0][0] == options[1][0]):
        return None
    candidate = agent_discovery.pin(options[0][1])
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
    return options[0][1] if offer else candidate


def _reserved_exact(db, goal):
    from . import agent_store
    return (agent_store._reservations(db) and agent_discovery.exact(db, goal)
            and db.execute("SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone())


def _check_tool(db, row, agent, pin):
    if pin and pin.get("shared"):
        try:
            checked = agent_discovery.current(db, agent, row, pin)
        except WorkspaceOffline as exc:
            # Only a coordinator can poll a reserved exact delivery. A fresh
            # read there cannot call a model or run the tool a second time.
            if row["phase"] == "summarize" and _reserved_exact(db, row["id"]):
                raise _Wait("ready", str(exc)) from None
            raise _Wait("held", str(exc), catalog_offline=True) from None
        if not checked:
            state = "held" if row["phase"] == "plan" and _reserved_exact(db, row["id"]) else "help"
            raise _Wait(state, "This Studio method is no longer current or connected. Reconnect or replan.")
        return checked
    card = pin and _candidate(db, row, agent.actor, offer=True)
    if not card or not pin or not agent_discovery.same_operation(card, pin):
        raise _Wait("help", "The source tool changed. Replan using the current version.")
    return None, card


def _observation(db, row, agent):
    # Even a confirmed result must still belong to the effective tool when
    # reusing a summary receipt or committing after a concurrent rollback.
    last = db.execute("""SELECT step,value,receipt FROM checkpoints
        WHERE goal=? AND phase='tool' ORDER BY step DESC LIMIT 1""", (row["id"],)).fetchone()
    if last is None:
        raise _Wait("help", "No tool observation is available. Inspect the history and replan.")
    usage = json.loads(last["receipt"])
    pin, _, field, _ = _planned_input(db, row, last["step"] - 1, agent)
    if usage.get("tool") != pin or usage.get("input_ref") != field:
        raise _Wait("help", "The reader's input changed. Check the source and replan.")
    value = json.loads(last["value"])
    if value is None or isinstance(value, str) and not value.strip() or value in ([], {}):
        raise _Wait("help", "The tool found no usable evidence. Replan with a different input or tool.")
    return value, usage


class _Wait(Exception):
    def __init__(self, state, reason, **details):
        self.state, self.reason = state, reason
        self.details = details


def _planned_input(db, row, step, agent):
    """Check saved lines and argument plans before execution and before delivery."""
    saved = db.execute("SELECT value,receipt FROM checkpoints WHERE goal=? AND step=?", (row["id"], step)).fetchone()
    if not saved:
        raise ValueError("Missing agent checkpoint.")
    plan, receipt = map(json.loads, saved)
    argument = agent_discovery.argument(db, row)
    value = plan["plan"] if argument is None else argument
    if "selection" in plan:
        if source_ref.read(row["brief"], plan["selection"]) != value:
            raise _Wait("help", "The selected passage changed. Review the original brief.")
    # Earlier versions stored a guessed boundary. An old plan must not
    # dispatch the whole document when the original slice is no longer known.
    scope = agent_discovery.selection(db, row)
    tool = plan["tool"]
    connection, card = _check_tool(db, row, agent, tool)
    binding = agent_discovery.bind_input(row, card, value, scope)
    if plan.get("select_record") or binding is None or binding.get("input_ref") != plan.get("input_ref"):
        raise _Wait("help", agent_discovery.RECORD_HELP)
    if argument is None and scope and card.get("reader") and receipt.get("route") in agent_models.LOCAL:
        chosen = agent_discovery.record_line(row, scope, card)
        if not chosen or chosen[1] != value:
            raise _Wait("help", agent_discovery.RECORD_HELP)
    ref = plan.get("input_ref")
    return tool, source_ref.read(value, ref) if ref else value, ref, connection


class Personal:
    def __init__(self, agent, row, lease, route, effort, selection=None, answer_note=None, assigned=None,
                 local_preference=False):
        self.agent, self.goal, self.lease = agent, row["id"], lease
        self.objective = client_expenses.objective_id(row["objective"])
        self.route, self.effort = route, effort
        self.local_preference = local_preference
        self.selection = selection
        self.assigned = assigned
        self.answer_note = answer_note
        self.candidate = None
        self.reply = None
        self.plan_grant = None
        self.passage = None

    def _plan(self, db, row):
        from . import agent_relay
        # A temporary read failure does not reopen discovery. Keep even an
        # unspent choice on this device, tied to its original grant and step.
        if agent_relay._present(db, "goal_plan_checks"):
            saved = db.execute("SELECT * FROM goal_plan_checks WHERE goal=? AND step=?",
                               (self.goal, row["step"])).fetchone()
            if saved:
                self.plan_grant = (saved["route"], saved["effort"], saved["generation"])
                if self.plan_grant[:2] != (self.route, self.effort):
                    raise _Wait("held", "Use the original route and effort to recheck this plan.")
                self.candidate = json.loads(saved["tool"])
                _check_tool(db, row, self.agent, self.candidate)
                return
        card = _candidate(db, row, self.agent.actor, self.agent, offer=True)
        if card is None:
            raise _Wait("help", "No matching method and source record. Choose a passage or ask the agent to decide.")
        self.candidate = agent_discovery.pin(card)
        if self.route and self.candidate.get("shared") and _reserved_exact(db, self.goal):
            grant = db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",
                               (self.agent.actor, self.route)).fetchone()
            if grant:
                self.plan_grant = (self.route, self.effort, grant[0])

    def _verify_reply(self):
        # A connector can block or trigger another worker. Release this
        # device's transaction before asking Studio, then recheck the lease
        # and personal permission in _current before spending or saving.
        if self.reply is None:
            return {}
        studio, binding, proof = self.reply
        if studio is not self.agent._studio or binding is not self.agent._binding:
            raise _Wait("help", "The original connection changed. Review the reply and replan.")
        try:
            studio.check_reply(binding, proof)
        except (WorkspaceOffline, OSError, sqlite3.OperationalError):
            raise _Wait("held", "Reconnect to the original Studio to verify this reply.") from None
        except ValueError as exc:
            raise _Wait("help", str(exc)) from None
        if studio is not self.agent._studio or binding is not self.agent._binding:
            raise _Wait("help", "The original connection changed. Review the reply and replan.")
        return dict(reply=proof)

    def _current(self, db, step, receipt=None):
        row = db.execute("""SELECT g.* FROM goals g,person p WHERE g.id=? AND g.lease=?
            AND NOT p.paused AND p.identity=?""", (self.goal, self.lease, self.agent.identity)).fetchone()
        if not row or _step(self.agent.identity, row) != step:
            raise _Wait("interrupted", "The agent paused or another run took over. Inspect the latest checkpoint.")
        # A rollback can invalidate a tool result but cannot cancel a request
        # already made. Resolve its outcome before offering a different plan.
        if receipt and receipt["state"] == "unknown":
            raise _Wait("unknown", receipt["reason"] or "Reconcile the outstanding request first.")
        from . import agent_relay
        try:
            current = agent_relay.current_recovery(db, self.agent, row)
        except WorkspaceOffline as exc:
            raise _Wait("held", str(exc)) from None
        except ValueError as exc:
            raise _Wait("help", str(exc)) from None
        if self.reply and current != self.reply:
            raise _Wait("help", "The approved peer connection changed. Review the plan.")
        self.reply = current
        if row["phase"] == "summarize":
            self.observed = _observation(db, row, self.agent)
        elif self.candidate:
            if self.plan_grant and not db.execute("""SELECT 1 FROM agent_model_grants
                    WHERE actor=? AND route=? AND generation=?""",
                    (self.agent.actor, self.plan_grant[0], self.plan_grant[2])).fetchone():
                raise _Wait("held", "The original planning grant changed.")
            _check_tool(db, row, self.agent, self.candidate)
        return row

    def infer(self, step):
        with self.agent.store() as db:
            receipt = agent_inference.receipt(db, self.agent.actor, step.key)
            row = self._current(db, step, receipt)
            if row["phase"] == "summarize" and agent_discovery.exact(db, self.goal):
                value, usage = self.observed
                return (value if isinstance(value, str) else encode(value),
                        dict(delivery="exact", usage_ref=usage["usage_ref"]))
            if row["phase"] == "plan":
                self._plan(db, row)
            prompt = _prompt(db, row)
            dialogue = (self.answer_note is not None and row["phase"] == "answer"
                        and bool(self.route) and self.route not in agent_models.LOCAL)
            if dialogue:
                prompt = self.answer_note + prompt
            pin = digest(self.candidate) if self.candidate else None
            argument = agent_discovery.argument(db, row)
            select_line = pin is not None and argument is None
            if select_line:
                number = None
                objective, _, source = prompt.partition("\n")
                scope = agent_discovery.selection(db, row)
                if scope and self.candidate.get("reader"):
                    chosen = agent_discovery.record_line(row, scope, self.candidate)
                    if chosen:
                        number, source = chosen
                        prompt = objective + "\n" + source
                    elif scope.get("match") == "format":
                        raise _Wait("help", agent_discovery.RECORD_HELP)
                if not source.strip():
                    raise _Wait("help", "Use provide GOAL TEXT to supply evidence for the local tool.")
            external = not self.local_preference and bool(db.execute(
                "SELECT 1 FROM originated WHERE goal=?", (self.goal,)).fetchone())
            if not receipt and row["phase"] == "answer" and not row["brief"].strip() and row["memories"] == "[]":
                route = agent_inference.choose(db, self.agent.actor, objective=self.objective,
                    route=self.route, effort=self.effort, context=row["context"], allow_external=external,
                    local_only=local_only(db, self.goal))
                if route["available"] and not route["external"]:
                    raise _Wait("help", "Supply evidence for the local model with provide GOAL TEXT.")
        if receipt is None:
            self._verify_reply()
            def authorize(tx):
                active = self._current(tx, step)
                return self.selection is None or self.selection(tx, active)

            with database(self.agent.path, detached=True) as db:
                receipt = agent_inference.infer(db, self.agent.actor, prompt,
                    objective=self.objective, request_id=step.key, now=now(), route=self.route,
                    effort=self.effort, context=row["context"], allow_external=external,
                    plan_digest=pin, select_line=select_line, goal=self.goal,
                    before_send=authorize, dialogue=dialogue)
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
            if self.candidate.get("reader") and result != row["brief"]:
                try:
                    self.passage = (source_ref.line(row["brief"], number) if number
                                    else source_ref.locate(row["brief"], result))
                except ValueError:
                    raise _Wait("help", agent_discovery.RECORD_HELP) from None
        return result, {k: receipt[k] for k in ("route", "effort", "usage_ref", "tokens",
                        "cost_micros", "elapsed_ms", "factors") if k in receipt}

    def operation(self, step, result):
        if self.candidate:
            scope = {"selection": self.passage} if self.passage else {}
            return dict(tool=self.candidate, plan=result, **scope)

    def observe(self, step):
        proof = self._verify_reply()
        with self.agent.store(write=True) as db, agent_inference.tool_costs(db, self.agent.actor, self.goal):
            row = self._current(db, step)
            tool, value, field, connection = _planned_input(db, row, row["step"] - 1, self.agent)
            if self.selection and not self.selection(db, row):
                raise _Wait("held", "The original assignment is no longer active.")
            if not connection:
                try:
                    record = agent_tools.execute(db, self.agent.actor, tool["id"], tool["version"], value,
                                                 objective=self.objective, request_id=step.key, now=now(),
                                                 defer_unavailable=True)
                except agent_wasm.RunnerUnavailable as exc:
                    raise _Wait("held", str(exc)) from None
                except ValueError:
                    raise _Wait("help", "Choose an active tool compatible with the input type and size.") from None
        if connection:
            # The workspace owns the receipt. A lost acknowledgement or a
            # stopped worker reuses this same operation after reconnecting.
            studio, binding = connection
            if self.assigned:
                binding = binding.during(self.assigned)
            try:
                record = studio.use_shared(binding, tool, value, objective_ref=self.objective, operation=step.key,
                                           **proof)
            except (WorkspaceOffline, OSError, sqlite3.OperationalError):
                raise _Wait("held", "Reconnect to Studio and run this goal to recover the tool receipt.") from None
            except ValueError:
                raise _Wait("help", "Check Studio permission, the approved version and the tool input.") from None
            with self.agent.store(write=True) as db, agent_inference.tool_costs(db, self.agent.actor, self.goal):
                client_expenses.record(db, now(), objective=self.objective, actor=self.agent.actor, kind="tools",
                                    usage_ref=record["usage_ref"], state="completed" if record["ok"] else "failed")
        usage = dict(tool=tool, **{k: record[k] for k in ("usage_ref", "fuel", "elapsed_ns", "module_sha256")
                                  if k in record})
        if field:
            usage["input_ref"] = field
        if not record["ok"]:
            raise _Wait("failed", record["error"], tool_receipt=usage)
        return record["value"], usage

    def _save(self, step, value, receipt, following):
        text(encode(value), 131072, empty=True)
        self._verify_reply()
        with self.agent.store(write=True) as db:
            row = self._current(db, step)
            if following == "tool":
                argument = agent_discovery.argument(db, row)
                binding = agent_discovery.bind_input(row, value["tool"], value["plan"] if argument is None else argument,
                                                      agent_discovery.selection(db, row))
                if binding is None:
                    raise _Wait("help", agent_discovery.RECORD_HELP)
                value.update(binding)
            if self.plan_grant:
                from . import agent_relay
                if agent_relay._present(db, "goal_plan_checks"):
                    db.execute("DELETE FROM goal_plan_checks WHERE goal=?", (self.goal,))
                self.plan_grant = None
            db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)",
                       (self.goal, row["step"], row["phase"], encode(value), encode(receipt), now()))
            db.execute("""UPDATE goals SET step=step+1, phase=?, state=?, reason='', result=?
                WHERE id=?""", (following, "completed" if following == "done" else "ready",
                                value if following == "done" else "", self.goal))
            if following == "done":
                from . import agent_memory
                agent_memory.commit(db, step.key, now())
            # Checkpoint the still-unused selection with the tool result.
            # A preceding model step already cleared its own override.
            if following == "summarize" and (self.route or self.effort) and not agent_discovery.exact(db, self.goal):
                routing(db, self.goal)
            current = db.execute("SELECT * FROM goals WHERE id=?", (self.goal,)).fetchone()
            return _completed(db, current) if following == "done" else _step(self.agent.identity, current)

    def advance(self, step, action, usage, observation):
        if step.kind == "tool":
            self.candidate = usage["tool"]
            following = self._save(step, observation, usage, "summarize")
            self.candidate = None
            return following
        # A route override authorizes one model step. In particular it must
        # not also select a paid or external destination for the tool output.
        self.route = self.effort = ""
        self.local_preference = False
        return self._save(step, action, usage, "tool")

    def finish(self, step, result, usage):
        return self._save(step, result, usage, "done")

    def pending(self, step):
        with self.agent.store() as db:
            return dict(state="ready", goal=self.goal, next=step.kind, request_id=step.key,
                        **route_notice(db, self.agent.actor, self.goal))


def run(agent, *, goal, route, effort, steps, selection=None, answer_note=None, assigned=None, after_release=None,
        preclaim="", local_preference=False):
    if local_preference and (not preclaim or route or selection is None):
        raise ValueError("Use the original local preference handoff.")
    if steps is not None and (type(steps) is not int or steps < 1):
        raise ValueError("Choose a positive number of steps.")
    lease = preclaim or uuid4().hex
    with agent.store(write=True) as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            return {"state": "paused", "reason": "Resume the agent to continue."}
        if goal:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            if not row:
                raise ValueError("No such personal objective.")
        else:
            from . import agent_memory
            moment=now()
            agent_memory.maintain(db,moment)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_initiative'").fetchone():
                from . import agent_assignment
                agent_assignment.recover_retired(db,agent,moment)
            row = next_goal(db,moment)
            if not row:
                return {"state": "idle", "reason": "Add a goal or inspect held work."}
        if row["state"] == "completed":
            return _completed(db, row)
        from . import agent_iterative
        if preclaim:
            if row["lease"]!=preclaim:
                if row["state"]=="route_check":
                    # A newer poll already held this unspent route. Report
                    # its current public hold without changing that decision.
                    return dict(state="held",goal=row["id"],reason=row["reason"],
                                request_id=_step(agent.identity,row).key)
                return dict(state="interrupted" if row["state"] in ("routing",agent_iterative.READY)
                            else row["state"],goal=row["id"])
            if row["deadline"]!=0:
                return dict(state="busy" if row["deadline"]>now() else "interrupted",goal=row["id"])
            # Consume only our unclaimed marker under this existing writer.
            # Keep the selected row for the initial selector below. Either
            # the same transaction adopts its token as a timed lease or an
            # early return releases it. Rollback leaves the original marker.
            db.execute("UPDATE goals SET lease='' WHERE id=? AND lease=? AND deadline=0",(row["id"],preclaim))
        iterative = agent_iterative.active(row)
        if steps is None:
            # Ordinary callers still default to one checkpoint. A standing
            # agent chooses whether to finish, advance or yield within its
            # already pinned cumulative allowance on this work poll.
            steps = 1
            if iterative and (saved:=agent_iterative.policy(db,row["id"])):
                config = json.loads(saved["config"])
                if "standing" in config:
                    steps = max(1,config["steps"]-row["step"])
        if iterative and (route or effort or answer_note or assigned):
            return dict(state="held", goal=row["id"], reason="Use the iterative goal's originally approved route and allowance.")
        if iterative and row["state"] in ("help", "failed"):
            return dict(state=row["state"], goal=row["id"], reason=row["reason"])
        if row["deadline"] > now():
            if not row["lease"]:
                return dict(state="ready",goal=row["id"],reason=row["reason"],retry_at=row["deadline"])
            return {"state": "busy", "goal": row["id"], "reason": "This step is already claimed."}
        from . import agent_relay
        if agent_relay.waiting(db, row):
            return dict(state="help", goal=row["id"], reason=row["reason"])
        if row["state"] == "help" and (prior := settled_decision(row, latest_decision(db, row["id"]))):
            return prior
        # A queued automatic choice is never a named override of a newer hold.
        if selection is not None and not selection(db, row):
            return {"state": row["state"], "goal": row["id"]}
        retry = decision_retry(db, row)
        if not iterative and (initial_plan(db, row) or retry):
            # A named regular run must not make a second request under the
            # ordinary step ID while a decision awaits recovery. Older
            # workers could mark the goal as needing help after a switch.
            key = decision_key(agent.identity, row["id"], row["step"])
            prior = agent_inference.receipt(db, agent.actor, key)
            if prior and prior["state"] == "unknown":
                return dict(state="unknown", goal=row["id"], request_id=key,
                            reason="Reconcile the original decision before continuing.")
            # A completed model turn can still fail validation before a
            # checkpoint exists. Only new input or a replan can replace it.
            if prior and prior["state"] == "completed" and row["state"] == "help":
                return dict(state="help", goal=row["id"], request_id=key, reason=row["reason"],
                            receipt=decision_usage(prior))
            # A failed decision is not approval to run a tool on the original input.
            if (prior and prior["state"] == "failed" and row["phase"] != "answer"
                    and not agent_inference.receipt(db, agent.actor, _step(agent.identity, row).key)):
                return dict(state="failed", goal=row["id"], request_id=key,
                            reason="Retry the decision or replan with a chosen input.")
            # A local answer can finish the named goal using its brief after
            # revocation. Never execute the stale proposal, repeat a charge,
            # or block recovery of an already recorded ordinary attempt.
            revoked = prior and not db.execute("SELECT 1 FROM agent_model_grants WHERE actor=? AND route=?",
                                               (agent.actor, prior["route"])).fetchone()
            local = (revoked and goal and route in agent_models.LOCAL and row["phase"] == "answer"
                     and row["brief"].strip() and prior["state"] == "completed" and prior["cost_micros"] is not None)
            pending = (row["state"] in ("deciding", "decision_retry") or (retry and not prior and not route)
                       or (row["state"] in ("unknown", "held") or retry or revoked) and prior and prior["proposal"])
            if pending and not local and not agent_inference.receipt(db, agent.actor, _step(agent.identity, row).key):
                return dict(state="held", goal=row["id"], request_id=key,
                            reason="Recover the personal decision with the original options first.")
        if (row["state"] in ("routing", "route_check") and (not goal or not route)
                and not (local_preference and row["state"] == "routing")):
            key = _step(agent.identity, row).key
            if not agent_inference.receipt(db, agent.actor, key):
                return require_route(db, row["id"], key)
        # A tool or learning step can precede this run's first model call.
        # Never carry a selection beyond the requested step limit.
        if steps == 1 and row["phase"] in ("learn", "tool"):
            route = effort = ""
            local_preference = False
        if (route or effort) and row["state"] != "routing":
            routing(db, row["id"])
        resume_tool = row["phase"] == "tool" and agent_relay.recovering(db, row["id"])
        if iterative and not agent_iterative.arm_claim(db, row["id"], lease):
            key = _step(agent.identity,row).key
            receipt = agent_inference.receipt(db,agent.actor,key)
            if receipt and receipt["state"]=="unknown":
                return dict(state="unknown", goal=row["id"], request_id=key,
                            reason="Reconcile the original model receipt before continuing.")
            db.execute("UPDATE goals SET state='held',reason=? WHERE id=?",
                       ("The original loop approval is unavailable.",row["id"]))
            return dict(state="held", goal=row["id"], reason="The original loop approval is unavailable.")
        db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?", (lease, now() + 300, row["id"]))
    driver = (agent_iterative.Iterative if iterative else Personal)(
        agent, row, lease, route, effort, selection, answer_note, assigned, local_preference=local_preference)
    turn = Turn(_step(agent.identity, row))
    try:
        if resume_tool:
            # A cold worker starts directly at observe, with no plan in memory.
            with agent.store() as db:
                driver._current(db, turn.step)
        if row["phase"] == "learn":
            from . import agent_wasm
            from .agent_practice import learn
            # An operator naming this held goal after installing the local
            # runner can retry only its original unavailable artifact receipt.
            retry_unavailable=bool(goal and selection is None and row["state"]=="help"
                                   and row["reason"]==agent_wasm.UNAVAILABLE)
            with agent.store(write=True) as db, agent_inference.tool_costs(db, agent.actor, driver.goal):
                active = driver._current(db, turn.step)
                try:
                    method = learn(db, agent.actor, active, driver.objective, turn.key, now(),
                                   retry_unavailable=retry_unavailable)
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
            # Do not silently replace an unspent explicit route after an outage.
            state = wait.state
            if wait.details.pop("catalog_offline", False):
                if driver.plan_grant:
                    db.execute("""CREATE TABLE IF NOT EXISTS goal_plan_checks(
                        goal TEXT PRIMARY KEY REFERENCES goals(id), step INTEGER, tool TEXT,
                        route TEXT, effort TEXT, generation TEXT)""")
                    db.execute("""INSERT OR REPLACE INTO goal_plan_checks
                        SELECT id,step,?,?,?,? FROM goals WHERE lease=? AND phase='plan'""",
                        (encode(driver.candidate), *driver.plan_grant, lease))
                    state = "route_check"
                elif (driver.route or driver.effort) and (
                        not driver.candidate or not agent_discovery.exact(db, driver.goal)):
                    state = "route_check"
            retry_at=wait.details.pop("retry_at",0)
            if iterative and state=="ready" and type(retry_at) is int and retry_at>now():
                # A bounded delayed observation of an exact idempotent operation.
                # Release its lease while the existing ready selector respects
                # the not-before time; unrelated work can continue.
                released=db.execute("UPDATE goals SET state=?,reason=?,lease='',deadline=? WHERE lease=?",
                                    (agent_iterative.READY,wait.reason,retry_at,lease)).rowcount
                if released and after_release:
                    after_release(db)
                wait.details["retry_at"]=retry_at
            else:
                db.execute("UPDATE goals SET state=?,reason=? WHERE lease=?",
                           (agent_iterative.READY if iterative and state == "ready" else state, wait.reason, lease))
            if wait.state == "failed" and "tool_receipt" not in wait.details:
                wait.details.update(route_notice(db, agent.actor, row["id"]))
            if wait.state in ("help", "failed") and (options := agent_discovery.questions(db, agent, row["id"])):
                wait.details["contacts"] = {peer: role for peer, (_, role, _) in options.items()}
        return dict(state=wait.state, goal=row["id"], reason=wait.reason, request_id=turn.key, **wait.details)
    finally:
        with agent.store(write=True) as db:
            released=db.execute("UPDATE goals SET lease='',deadline=0 WHERE lease=?",(lease,)).rowcount
            if released and after_release:
                # A caller's local retirement fence must commit with lease
                # release, even if this process dies before returning to it.
                after_release(db)
