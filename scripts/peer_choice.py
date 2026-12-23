"""Measure voluntary personal model decisions on matched, independently compiled builds.

Use with a running local llama.cpp server and a disposable Studio test database.
Model responses are never scripted. Only initial membership is simulated.
"""
import argparse
import json
import os
import time

from scripts.peer_build import _review, _sample, _verify, _cost, _hosted, _reconcile, TOPIC
from studio import agent_inference, agent_peers, agent_peer_work as work
from tests.peer_workspace import peer_workspace


GOAL = ("Produce a reusable build diagnostic for missing packages to help other developers get "
        "their first successful build. Identify the exact package without -release.h.")
LIMITS = dict(calls=8, batches=6)


def _arm(team, assignments, *, share, reviews=None):
    """Tick all participants alike, ending when everyone stops or reaches the same idle state."""
    start = time.perf_counter_ns()
    for i, (operation, cases, examples, checks) in assignments.items():
        work.approve(team.reopen(i), operation=operation, objective=team.goal, topic=TOPIC,
                     cases=cases, checks=checks, examples=examples, share=share, choose=True,
                     transport=team.transport if share else None, **LIMITS)
    states = {}
    elapsed = {i: 0 for i in assignments}
    polls = {i: 0 for i in assignments}
    for _ in range(40):
        for i in assignments:
            if states.get(i) in ("completed", "held", "unknown"):
                continue
            began = time.perf_counter_ns()
            peers = {"worker": team.transport} if share else None
            states[i] = team.fleet(i).tick(["worker"], peers=peers)["worker"]
            polls[i] += 1
            elapsed[i] += time.perf_counter_ns() - began
            if reviews is not None and states[i] == "completed":
                # This isolated exercise simulates reviewers. Personal workers never sign for them.
                posted = work.report(team.reopen(i), assignments[i][0])["posted"]
                if posted:
                    reviews.append(_review(team, posted))
            if states[i] not in ("ready", "waiting", "held", "completed", "unknown"):
                raise RuntimeError(f"Unexpected worker state {states[i]}.")
        if "ready" not in states.values():
            break
    else:
        raise RuntimeError("Personal workers did not settle within the poll limit.")
    duration = time.perf_counter_ns() - start
    reports = {}
    for i, (operation, cases, _, _) in assignments.items():
        report = work.report(team.reopen(i), operation)
        attempts = report["attempts"]
        totals = _cost(attempts)
        if (totals["model_calls"] > LIMITS["calls"] or totals["tool_calls"] > LIMITS["batches"]
                or totals["model_calls"] != report["model_calls"] or totals["tool_calls"] != report["tool_calls"]):
            raise RuntimeError("Incorrect attempt accounting.")
        outcomes = _verify(cases, report["answers"])
        if sum(outcomes) != report["passed"]:
            raise RuntimeError("An accepted answer failed independent compilation.")
        reports[i] = dict(**totals, compiled=outcomes, polls=polls[i], worker_ns=elapsed[i],
                          state=states[i], actions=[a.get("choice", a["kind"]) for a in attempts],
                          attempts=attempts)
        if states[i] == "waiting":
            work.stop(team.reopen(i), operation)
    return reports, duration


def run(model, port, *, postgres=True):
    route = "llama:" + model
    reader = [_sample(), _sample(compound=True)]
    author = [_sample(compound=True)]
    examples = [_sample(), _sample(compound=True)]
    checks = [_sample(), _sample(compound=True)]
    if len({c["output"] for c in reader + author + examples + checks}) != 7:
        raise RuntimeError("Generated cases overlapped.")
    with peer_workspace(postgres=postgres, goal=GOAL) as team:
        before = _hosted(team)
        for i, agent in enumerate(team.agents):
            with agent.store(write=True) as db:
                agent_inference.grant(db, agent.actor, route=route, private=True, port=port,
                                      calls=LIMITS["calls"] * (1 + i))
            agent.prefer(route)
        solo, solo_ns = _arm(team, {1: ("solo", reader, None, checks)}, share=False)
        reviews = []
        joint, joint_ns = _arm(team, {0: ("shared", author, examples, None),
                                     1: ("shared", reader, None, checks)}, share=True, reviews=reviews)
        board = agent_peers.Client(team.reopen(1), team.transport).sync()["records"]
        records = [{k: row[k] for k in ("id", "kind", "checks", "uses", "result", "recommended")}
                   for row in reversed(board)]
        local = solo[1].pop("attempts")
        creation = joint[0].pop("attempts")
        adoption = joint[1].pop("attempts")
        _reconcile(team, 0, creation)
        _reconcile(team, 1, local + adoption)
        if before != _hosted(team):
            raise RuntimeError("A hosted turn ran after placement.")
    lifecycle = {name: _cost([a for a in creation + adoption if a["kind"] == name])
                 for name in ("create", "own", "check", "reuse")}
    return dict(model=route, storage="postgres" if postgres else "offline-blocks", limits=LIMITS,
                hosted_calls_after_placement=0, solo=solo[1], solo_ns=solo_ns, creator=joint[0],
                reader=joint[1], together=_cost(creation + adoption), together_ns=joint_ns,
                stages=lifecycle, reviews=reviews, evidence=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Alias served locally by llama.cpp")
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--offline", action="store_true", help="Use the encrypted block fixture")
    args = parser.parse_args()
    if not args.offline and not os.environ.get("STUDIO_TEST_PG_URL"):
        parser.error("Supply a disposable STUDIO_TEST_PG_URL or use --offline")
    print(json.dumps(run(args.model, args.port, postgres=not args.offline), sort_keys=True))
