"""One opt-in local strategy for repeatable, exact-answer work.

A volunteer sees the public question, their own examples, granted resources and
the roles of willing peers. They never receive the judge's answer or test set.
"""
from dataclasses import dataclass, field

from . import agent_discovery, agent_inference, agent_local, agent_models, agent_tools, org_expenses
from .agent_connector import Unavailable
from .agent_mission import Offer
from .agent_store import identifier


@dataclass(frozen=True)
class Volunteer:
    agent: object
    calls: int
    examples: dict = field(default_factory=dict)

    def __post_init__(self):
        if type(self.calls) is not int or self.calls < 1:
            raise ValueError("Give each volunteer a positive call limit.")

    @property
    def member(self):
        return self.agent._binding.actor

    def _routes(self, db, objective, task):
        # This strategy buys no provider access. Its entire capability set is
        # the slot's currently enabled local rankers with the same payer.
        goal = org_expenses.objective_id(objective)
        options = dict(objective=goal, task=task, context="private", input_bound=64000,
                       now=agent_local.now(), allow_external=False)
        choose = agent_inference.choose
        first = choose(db, self.agent.actor, **options)
        if not first["available"]:
            return []
        stats = {(row["route"], row["effort"]): row
                 for row in agent_inference.measurements(db, self.agent.actor, goal)
                 if row["task"] == task}
        routes = []
        for route in agent_models.LOCAL:
            choice = choose(db, self.agent.actor, route=route, effort=first["effort"], **options)
            if not choice["available"] or choice["payer"] != first["payer"]:
                continue
            measured = stats.get((route, first["effort"]), {})
            passed, checked = measured.get("passed", 0), measured.get("checked", 0)
            # A single unconfirmed answer is not a win. Neutral prior, then
            # the agent's own preference to break a tie.
            score = (passed + 1) / (checked + 2)
            routes.append((score, route == first["route"], route, first["effort"], passed, checked))
        return sorted(routes, reverse=True)

    def volunteer(self, *, objective, case, need, jobs, teachers, brief="", selection=None, practiced_by=()):
        member = self.member
        mine = [r for r in jobs if r["member"] == member]
        attempts = [r for r in mine if r["need"] == need]
        # An unstarted withdrawal has a measured peak of zero, but no call
        # receipt. An unresolved reservation still retains its original peak.
        if (any(r["state"] == "withdrawn" for r in attempts)
                or sum(r.get("calls", r.get("measured_peak", r["peak"])) for r in mine) >= self.calls):
            return
        agent = self.agent
        with agent.store() as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                return
            local = [card for card in agent_tools.discover(db, agent.actor, "") if card["author"] == agent.actor]
        try:
            shared = agent._studio.methods(agent._binding) if agent._binding.can_use_methods else []
        except Unavailable:
            # A contributor can offer a new implementation without permission
            # to read or execute anyone else's. Still require the original link.
            if agent._studio.session(agent.identity) != agent._binding:
                raise
            shared = []
        words = set(objective.casefold().split())
        matches = agent_discovery.rank(local + shared, dict(phase="plan", tool="auto",
                                                           objective=objective, brief=brief), scope=selection)
        found = matches and (len(matches) == 1 or matches[0][0] != matches[1][0])
        tried = {row["method"] for row in attempts}
        # Check this volunteer's own demonstrations first. Practice itself
        # tries compatible implementations before spending on synthesis.
        can_practice = case in self.examples and not any(k.startswith("practice:") for k in tried)
        if not found and not can_practice:
            roles = agent.contacts()
            peers = teachers.intersection(roles) - {member}
            if peers:
                peer = max(sorted(peers), key=lambda k: len(words.intersection(roles[k].casefold().split())))
                method = identifier("ask:" + peer)
                if not any(j["method"] == method for j in mine):
                    return Offer(member, need, method, 0, "Ask a qualified contact before spending a call.")
                # Let the volunteer answer before duplicating their work.
                return
            # One request covers the assignment. Wait only for its own need
            # and others where that same contact furnished a checked method.
            if any(j["method"].startswith("ask:") and (
                    j.get("trace", {}).get("peer") in practiced_by or
                    j["need"] == need and not agent._binding.can_use_methods) for j in mine):
                return
        action = "practice" if can_practice else "apply" if found else "answer"
        with agent.store() as db:
            routes = self._routes(db, objective, "answer" if action == "answer" else "plan")
        for _, _, route, effort, passed, checked in routes:
            method = f"{action}:{effort}:{route}"
            if method not in tried:
                return Offer(member, need, method, 1,
                             f"{action} · {passed}/{checked} eligible checks for this worker at {effort} effort.",
                             fallback=not (can_practice or found))
