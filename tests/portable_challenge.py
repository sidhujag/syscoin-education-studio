"""Supervised, exact-answer objectives for consenting personal workers.

The trusted host holds the grading inputs. The coordinator sees commitments,
offers and receipts. A worker receives only its own public assignment and the
examples its operator has offered to use and distribute with generated tools.
"""
from dataclasses import asdict, dataclass
import json
import sqlite3

from studio import agent_inference, agent_local, agent_models, agent_outcomes, agent_practice, agent_relay, agent_tools, org_expenses, org_portable_tools
from studio.agent_connector import Unavailable
from tests import portable_review as agent_review
from studio.agent_mission import Mission
from studio.agent_store import digest, identifier, text


@dataclass(frozen=True)
class Problem:
    brief: str
    expected: str
    holdouts: list
    selection: dict | None = None


def _terms(people, problems, witness):
    signed = {}
    for member, person in people.items():
        agent = person.agent
        if not agent._studio or agent._binding.actor != member:
            raise Unavailable("Attach the intended personal worker to Studio.")
        signed[member] = [agent.identity, agent._binding.workspace, agent._binding.revision,
                          person.calls, digest(person.examples)]
    if len({s[1] for s in signed.values()}) != 1:
        raise ValueError("All volunteers must be in the same workspace.")
    return digest([signed, {k: {s: n for s, n in asdict(v).items() if n is not None} for k, v in problems.items()},
                   identifier(witness.version) if witness else None])


def _delivery(agent, goal):
    """Only this attempt. Never count tools or interpretations as extra model calls."""
    with agent.store() as db:
        state, answer = db.execute("SELECT state,result FROM goals WHERE id=?", (goal,)).fetchone()
        attempts = agent_inference.deliveries(db, agent.actor, goal)
        # This immutable trace records a personal comparison, never the
        # coordinator decision that will later be made from the trace.
        for attempt in attempts:
            attempt.pop("shared_award", None)
            attempt.pop("eligible", None)
        calls = [dict(r) for r in db.execute("""SELECT r.route,r.effort,r.state,r.elapsed_ms,
                    r.usage_ref,r.inputs,r.outputs,r.cost FROM agent_model_runs r JOIN agent_model_steps s
                    USING(actor,usage_ref) WHERE r.actor=? AND s.goal=? ORDER BY r.rowid""",
                    (agent.actor, goal))]
        steps = {phase: (json.loads(value), json.loads(receipt)) for phase, value, receipt in db.execute(
                 "SELECT phase,value,receipt FROM checkpoints WHERE goal=? ORDER BY step", (goal,))}
        tool = steps.get("tool", (None, {}))[1]
        learned = steps.get("learn", (None,))[0]
    return dict(goal=goal, state=state, answer=answer, attempts=attempts, calls=calls, tool=tool,
                learned=learned, steps=list(steps))


def _deliver(person, other, request, assigned, parent=""):
    """A committed relay write and an inbox read are separate receipts."""
    person._sync(request, assigned=assigned)
    if not any(r["operation"] == request and r["state"] in ("delivered", "received", "answered")
               for r in person.outbox()):
        raise Unavailable("Check the sender's original delivery receipt.")
    other.sync(only=request)
    if not any(r["operation"] == request and r["parent"] == parent
               and r["sender"] == person._binding.actor for r in other.inbox()):
        raise Unavailable("Check the original peer delivery.")


def _asked(person, other, operation, assigned):
    """Select and transfer only the request. A private log is never the question."""
    request = agent_relay.queue(person, other._binding.actor, "Can you share a checked method for our assignment?",
                                kind="question", operation=operation, reserved=True)
    _deliver(person, other, request, assigned)
    return dict(request=request, peer=other._binding.actor, calls=[])


class Challenge:
    """One call to tick advances at most one personal worker step or one contact.

    Reopening needs the original terms. The operation ID, evaluation commitment
    and active reservation survive worker restarts. No model receives the key.
    """
    def __init__(self, coordinator, key, *, objective, problems, volunteers, limit, witness=None):
        self.board = Mission(coordinator, key)
        if not volunteers or any(not p.agent._studio for p in volunteers):
            raise Unavailable("Connect participating workers to the same Studio.")
        self.people = {p.member: p for p in volunteers}
        if (len(self.people) != len(volunteers) or len({p.agent.identity for p in volunteers}) != len(volunteers)
                or any(coordinator.identity == p.agent.identity
                or coordinator.actor in (p.agent.actor, p.member) for p in volunteers)):
            raise ValueError("The coordinator and each volunteer need separate identities.")
        self.objective = text(objective, 2000)
        self.problems = problems
        self.tasks = {}
        self.witness = witness
        self.commitment = _terms(self.people, problems, witness)
        training, blind, targets = set(), set(), set()
        for person in self.people.values():
            if set(person.examples) - problems.keys():
                raise ValueError("Choose examples only for a registered problem.")
            for examples in person.examples.values():
                agent_practice.assignment(examples, None)
                training.update(row["input"].strip() for row in examples)
        for case, problem in problems.items():
            text(problem.brief, 59000)
            text(problem.expected, 64000)
            targets.update(line.strip() for line in problem.brief.splitlines())
            targets.add(problem.brief.strip())
            if problem.holdouts or any(case in p.examples for p in self.people.values()):
                agent_tools._tests(problem.holdouts, dict(input="string", output="string"), minimum=2)
                for row in problem.holdouts:
                    if row["input"].strip() in blind:
                        raise ValueError("Each independent review requires fresh examples.")
                    blind.add(row["input"].strip())
            for member, person in self.people.items():
                need = identifier(f"{identifier(case)}:{identifier(member)}")
                if need in self.tasks:
                    raise ValueError("Give each assignment its own key.")
                self.tasks[need] = (case, member)
        if training.intersection(blind) or targets.intersection(training | blind):
            raise ValueError("Keep demonstration, holdout and target inputs separate.")
        self.board.start(self.objective, goals=self.tasks, limit=limit,
                         participants={m: [k for k, (_, who) in self.tasks.items() if m == who]
                                       for m in self.people},
                         reviewers={coordinator.actor: list(self.tasks)}, commitment=self.commitment)

    def _offers(self, plan):
        # Ask only members offering practice now, not someone who merely
        # has examples but is out of allowance or unable to work.
        offers = []
        for need in plan["missing"]:
            case, member = self.tasks[need]
            if case not in self.people[member].examples:
                continue
            offer = self.people[member].volunteer(objective=self.objective, case=case,
                brief=self.problems[case].brief, selection=self.problems[case].selection,
                need=need, jobs=plan["jobs"], teachers=set())
            if offer:
                offers.append(offer)
        for need in plan["missing"]:
            case, member = self.tasks[need]
            if case in self.people[member].examples:
                continue
            teachers = {o.member for o in offers if o.method.startswith("practice:")
                        and self.tasks[o.need][0] == case}
            practiced_by = {job["member"] for job in plan["jobs"] if self.tasks[job["need"]][0] == case
                            and job["state"] == "verified" and job["method"].startswith("practice:")}
            offer = self.people[member].volunteer(objective=self.objective, case=case,
                brief=self.problems[case].brief, selection=self.problems[case].selection,
                need=need, jobs=plan["jobs"], teachers=teachers, practiced_by=practiced_by)
            if offer:
                offers.append(offer)
        return offers

    def _respond(self, member, case, jobs, assigned, review=None):
        author = self.people[member].agent
        for job in jobs:
            trace = job.get("trace", {})
            if trace.get("peer") != member or self.tasks[job["need"]][0] != case:
                continue

            recipient = self.people[job["member"]].agent
            if review and not recipient._binding.can_use_methods:
                continue

            def requested(workspace=None, *, prior=job["operation"]):
                if not assigned(workspace, prior=prior):
                    return False
                if workspace is not None and review:
                    recipient._studio._check_method_access(workspace, recipient._binding)
                    if not org_portable_tools._active(workspace, review["tool"], review["version"], author._studio._now()):
                        raise Unavailable("The reviewed method is no longer available.")
                return True

            if not requested():
                continue
            request = trace["request"]
            if not any(r["operation"] == request for r in author.inbox()):
                raise Unavailable("The approved question is no longer available.")
            try:
                # The relay checks the original reply checksum on replay.
                # Never send a different draft already queued by this person.
                body = ("A reviewed method is available for our assignment." if review
                        else "I have no new reviewed method to share for this assignment.")
                answer = agent_relay.queue(author, "", body, kind="reply", parent=request, reserved=True)
            except ValueError:
                raise Unavailable("A separate answer owns the original question.") from None
            _deliver(author, recipient, answer, requested, request)

    def _step(self, job, jobs):
        case, member = self.tasks[job["need"]]
        person = self.people[member]
        agent, problem = person.agent, self.problems[case]
        operation = job["operation"]
        method, _, choice = job["method"].partition(":")
        goal = job.get("goal")

        def assigned(workspace=None, *, prior=None):
            # The host supplies the locked workspace when committing an effect.
            if workspace is not None and org_expenses.current(workspace) != org_expenses.objective_id(self.objective):
                raise Unavailable("The assignment objective changed.")
            plan = self.board.inspect()
            active = plan["active"]
            if not active or active["operation"] != operation or active.get("goal") != goal:
                raise Unavailable("The assignment is no longer current.")
            return ("withdrawal" not in active
                    and (prior is None or "withdrawal" not in Mission._find(plan, prior)))

        if not goal and not assigned():
            return dict(state="held", operation=operation, reason="The assignment was withdrawn.")
        if method == "ask":
            peer = self.people[choice].agent
            if choice not in agent.contacts():
                raise Unavailable("The chosen contact is no longer eligible.")
            return _asked(agent, peer, operation, assigned), "inconclusive", "A peer received a request for a method."

        effort, route = choice.split(":", 1)
        if not goal:
            goal = agent.goal(self.objective, text=problem.brief, operation=operation,
                selection=problem.selection if method != "answer" else None,
                examples=person.examples.get(case) if method == "practice" else None,
                tool="auto" if method == "apply" else "", exact=method != "answer",
                shared=method == "apply", contacts={}, require_route=True, evaluation=dict(check_id=operation,
                        expected=problem.expected, reviewer=self.board.coordinator.actor))
            if not self.board.bind_goal(operation, goal):
                raise Unavailable("Recover the original worker's assignment first.")
        recover = False
        with agent.store() as db:
            original = db.execute("SELECT id,state,phase,step FROM goals WHERE id=?", (goal,)).fetchone()
            if not original:
                raise Unavailable("The restored slot lacks the original assignment.")
            state, phase = original["state"], original["phase"]
            if (state != "completed" and not db.execute(
                    "SELECT 1 FROM originated WHERE goal=?", (goal,)).fetchone()):
                raise Unavailable("Reconcile the outstanding work on its original device.")
            if state == "unknown" and method == phase == "answer" and route in agent_models.LOCAL:
                receipt = agent_inference.receipt(db, agent.actor, agent_local._step(agent.identity, original).key)
                recover = bool(receipt and receipt["state"] in ("completed", "failed")
                               and (receipt["route"], receipt["effort"]) == (route, effort))
        if recover or state in ("ready", "routing", "route_check") or (state == "held" and phase == "tool"):
            if not assigned():
                return dict(state="held", operation=operation, goal=goal, reason="The assignment was withdrawn.")

            def selected(db, row):
                # Settle only the original known local receipt. If a sibling
                # already advanced it, do not run its successor in this poll.
                if recover and (
                        (row["state"], row["phase"], row["step"]) != ("unknown", phase, original["step"])
                        or agent_inference.receipt(db, agent.actor, agent_local._step(agent.identity, row).key) != receipt):
                    return False
                return assigned()

            # Keep the route fence through practice and the first inference.
            # A lost shared tool response reuses its exact operation key.
            state = agent_local.run(agent, goal=goal, steps=2 if phase == "learn" else 1,
                                    route=route, effort=effort,
                                    assigned=assigned,
                                    selection=selected if recover or method in ("apply", "answer") else None)["state"]
        if state not in ("completed", "failed", "help"):
            return dict(state=state, operation=operation, goal=goal)
        def stopped():
            return _delivery(agent, goal), "inconclusive", "The assignment was withdrawn."

        if not assigned():
            return stopped()
        review = None
        learned = None
        if method == "practice":
            with agent.store() as db:
                row = db.execute("SELECT value FROM checkpoints WHERE goal=? AND phase='learn'", (goal,)).fetchone()
                if row:
                    learned = json.loads(row[0])
        if learned and learned["decision"] == "author":
            review = agent_review.inspect_candidate(agent, {k: p.agent for k, p in self.people.items()},
                      learned, objective=org_expenses.objective_id(self.objective), cases=problem.holdouts,
                      goal=goal, demonstrations=digest(person.examples[case]), assigned=assigned)
            if not assigned():
                return stopped()
            if "awaiting" in review:
                return dict(state="review", operation=operation, **review)
            if not review["passed"]:
                # Don't supersede the working personal method either. Repeating
                # the finalization after a crash never rolls back its successor.
                with agent.store(write=True) as db:
                    if db.execute("SELECT 1 FROM agent_tools WHERE id=? AND author=? AND personal=?",
                                  (learned["id"], agent.actor, learned["version"])).fetchone():
                        agent_tools.rollback(db, agent.actor, learned["id"], learned["version"],
                                             reason="The shared candidate was rejected.", now=agent_local.now())
                self._respond(member, case, jobs, assigned)
                return dict(_delivery(agent, goal), review=review), "rejected", "The independent reviewer rejected the candidate."
        if method == "practice":
            self._respond(member, case, jobs, assigned, review)
        # Read the personal comparison after the handoff on every path, including
        # recovery. Publication and a current personal result are separate facts.
        trace = _delivery(agent, goal)
        if review:
            trace["review"] = review
        matched = (trace["state"] == "completed" and trace["answer"].strip() == problem.expected.strip()
                   and any(x["passed"] for x in trace["attempts"]))
        if matched and self.witness:
            if not assigned():
                return stopped()
            # The adapter owns its test and must replay the same attempt safely.
            proof = self.witness.verify(case, trace["answer"], operation=operation)
            trace["witness"] = dict(version=self.witness.version, proof=digest(proof))
            if proof.get("passed") is not True:
                return trace, "rejected", "Independent verification failed."
        return (trace, "verified", "Exact match on the unseen input.") if matched else (
                trace, "rejected", "No independently verified answer.")

    def tick(self):
        try:
            return self._advance()
        except (Unavailable, OSError, sqlite3.OperationalError):
            return dict(state="held", reason="Recheck the original connection and outstanding receipts.")

    def _reconcile(self, job):
        """A lost board acknowledgement must neither buy another call nor publish a provisional win."""
        goal = job.get("trace", {}).get("goal")
        if not goal or goal != job.get("goal"):
            return
        agent = self.people[job["member"]].agent
        operation = job["operation"]
        with agent.store() as db:
            recorded, _ = agent_outcomes.award(db, agent.actor, goal, operation)
        if recorded in (job["state"], "withdrawn"):
            return
        if job["state"] == "withdrawn":
            agent.withdraw_evaluation(operation)
        with agent.store(write=True) as db:
            agent_outcomes.record_award(db, agent.actor, job)

    def _advance(self):
        plan = self.board.inspect()
        with self.board.coordinator.store() as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                return dict(state="paused")
        if (plan["objective"] != self.objective or plan["commitment"] != self.commitment
                or self.commitment != _terms(self.people, self.problems, self.witness)):
            raise ValueError("The objective inputs, bindings or limits changed.")
        # The board commits first. Reconcile decisions missed between the
        # two private stores before selecting another model or returning.
        for past in plan["jobs"]:
            self._reconcile(past)
        if not plan["missing"]:
            return dict(state="completed")
        job = plan["active"]
        if not job:
            offers = self._offers(plan)
            try:
                job = self.board.select(offers, version=plan["version"])
            except ValueError:
                if self.board.inspect()["version"] != plan["version"]:
                    return dict(state="busy")
                raise
        if not job:
            held = dict(state="held", missing=plan["missing"], available=plan["available"])
            if any(p["need"] in plan["missing"] and p["method"].startswith("ask:")
                   and not self.people[p["member"]].agent._binding.can_use_methods for p in plan["jobs"]):
                held["reason"] = "A requester needs permission to read and use shared methods."
            return held
        if job["state"] == "reserved" and not self.board.begin(job["operation"]):
            return dict(state="busy")
        with self.people[job["member"]].agent.store() as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                return dict(state="paused")
        result = self._step(job, plan["jobs"])
        if isinstance(result, dict):
            return result
        trace, outcome, note = result
        trace["operation"] = job["operation"]
        if len(trace.get("answer", "").encode()) > 8000:
            # Keep the exact delivery in the assigned worker's durable goal.
            trace["answer_digest"] = digest(trace.pop("answer"))
        calls = trace["calls"]
        known = all(c["cost"] is not None for c in calls)
        complete = (known and not trace.get("tool") and not trace.get("learned")
                    and not any(a["missing_prices"] for a in trace.get("attempts", ())))
        cost = sum(c["cost"] for c in calls) if complete else None
        finished = self.board.finish(job["operation"], reviewer=self.board.coordinator.actor,
                                     outcome=outcome, evidence=digest(trace), trace=trace, note=note,
                                     calls=len(calls), peak=len(calls), cost_micros=cost,
                                     elapsed_ms=sum(c["elapsed_ms"] or 0 for c in calls))
        self._reconcile(finished)
        return finished

    def withdraw(self, operation, reason):
        """Revoke support from the board and the personal route evidence. Preserve every charge."""
        jobs = {r["operation"]: r for r in self.board.inspect()["jobs"]}
        if operation not in jobs or "trace" not in jobs[operation]:
            raise ValueError("Choose a measured attempt.")
        affected = self.board.withdraw(operation, reason)
        for key in affected:
            self._reconcile(dict(jobs[key], state="withdrawn"))
        return affected
