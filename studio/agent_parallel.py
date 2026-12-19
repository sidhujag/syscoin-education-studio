"""A personal worker can overlap independent answers. The host only offers capacity."""
from dataclasses import dataclass

from . import agent_inference, agent_local, agent_store, org_expenses


@dataclass(frozen=True)
class Answer:
    agent: object
    goal: str
    stamp: str

    def current(self, db, row):
        # Discovery excludes any pending request. Only rechecking an existing
        # selection inside its lease can reuse that request's exact route.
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
    key = agent_local._step(agent.identity, row).key
    prior = agent_inference.receipt(db, agent.actor, key)
    if prior and not (recheck and row["lease"] and row["deadline"] > agent_local.now()
                      and prior["state"] == "unknown" and prior["dispatches"] == 1):
        return None
    prompt = agent_local._prompt(db, row)
    external = bool(db.execute("SELECT 1 FROM originated WHERE goal=?", (goal,)).fetchone())
    # Same bounded envelope as a plain answer with no tools or delegation.
    size = len(agent_inference._json([prompt, "", None]).encode()) + 512
    # The existing reservation already selected and funded the exact model.
    # Reranking would count our own pending attempt against this model.
    objective = org_expenses.objective_id(row["objective"])
    pinned = (dict(route=prior["route"], effort=prior["effort"]) if prior else dict(input_bound=size))
    route = agent_inference.choose(db, agent.actor, objective=objective, context=row["context"],
                                   allow_external=external, now=agent_local.now(), **pinned)
    if not route["available"] or (not route["external"] and not row["brief"].strip() and row["memories"] == "[]"):
        return None
    epoch = db.execute("SELECT epoch FROM person").fetchone()[0]
    grant = db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",
                       (agent.actor, route["route"])).fetchone()[0]
    # A change to the original preference or its anchor grant (which may
    # have been too costly) must still invalidate this selection.
    anchor = db.execute("""SELECT p.id,g.generation FROM agent_model_preferences p
            LEFT JOIN agent_model_grants g USING(actor,route)
            WHERE p.actor=? AND p.objective IN ('',?) AND p.undone=0
            ORDER BY p.objective!='' DESC,p.id DESC LIMIT 1""", (agent.actor, objective)).fetchone()
    stamp = agent_store.digest([epoch, tuple(anchor or ()), grant, route["effort"], row["context"], prompt])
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
        for row in db.execute("""SELECT * FROM goals WHERE state='ready' AND phase='answer'
                                 AND step=0 AND deadline<=? ORDER BY rowid""", (now,)):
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
            cap = min(cap, route["remaining_calls"], 1 if route["reserve_micros"] else capacity)
            if used >= cap:
                continue
            chosen.append(answer)
            planned[payer] = (used + 1, cap)
            if len(chosen) == capacity:
                break
        return chosen
