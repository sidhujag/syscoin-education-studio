"""One objective and one allowance across disposable local workers. No live destinations."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from scripts import team_activities as work
from studio.agent import Agent
from studio.agent_connector import Studio, Unavailable
from studio.agent_mission import Mission
from studio.agent_store import digest
from studio import agent_relay, org_store


NOW = 1_800_000_000
LEAD = "coordinator"


def _write(path, value):
    tmp = path.with_suffix("." + uuid4().hex)
    with tmp.open("x", encoding="utf-8") as output:
        output.write(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n")
    tmp.replace(path)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _profile(root, actor, profiles=None):
    return profiles(actor) if profiles is not None else root / "people" / (actor + ".sqlite")


def _service(root, actor):
    return Studio(root / "team.sqlite", actor, clock=lambda: NOW)


def setup(root, budget, *, profiles=None):
    offers = list(work.volunteers(budget))
    contract = work.terms(offers, budget)
    if root.exists() and any(root.iterdir()):
        raise ValueError("Choose an empty folder or resume the existing mission.")
    root.mkdir(parents=True, exist_ok=True)
    if profiles is None:
        (root / "people").mkdir()
    (root / "jobs").mkdir()
    actors = set(contract["participants"]) | set(contract["reviewers"])
    org_store.init(root / "team.sqlite", NOW)
    for actor in sorted(actors | {LEAD}):
        a = Agent.migrate(_profile(root, actor, profiles), root / "team.sqlite", actor)
        _service(root, actor).authorize(a, kinds=["relay"], expires=NOW + 90*86400,
                                        peers=sorted(actors) if actor == LEAD else [LEAD])
    # The coordinator needs the same confirmed contacts as the workers that
    # later collect its receipts. Bind after every participant is registered,
    # without dispatching any work or leaving a live connection on the board.
    coordinator = Agent(_profile(root, LEAD, profiles))
    coordinator.connect(_service(root, LEAD), reconcile=False)
    coordinator.disconnect()
    board = Mission(coordinator, "developer")
    board.start(work.OBJECTIVE, **contract)
    _write(root / "objective.json", dict(limit=budget, objective=work.OBJECTIVE, roster=sorted(actors)))
    return board


def reopen(root, *, profiles=None):
    header = _read(root / "objective.json")
    limit = header["limit"]
    board = Mission(Agent(_profile(root, LEAD, profiles)), "developer")
    plan = board.inspect()
    if (header["objective"] != work.OBJECTIVE or plan["objective"] != work.OBJECTIVE
            or plan["limit"] != limit):
        raise ValueError("The saved objective or allowance changed.")
    return board


def _person(root, actor, profiles=None):
    agent = Agent(_profile(root, actor, profiles))
    agent.connect(_service(root, actor))
    return agent


def _ready(agent):
    with agent.store() as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            raise Unavailable("Resume the participant before continuing this assignment.")


def _assignment(root, job, *, review=False, profiles=None):
    """Deliver once through the actual portable relay. Never copy private notebooks."""
    actor = work.REVIEW[job["need"]] if review else job["member"]
    lead = _person(root, LEAD, profiles)
    _ready(lead)
    ticket = job["operation"] + ("-review" if review else "")
    task = "Check the independent evidence for" if review else "Carry out"
    body = f"{work.OBJECTIVE} {task} {job['method']}. {job['reason']}"
    op = lead.message(actor, body, kind="task", operation=ticket)
    lead.sync()
    peer = _person(root, actor, profiles)
    _ready(peer)
    item = next((r for r in peer.inbox() if r["operation"] == op), None)
    if not item or item["text"] != body or item["state"] == "declined":
        raise Unavailable("Check the current assignment and both relay approvals.")
    if item["state"] == "received":
        peer.accept(op)
        peer.sync()
    lead.sync()
    _ready(lead)
    folder = root / "jobs" / job["operation"]
    saved = folder / ("assessment.json" if review else "result.json")
    recovering = job["state"] == "running" and saved.is_file()
    if not any(r["parent"] == op and r["kind"] == "accept" and r["sender"] == actor for r in lead.inbox()):
        raise Unavailable("The coordinator has not received this acceptance yet.")
    agent_relay.require_accepted(peer, op, LEAD, reconcile=recovering)
    peer.disconnect()
    return op


def _confirm(root, actor, ticket, profiles=None):
    peer = Agent(_profile(root, actor, profiles))
    peer.connect(_service(root, actor), reconcile=False)
    agent_relay.require_accepted(peer, ticket, LEAD)


def _return(root, actor, ticket, note, profiles=None):
    peer = _person(root, actor, profiles)
    peer.reply(ticket, note)
    peer.sync()
    lead = _person(root, LEAD, profiles)
    if not any(r["parent"] == ticket and r["kind"] == "reply" and r["text"] == note for r in lead.inbox()):
        raise Unavailable("Check the existing reply and relay permission before continuing.")


def _input(root, job):
    raw = _read(root / "jobs" / job["operation"] / "result.json")
    if raw["operation"] != job["operation"] or digest(raw) != job["evidence"]:
        raise ValueError("An evidence file changed. Inspect the original receipt before continuing.")
    return raw["record"]


def _inputs(root, plan, job):
    by_id = {i["operation"]: i for i in plan["jobs"] if i["state"] == "verified"}
    if job.get("withdrawal") or not set(job["inputs"].values()) <= by_id.keys():
        raise ValueError("A supporting record was withdrawn. Reconcile the outstanding assignment.")
    return {k: _input(root, by_id[v]) for k, v in job["inputs"].items()}


def _worker(folder, job, inputs, limit):
    # Observer keys and provider simulations must die with each worker.
    # The trial must be able to reconstruct the baseline from disk.
    code = ("import json,sys; from pathlib import Path; from scripts.team_activities import execute; "
            "job,inputs,limit=json.load(sys.stdin); print(json.dumps(execute(Path(sys.argv[1]),"
            "job,inputs,limit),allow_nan=False))")
    # The operator's database settings and provider keys stay in the host.
    local = ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "SystemRoot", "LANG", "LC_ALL",
             "PYTHONPATH", "CHROME_PATH", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH")
    env = {k: os.environ[k] for k in local if k in os.environ}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", OPENAI_AGENTS_DISABLE_TRACING="1",
               PYTHONDONTWRITEBYTECODE="1")
    process = subprocess.run([sys.executable, "-B", "-c", code, str(folder)], env=env, close_fds=True,
        cwd=Path(__file__).resolve().parents[1], text=True, stdout=subprocess.PIPE,
        input=json.dumps([job, inputs, limit], allow_nan=False), check=True, timeout=240)
    return json.loads(process.stdout)


def _execute(root, board, job, profiles=None):
    op = job["operation"]
    folder = root / "jobs" / op
    result = folder / "result.json"
    ticket = _assignment(root, job, profiles=profiles)
    inputs = _inputs(root, board.inspect(), job)
    if board.begin(op, preflight=lambda: _confirm(root, job["member"], ticket, profiles)):
        folder.mkdir()
        _write(folder / "assignment.json", job)
        record = _worker(folder / "evidence", job, inputs, board.inspect()["limit"])
        _write(result, dict(operation=op, record=record))
    if not result.exists():
        return "Awaiting the original result. Reconcile the running operation before any retry."
    raw = _read(result)
    if raw["operation"] != op:
        raise ValueError("The result belongs to a different operation.")
    checksum = digest(raw)
    _return(root, job["member"], ticket, f"Evidence ready for {job['method']}. Receipt {checksum[:12]}.", profiles)
    review = _assignment(root, job, review=True, profiles=profiles)
    reviewer = work.REVIEW[job["need"]]
    checked = folder / "assessment.json"
    if not checked.exists():
        _confirm(root, reviewer, review, profiles)
    measurement = work.assess(job, raw["record"], inputs)
    audit = dict(evidence=checksum, measurement=measurement, ticket=review)
    if checked.exists() and _read(checked) != audit:
        raise ValueError("The review has changed. Reconcile the previously checked evidence.")
    _write(checked, audit)
    _return(root, reviewer, review, measurement["note"], profiles)
    board.finish(op, reviewer=reviewer, evidence=checksum, **measurement)
    return ""


def _summary(root, plan, waiting):
    jobs = [j for j in plan["jobs"] if "evidence" in j]
    records = {j["operation"]: _input(root, j) for j in jobs}
    rows = {j["need"]: records[j["operation"]] for j in jobs if j["state"] == "verified"}
    fees = [r.get("provider_fees_micros", 0) for r in records.values()]
    trial = rows.get("trial")
    complete = not plan["missing"]
    decision = "gather evidence"
    if trial and not trial["after_withdrawal"]:
        decision = "keep" if trial["repeat"]["decision"] == "adopt" else "revise"
    if any(j.get("overrun") for j in jobs):
        waiting = "A worker exceeded its allowance. Reconcile measured usage before scheduling more work."
    elif not complete and not waiting:
        waiting = next((j["note"] for j in reversed(jobs) if j["state"] == "inconclusive"),
                       "Find a qualified volunteer or review the missing prerequisites.")
    result = dict(objective=plan["objective"], state="verified" if complete else "incomplete",
                  decision=decision, waiting=waiting, missing=plan["missing"], active=plan["active"],
                  peak_bound=plan["peak_bound"], budget=plan["limit"],
                  total_calls=sum(j["calls"] for j in jobs),
                  elapsed_adapter_ms=sum(j["elapsed_ms"] for j in jobs),
                  interventions=sum(j["interventions"] for j in jobs),
                  provider_fees_micros=None if None in fees else sum(fees), total_cost_micros=None,
                  commitments=plan["considered"], jobs=jobs,
                  limits=["Offline rehearsal with synthetic participants, approvals and provider responses.",
                          "Real local tools and independent checks. Labor and local compute are unpriced.",
                          "No real post, deployment, account or measurement of public adoption."],
                  ledger=str(root / "team.sqlite"))
    observed = next((records[j["operation"]] for j in reversed(jobs) if j["need"] == "trial"), None)
    if observed:
        result["simulated_human_actions"] = observed["simulated_human_actions"]
    if trial:
        result.update(cohorts=[{key: trial[name][key] for key in
                              ("enrolled", "builds", "returns", "status", "evidence_receipt")}
                             for name in ("baseline", "trial", "repeat")],
                      after_withdrawal=trial["after_withdrawal"], active_advice=decision == "keep")
    return result


def report(root, board, *, waiting=""):
    # Prepare outside the lock. A slow controller cannot replace a newer report.
    with TemporaryDirectory(dir=root) as folder:
        draft = Path(folder) / "report.json"
        while True:
            plan = board.inspect()
            result = _summary(root, plan, waiting)
            _write(draft, result)
            if board.publish(plan["version"], lambda: draft.replace(root / "report.json")):
                return result
            waiting = ""


def run(directory, *, budget=None, steps=None, resume=False, profiles=None):
    root = Path(directory).resolve()
    if steps is not None and (type(steps) is not int or steps < 1):
        raise ValueError("Choose at least one step.")
    board = reopen(root, profiles=profiles) if resume else setup(root, 96 if budget is None else budget,
                                                              profiles=profiles)
    limit = board.inspect()["limit"]
    if budget is not None and budget != limit:
        raise ValueError("Continue with the original limit.")
    offers = list(work.volunteers(limit))
    waiting = ""
    for _ in range(len(offers) + 1 if steps is None else steps):
        plan = board.inspect()
        if not plan["missing"]:
            break
        job = plan["active"] or board.select(offers, version=plan["version"])
        if not job:
            break
        waiting = _execute(root, board, job, profiles)
        if waiting:
            break
    else:
        if board.inspect()["missing"]:
            waiting = "Resume the same mission with --resume."
    return report(root, board, waiting=waiting)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--steps", type=int)
    parser.add_argument("--budget", type=int)
    args = parser.parse_args()
    output = run(args.directory, budget=args.budget, steps=args.steps, resume=args.resume)
    print(json.dumps(output, ensure_ascii=False, indent=2))
