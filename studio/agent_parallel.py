"""A personal worker can overlap independent answers. The host only offers capacity."""
from dataclasses import dataclass

from . import agent_inference, agent_local, agent_store, client_expenses


@dataclass(frozen=True)
class Answer:
    agent: object
    goal: str
    stamp: str

    def current(self, db, row):
        # Discovery excludes any pending request. Only rechecking an existing
        # selection inside its lease can reuse that request's exact route.
        # The final connected check also applies to its one admitted alternate.
        choice = _offer(db, self.agent, row, recheck=True)
        return choice is not None and choice[0] == self

    def run(self):
        return agent_local.run(self.agent, goal=self.goal, steps=1, route="", effort="",
                               selection=self.current)["state"]


def _offer(db, agent, row, *, recheck=False):
    if row["state"] != "ready" or row["phase"] != "answer" or row["step"]:
        return None
    goal = row["id"]
    if agent_store._reservations(db) and db.execute(
            "SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone():
        return None
    # Recovery, including an uncertain decision, belongs to the ordinary poll.
    if agent_inference.receipt(db, agent.actor, agent_local.decision_key(agent.identity, goal)):
        return None
    now = agent_local.now()
    key = agent_local._step(agent.identity, row).key
    prior = agent_inference.receipt(db, agent.actor, key)
    if prior and not (recheck and row["lease"] and row["deadline"] > now
                      and prior["state"] == "unknown" and prior["dispatches"] in (1,2)):
        return None
    prompt = agent_local._prompt(db, row)
    external = bool(db.execute("SELECT 1 FROM originated WHERE goal=?", (goal,)).fetchone())
    objective = client_expenses.objective_id(row["objective"])
    options = dict(objective=objective, context=row["context"], allow_external=external, now=now,
                   local_only=agent_store.local_only(db, goal))
    if prior:
        # An alternate account must use the original funded model. Repricing
        # would count its own reservation against the remaining allowance.
        options.update(route=prior["route"], effort=prior["effort"])
    else:
        from . import agent_memory, agent_reflection
        # Mirror ordinary inference before ranking. The worker may need a
        # cheaper same-payer route once the reflection schema is included.
        offered, instructions, schema, functions, frame = prompt, "", None, (), None
        if external and row["context"] == "private" and agent_memory.settings(db):
            # The ordinary poll compacts first. A read-only preview of a
            # retiring reminder could otherwise pin the wrong model.
            if agent_memory.due(db, now):
                return None
            preview = agent_inference.choose(db, agent.actor, **options)
            if preview["available"] and preview["structured"]:
                offered, instructions, schema, frame = agent_reflection.augment(
                    db, now, prompt, instructions, schema, goal=goal, frame=None,
                    decision=None, preview=True, route=preview["route"])
                schema, functions = agent_inference._response_contract(schema, functions, frame, ordinary=True)
        options["input_bound"] = agent_inference._bound(offered, instructions, functions or schema, frame=frame)
    route = agent_inference.choose(db, agent.actor, **options)
    if not route["available"] or (not route["external"] and not row["brief"].strip() and row["memories"] == "[]"):
        return None
    epoch = db.execute("SELECT epoch FROM person").fetchone()[0]
    grant = db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",
                       (agent.actor, route["route"])).fetchone()[0]
    # A change to the original preference or its anchor grant (which may
    # have been too costly) must still invalidate this selection.
    anchor = agent_inference.preference_anchor(db, agent.actor, objective)
    stamp = agent_store.digest([epoch, tuple(anchor or ()), grant, route["route"], route["payer"],
                                route["effort"], row["context"], prompt])
    return Answer(agent, goal, stamp), route


def choose(agent, capacity):
    """Return an ordered set of affordable answers, or defer to a single normal poll."""
    if type(capacity) is not int or not 1 <= capacity <= 16:
        raise ValueError("Offer one to 16 worker lanes.")
    with agent.store() as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            return []
        now = agent_local.now()
        first = agent_store.next_goal(db, now)
        if not first or first["state"] != "ready" or first["phase"] != "answer" or first["step"]:
            return []
        chosen, planned = [], {}
        # Every eligible route is drawn from these grants in this read
        # transaction. Include dormant payers too; an unseen payer may
        # still have a later objective-specific choice.
        payers = {r[0] for r in db.execute(
            "SELECT DISTINCT payer FROM agent_model_grants WHERE actor=?", (agent.actor,))}
        free = agent_store._unreserved(db)
        for row in db.execute(f"""SELECT * FROM goals WHERE state='ready' AND phase='answer'
                                 AND step=0 AND deadline<=? {free} ORDER BY rowid""", (now,)):
            option = _offer(db, agent, row)
            if not option:
                if row["id"] == first["id"]:
                    return []
                continue
            answer, route = option
            # A paid reservation blocks further priced dispatch on its payer
            # until the receipt is known. Local routes can share a call limit.
            payer = route["payer"]
            used, cap = planned.get(payer, (0, capacity))
            cap = agent_inference.call_ceiling(cap, route["remaining_calls"],
                                               1 if route["reserve_micros"] else capacity)
            if used >= cap:
                continue
            chosen.append(answer)
            planned[payer] = (used + 1, cap)
            # The planned cap is monotone: later choices for this payer
            # can only reduce it. Once every possible payer is saturated
            # there is no additional lane to discover in the queue.
            if used + 1 >= cap:
                payers.discard(payer)
            if len(chosen) == capacity or not payers:
                break
        return chosen
