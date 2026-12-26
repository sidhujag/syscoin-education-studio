"""Matched, read-only build exercise with two independently stored workers.

Run python -m scripts.peer_build with STUDIO_TEST_PG_URL set to a disposable
loopback server, or add --offline to use the in-memory block adapter. Requires
the tools extra, GNU make and cc. Formation and management decisions are simulated.
"""
import argparse
import json
import os
from time import perf_counter_ns

from scripts.autonomous_build import _build, _sample
from studio import agent_peer_work as work, agent_peers, client_expenses
from tests import peer_reviews
from tests.peer_workspace import peer_workspace


TOPIC = "Missing build package"
LIMITS = dict(calls=4, batches=6)


def _cost(attempts):
    prices = [a["cost_micros"] for a in attempts if a["cost_micros"] is not None]
    unknown = sum(a["calls"] for a in attempts if a["cost_micros"] is None)
    return dict(model_calls=sum(a["kind"] == "model" for a in attempts),
                tool_calls=sum(a["calls"] for a in attempts if a["kind"] != "model"),
                executions=sum(a.get("executions", 0) for a in attempts),
                receipt_ns=sum(a["elapsed_ns"] for a in attempts),
                reported_micros=sum(prices) if prices else None,
                unpriced_calls=unknown, cost_micros=None if unknown else sum(prices))


def _verify(cases, answers):
    # A missing answer supplies no header. Do not use a label as a fallback.
    return [_build(case["output"], "release", answers.get(str(i), ""))["passed"]
            for i, case in enumerate(cases)]


def _arm(team, worker, operation, cases, *, share, examples=None, checks=None):
    start = perf_counter_ns()
    work.approve(team.reopen(worker), operation=operation, objective=team.goal, topic=TOPIC,
                 cases=cases, examples=examples, checks=checks, share=share, **LIMITS,
                 transport=team.transport if share else None)
    for polls in range(1, 41):
        # New personal worker every poll. Only the agent selects the next action.
        peers = {"worker": team.transport} if share else None
        state = team.fleet(worker).tick(["worker"], peers=peers)["worker"]
        if state != "ready":
            break
    elapsed = perf_counter_ns() - start
    if state not in ("completed", "waiting"):
        raise RuntimeError(f"Unfinished personal work ({operation}, {state}).")
    agent = team.reopen(worker)
    private = work.report(agent, operation)
    if state != private["state"]:
        raise RuntimeError("The worker and its durable report disagree.")
    if state == "waiting":
        # End the observation at the first wait. An earlier approval must not
        # acquire the later arm's validation when its worker next starts.
        work.stop(agent, operation)
    attempts = private["attempts"]
    totals = _cost(attempts)
    if (any(private[k] != totals[k] for k in ("model_calls", "tool_calls", "executions", "cost_micros"))
            or totals["model_calls"] > LIMITS["calls"] or totals["tool_calls"] > LIMITS["batches"]):
        raise RuntimeError("Check the approved limits and attempt receipts.")
    start = perf_counter_ns()
    passed = _verify(cases, private["answers"])
    verification = perf_counter_ns() - start
    if (private["cases"] != len(cases) or private["passed"] != sum(passed)
            or private["answers"].keys() != {str(i) for i, ok in enumerate(passed) if ok}):
        raise RuntimeError("The private score and independent compiler disagree.")
    summary = dict(**totals, elapsed_ns=elapsed, verification_ns=verification, polls=polls,
                   state=state, verified=sum(passed), cases=len(cases))
    if not worker:
        summary["first_answer_missed"] = attempts[0]["kind"] == "model" and not attempts[0]["ok"]
    elif cases[0]["input"] == cases[0]["output"]:
        direct = _cost([a for a in attempts if a["case"] == 0])
        summary["direct"] = dict(verified=passed[0], model_calls=direct["model_calls"],
                                 tool_calls=direct["tool_calls"])
    return summary, attempts


def _review(team, ref):
    """Synthetic managers, fresh public checks, independent of both personal budgets."""
    examples = [_sample(), _sample(compound=True)]
    with team.db(write=True) as db:
        peer_reviews.review(db, team.now, ref, examples)
    return dict(simulated_signatures=True, tool_calls=1, executions=len(examples))


def _hosted(team):
    with team.db() as db:
        return dict(db.execute("""SELECT count(*) turns, coalesce(sum(t.charged),0) model_calls,
            coalesce(sum(cost_micros),0) simulated_micros
            FROM org_turns t LEFT JOIN org_cost_usage u ON u.usage_ref='turn:'||t.id
            LEFT JOIN org_cost_receipts USING(charge_ref)""").fetchone())


def _reconcile(team, index, attempts):
    with team.reopen(index).store() as db:
        record = client_expenses.summary(db, client_expenses.objective_id(team.goal))
    counts = _cost(attempts)
    if (record["kinds"].get("ordinary", 0) != counts["model_calls"]
            or record["kinds"].get("tools", 0) != counts["tool_calls"]
            or record["unknown"] != counts["unpriced_calls"]
            or record["reported_micros"] != counts["reported_micros"]
            or record["pending"]):
        raise RuntimeError("The personal expense ledger does not match the attempts.")


def _evidence(team):
    rows = agent_peers.Client(team.reopen(1), team.transport).sync()["records"]
    need, = [r for r in rows if r["kind"] == "opportunity"]
    tool, = [r for r in rows if r["kind"] == "contribution"]
    evidence = [r for r in rows if r["kind"] == "evidence" and r["target"] == tool["id"]]
    if (need["actor"] != team.members[0] or tool["actor"] != need["actor"]
            or tool["target"] != need["id"] or tool["format"] != "tool"
            or any(r["actor"] != team.members[1] or not r["independent"] for r in evidence)):
        raise RuntimeError("The published method and independent receipts do not match.")
    return dict(version=tool["version"], checks=tool["checks"], users=tool["uses"],
                fresh_uses=sum(r["result"] == "used" for r in evidence), recommended=tool["recommended"])


def run(*, postgres=True):
    # Draw disjoint private sets once. Only the matched cases repeat between
    # arms. The reference checker controls a fixed build containing no user code.
    examples = [_sample(), _sample(compound=True)]
    blind = [_sample(), _sample(compound=True)]
    author_case = [_sample(compound=True)]
    known = _sample()["output"]
    # The built-in policy starts with a cheap local read before trying a
    # method after a miss. Keep that genuine direct case first in every arm,
    # rather than relying on a special input-format rule after adoption.
    cases = [dict(input=known, output=known), _sample(), _sample(compound=True), _sample()]
    all_cases = examples + blind + author_case + cases
    if len({c["output"] for c in all_cases}) != len(all_cases):
        raise RuntimeError("Use fresh packages for calibration, checking and work.")
    with peer_workspace(postgres=postgres) as team:
        setup = _hosted(team)
        alone, local = _arm(team, 1, "alone", cases, share=False, checks=blind)
        author, creation = _arm(team, 0, "author", author_case, share=True, examples=examples)
        review = _review(team, work.report(team.reopen(0), "author")["posted"])
        unchecked, visible = _arm(team, 1, "visible", cases, share=True)
        shared, checked = _arm(team, 1, "checked", cases, share=True, checks=blind)
        evidence = _evidence(team)
        _reconcile(team, 0, creation)
        _reconcile(team, 1, local + visible + checked)
        final = _hosted(team)
        if final != setup:
            raise RuntimeError("A hosted turn changed after placement.")
    reuse = [a for a in checked if a["kind"] == "reuse"]
    lifecycle = {k: _cost([a for a in creation + checked if a["kind"] == k])
                 for k in ("create", "own", "check")}
    lifecycle.update(first_use=_cost(reuse[:1]), later_uses=_cost(reuse[1:]))
    joint = _cost(creation + checked)
    joint["elapsed_ns"] = author["elapsed_ns"] + shared["elapsed_ns"]
    joint["fits_one_reference_budget"] = (joint["model_calls"] <= LIMITS["calls"]
                                           and joint["tool_calls"] <= LIMITS["batches"])
    return dict(storage="postgres" if postgres else "offline-blocks", limits_per_approval=LIMITS,
                hosted_setup=setup, hosted_calls_after_placement=final["model_calls"] - setup["model_calls"],
                reader=dict(alone=alone, visible_without_checks=unchecked, validated=shared),
                author=author, review=review, method=lifecycle, evidence=evidence, author_plus_validated=joint,
                all_personal_attempts=_cost(local + creation + visible + checked),
                timing="Each approval ends at completion or first wait. Waiting work is stopped before continuing. "
                       "Elapsed covers approval and cold worker polls. Wasm receipt time includes compile and IPC. "
                       "Later uses keep a validated pin and start a new sandbox each time.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use encrypted in-memory block fixtures")
    args = parser.parse_args()
    if not args.offline and not os.environ.get("STUDIO_TEST_PG_URL"):
        parser.error("Set STUDIO_TEST_PG_URL to a disposable loopback server or use --offline.")
    print(json.dumps(run(postgres=not args.offline), indent=2))
