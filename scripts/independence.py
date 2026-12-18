"""Two offline-safe, inspectable demonstrations of independent agent work."""
import argparse
from contextlib import contextmanager
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

from studio import agent_inference as ai, agent_models, agent_store, agent_tools, agent_wasm, org_expenses
from studio.agent import Agent
from studio.agent_store import digest


GOAL = "Which package failed in the zkSYS build?"
OBJECTIVE = org_expenses.objective_id(GOAL)
AUTHOR, PEER = "auxpow", "engineering"
ROOT = Path(__file__).resolve().parents[1]
BASE = agent_models.LOCAL[0]


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _save(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, indent=2, ensure_ascii=False, allow_nan=False)
        file.write("\n")
    return value


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _case(tag, lane):
    """Generate labelled logs, never an extraction rule. Every label is fresh."""
    crate = "pkg_" + secrets.token_hex(5)
    left, right = "{}" if tag.startswith("peer_") else "[]"
    line = f"zkSYS build {secrets.token_hex(3)} failed. {lane} {tag} {left}{crate}{right}{lane}"
    return dict(input=line, output=crate)


def _log(line):
    return "\n".join(("zkSYS build 12 passed.", line, "zkSYS build 14 passed."))


def _now():
    return int(time.time())


def _artifact(path, agent, method):
    with agent.store() as db:
        artifact = agent_tools.publish(db, agent.actor, method["id"], method["version"])
    _check(artifact["digest"] == method["digest"] and not artifact["manifest"]["capabilities"],
           "The generated artifact changed or requested a capability.")
    _save(path.with_suffix(".json"), artifact)
    with path.with_suffix(".wat").open("x", encoding="utf-8") as file:
        file.write(artifact["manifest"]["source"])


def _begin(root):
    home = root / "offline"
    person = Agent.create(home / "personal.db", "Bina")
    person.prefer(BASE, objective=GOAL, policy="measured")
    tag = "runner_" + secrets.token_hex(5)
    case = _case(tag, "C")
    log = _log(case["input"])
    _save(home / "work.json", dict(log=log, expected=case["output"]))
    # First try the default model. A matching sentence need not contain the diagnostic.
    initial = person.run(goal=person.goal(GOAL, text=log))
    _check(initial["state"] == "completed" and not person.inspect()["tools"], "Expected a fresh agent.")
    examples = [_case(tag, lane) for lane in "AB"]
    task = person.goal(GOAL, text=log, examples=examples)
    learned = person.run(goal=task)
    _check(learned["state"] == "ready", learned.get("reason", "Could not learn a private method."))
    _artifact(home / "local", person, learned["method"])
    person.pause()
    return dict(identity=person.identity, tag=tag, task=task, initial=initial,
                diagnostic_in_first_answer=case["output"] in initial["text"], learned=learned["method"])


def _calibrate(root):
    home = root / "offline"
    person = Agent(home / "personal.db")
    _check(person.inspect()["person"]["paused"], "The learner did not pause.")
    person.resume()
    checks = []
    for i, hint in enumerate(("Check the cache.", "Check the compiler.", "See the incident.")):
        sentence = f"zkSYS build {i+30} failed."
        full = f"{sentence} {hint}"
        scope = "Give the full log line." if i < 2 else "Give only the status sentence."
        question = "Which zkSYS build failed? " + scope
        checks.append(dict(id=f"fixture-{i}", prompt=question + "\n" + _log(full),
                           expected=full if i < 2 else sentence))
    # A separate evaluator fixes what counts before either provider sees each prompt.
    with person.store(write=True) as db:
        for case in checks:
            ai.benchmark(db, person.actor, objective=OBJECTIVE, reviewer="fixture-evaluator",
                         check_id=case["id"], prompt=case["prompt"], expected=case["expected"])
    _save(home / "benchmarks.json", checks)
    attempts = []
    with agent_store.database(person.path, detached=True) as db:
        for case in checks:
            for route in agent_models.LOCAL:
                receipt = ai.infer(db, person.actor, case["prompt"], objective=OBJECTIVE, route=route,
                    now=_now(), request_id=case["id"] + ":" + route, check_id=case["id"],
                    context="private", allow_external=False)
                attempts.append(dict(id=case["id"], receipt=receipt))
        evidence = ai.measurements(db, person.actor, OBJECTIVE)
    return dict(identity=person.identity, attempts=attempts, measurements=evidence)


def _finish(root):
    home = root / "offline"
    prior = _read(home / "begin.json")
    agent = Agent(home / "personal.db")
    with agent.store() as db:
        choice = ai.choose(db, agent.actor, objective=OBJECTIVE, context="private", allow_external=False)
    # No explicit route. The measured policy must make its own decision.
    final = agent.run(goal=prior["task"], steps=3)
    state = _save(home / "inspection.json", agent.inspect())
    _check(not state["connected"] and agent.identity == prior["identity"], "Personal identity changed.")
    archive = agent.export(home / "portable.json")
    return dict(identity=agent.identity, choice=choice, final=final, sha256=archive["sha256"],
                correct=final.get("text") == _read(home / "work.json")["expected"],
                switched=choice["route"] != prior["initial"]["receipt"]["route"],
                phases=[r["phase"] for r in state["checkpoints"] if r["goal"] == prior["task"]],
                costs=state["costs"][GOAL])


def _links(root):
    from studio.agent_connector import Studio
    workspace = root / "connected" / "studio.db"
    return Studio(workspace, AUTHOR), Studio(workspace, PEER)


def _review(workspace, transfer, tag):
    from studio import org_store
    _check(transfer.get("review") == "pending", "The candidate did not reach independent review.")
    # Holdouts are created after submission and never sent to the author.
    cases = [_case(tag, lane) for lane in "DE"]
    reviewer, tool, version = transfer["reviewer"], transfer["id"], transfer["version"]
    with org_store.database(workspace, write=True) as db:
        observed = agent_tools.evaluate(db, reviewer, tool, version, cases, objective=OBJECTIVE,
                           request_id="independent:" + tool, now=_now())
        if observed["ok"]:
            agent_tools.approve(db, reviewer, tool, version, now=_now(),
                                reason="All fresh unseen logs matched their labels.")
    return dict(transfer=transfer, checks=cases, observed=observed)


def _attach(root):
    from studio import org_store
    folder = root / "connected"
    writer, reader = _links(root)
    org_store.init(writer.workspace)
    with org_store.database(writer.workspace, write=True) as db:
        db.execute("UPDATE org_control SET goal=?", (GOAL,))
    report = _read(root / "offline" / "report.json")
    method = _read(root / "offline" / "begin.json")["learned"]
    agent = Agent.restore(folder / "personal.db", root / "offline" / "portable.json")
    _check(agent.identity == report["identity"], "Expected the original agent.")
    peer = Agent.create(folder / "peer.db", "Mika")
    peer_tag = "peer_" + secrets.token_hex(5)
    # The format name in the purpose is metadata for later discovery.
    examples = [_case(peer_tag, lane) for lane in "AB"]
    partner = peer.goal(GOAL + " " + peer_tag, text=_log(_case(peer_tag, "C")["input"]), examples=examples)
    practice = peer.run(goal=partner)
    _check(practice["state"] == "ready", practice.get("reason", "Could not learn the peer method."))
    another = practice["method"]
    _artifact(folder / "peer", peer, another)
    rights = dict(kinds=["tool", "read", "use", "relay"], expires=_now() + 3600)
    writer.authorize(agent, peers=[PEER], **rights)
    reader.authorize(peer, peers=[AUTHOR], **rights)
    agent.connect(writer)
    peer.connect(reader)
    agent.share("tool", method["id"], version=method["version"])
    peer.share("tool", another["id"], version=another["version"])
    original, = agent.sync()
    candidate, = peer.sync()
    _check(not agent.search("zkSYS") and not peer.search("zkSYS"), "An unreviewed method was visible.")
    reviews = [_review(writer.workspace, original, report["tag"]), _review(writer.workspace, candidate, peer_tag)]
    _check(all(review["observed"]["ok"] for review in reviews), "A method failed independent checks.")
    available, = [card for card in peer.search("zkSYS") if card["author"] != PEER]
    trial = _case(report["tag"], "F")
    answer = peer.use_shared(available, trial["input"], objective=GOAL, operation="cross-check")
    _check(answer.get("value") == trial["output"], "The other worker could not use the approved tool.")
    return dict(identity=agent.identity, peer_tag=peer_tag, peer_identity=peer.identity,
                rights=rights, reviews=reviews, trial=trial, peer_use=answer,
                workspace_costs=_costs(writer.workspace))


def _costs(workspace):
    from studio import org_store
    with org_store.database(workspace) as db:
        return org_expenses.summary(db, OBJECTIVE)


def _choose(candidates, text):
    """One policy on both arms. Equal matches stay local."""
    words = set(re.findall(r"\w+", text.casefold()))

    def rank(card):
        vocabulary = set(re.findall(r"\w+", card["purpose"].casefold()))
        return len(vocabulary.intersection(words)), not card["shared"]
    return max(candidates, key=rank)


def _trial(root, *, use_peer):
    folder = root / "connected"
    arm = "opted" if use_peer else "alone"
    cases = _read(folder / "workload.json")
    _check(digest(cases) == _read(folder / "commitment.json")["workload"], "Workload changed.")
    person = Agent.restore(folder / f"{arm}.db", root / "offline" / "portable.json")
    with person.store(write=True) as db:
        # Rolling limit across both routes. The two copies have the same prior history.
        used, = db.execute("""SELECT count(*) FROM agent_model_runs WHERE payer='self'
            AND (max(started, coalesce(ended, started)) > ? OR state='unknown')""",
            (_now() - 86400,)).fetchone()
        for route in agent_models.LOCAL:
            ai.grant(db, person.actor, route=route, calls=used + len(cases), private=True)
        allowance = dict(prior_calls=used, models=ai.discover(db, person.actor), model_calls=len(cases),
                         max_tool_runs=len(cases), limits=agent_wasm.LIMITS, capabilities=[])
        candidates = agent_tools.discover(db, person.actor)
    if use_peer:
        writer, _ = _links(root)
        person.connect(writer, reconcile=False)
        candidates.extend(card for card in person.search("zkSYS")
                          if card["kind"] == "tool" and card["author"] != AUTHOR)
    _check(candidates and all(not c["capabilities"] for c in candidates), "Check tool permissions.")
    rows = []
    for case in cases:
        # One model call to select the relevant line, at most one execution, no retries.
        answer = person.run(goal=person.goal(GOAL, text=case["log"]))
        row = dict(id=case["id"], answer=answer)
        if answer["state"] == "completed":
            line = answer["text"]
            card = _choose(candidates, line)
            key = "trial:" + arm + ":" + case["id"]
            if card["shared"]:
                receipt = person.use_shared(card, line, objective=GOAL, operation=key)
            else:
                with person.store(write=True) as db:
                    receipt = agent_tools.execute(db, person.actor, card["id"], card["version"], line,
                                                 objective=OBJECTIVE, request_id=key, now=_now())
            row.update(source="peer" if card["shared"] else "personal", receipt=receipt)
        rows.append(row)
    invoices = [row["answer"]["receipt"] for row in rows if row["answer"].get("receipt")]
    executions = [row["receipt"] for row in rows if "receipt" in row]
    totals = dict(model_calls=len(invoices), tool_runs=len(executions),
                  token_counts={k: sum(r["tokens"][k] for r in invoices)
                                for k in ("input_tokens", "output_tokens")},
                  tool_fuel=sum(r.get("fuel", 0) for r in executions),
                  tool_ns=sum(r.get("elapsed_ns", 0) for r in executions),
                  known_model_micros=sum(r["cost_micros"] for r in invoices),
                  unpriced_tools=len(executions))
    return dict(identity=person.identity, workload=digest(cases), use_peer=use_peer,
                allowance=allowance, candidates=candidates, rows=rows, usage=totals)


def _workload(folder, tags):
    cases, expected = [], {}
    logs = [_case(tag, lane) for tag in tags for lane in "GHI"]
    # An unsupported format is not a success even if both sides correctly abstain.
    logs.append(dict(input="zkSYS build 42 failed. The diagnostic is missing.", output=None))
    secrets.SystemRandom().shuffle(logs)
    for i, row in enumerate(logs):
        key = f"case-{i}"
        cases.append(dict(id=key, log=_log(row["input"])))
        expected[key] = row["output"]
    _save(folder / "workload.json", cases)
    _save(folder / "commitment.json", dict(workload=digest(cases), labels=digest(expected)))
    return expected


def _score(arm, expected):
    _check(list(expected) == [r["id"] for r in arm["rows"]], "Mismatched comparison cases.")
    exact = wrong = failed = unsupported = false_positive = 0
    for record in arm["rows"]:
        target = expected[record["id"]]
        receipt = record.get("receipt", {})
        if target is None:
            unsupported += 1
            false_positive += bool(receipt.get("ok"))
        elif not receipt.get("ok"):
            failed += 1
        elif receipt["value"] == target:
            exact += 1
        else:
            wrong += 1
    return dict(labelled=exact + wrong + failed, exact=exact, wrong=wrong, failed=failed,
                unsupported=unsupported, false_positive=false_positive,
                peer_uses=sum(r.get("source") == "peer" for r in arm["rows"]))


def _dispatch(root):
    folder = root / "connected"
    agent, peer = Agent(folder / "personal.db"), Agent(folder / "peer.db")
    writer, reader = _links(root)
    agent.connect(writer)
    peer.connect(reader)
    # Also consume from the continuing personal store, independently of the comparison copies.
    card, = [c for c in agent.search("zkSYS") if c["author"] == PEER]
    peer_case = _case(_read(folder / "attach.json")["peer_tag"], "J")
    consumed = agent.use_shared(card, peer_case["input"], objective=GOAL, operation="peer-check")
    _check(consumed.get("value") == peer_case["output"], "The approved peer version failed.")
    case = _case(_read(root / "offline" / "report.json")["tag"], "K")
    brief = "Which crate failed on this build?\n" + _log(case["input"])
    operation = peer.message(AUTHOR, brief, kind="task", operation="build-handoff")
    sent = peer.sync()
    received = agent.sync()
    task, = agent.inbox()
    _check(task["operation"] == operation and task["text"] == brief, "Missing assignment.")
    # Explicitly select this lab log. Receiving a task alone does not schedule work.
    goal = agent.goal(GOAL, text=task["text"].split("\n", 1)[1], tool="auto")
    plan = agent.run(goal=goal)
    _check(plan["state"] == "ready", "Expected a saved plan before disconnecting.")
    agent.disconnect()
    return dict(identity=agent.identity, operation=operation, goal=goal, expected=case["output"],
                plan=plan, sent=sent, received=received, peer_case=peer_case, consumed=consumed)


def _resume(root):
    folder = root / "connected"
    previous = _read(folder / "dispatch.json")
    agent = Agent(folder / "personal.db")
    task, = agent.inbox()
    _check(task["operation"] == previous["operation"], "Assignment changed.")
    acceptance = agent.accept(task["operation"])
    final = agent.run(goal=previous["goal"], steps=2)
    _check(final["state"] == "completed", final.get("reason", "Task incomplete."))
    reply = agent.reply(task["operation"], goal=previous["goal"])
    queued = agent.sync()
    _check([r["state"] for r in queued] == ["queued", "queued"], "Unexpected dispatch while offline.")
    return dict(identity=agent.identity, acceptance=acceptance, reply=reply, final=final,
                queued=queued, correct=final["text"] == previous["expected"])


def _reconcile(root):
    from studio import org_store
    from studio.agent_connector import Unavailable
    folder = root / "connected"
    offline = _read(folder / "resume.json")
    agent, peer = Agent(folder / "personal.db"), Agent(folder / "peer.db")
    writer, reader = _links(root)
    delivered = agent.connect(writer)
    received = peer.connect(reader)
    acknowledgments = agent.sync()
    retries = peer.sync() + agent.sync()
    records = peer.inbox()
    task, = peer.outbox()
    _check([r["operation"] for r in records] == [offline["acceptance"], offline["reply"]]
           and records[-1]["text"] == offline["final"]["text"]
           and task["state"] == "answered" and not retries, "Unexpected assignment replay.")
    with org_store.database(writer.workspace) as db:
        events, = db.execute("SELECT count(*) FROM org_portable_relay").fetchone()
        hosted, = db.execute("SELECT count(*) FROM org_turns").fetchone()
    _check(events == 3 and not hosted, "Unexpected extra hosted work.")
    # A previous discovery record loses its authority after the author withdraws it.
    entry, = [c for c in agent.search("zkSYS") if c["author"] == PEER]
    _check(peer.withdraw(entry["operation"]), "Withdrawal was not recorded.")
    try:
        agent.use_shared(entry, "stale selection", objective=GOAL, operation="after-withdrawal")
    except Unavailable as exc:
        held = str(exc)
    else:
        raise ValueError("A withdrawn selection was still executable.")
    agent.disconnect()
    _save(folder / "inspection.json", agent.inspect())
    return dict(identity=agent.identity, sent=delivered, received=received, acknowledged=acknowledgments,
                repeated=retries, records=records, task=task, events=events, hosted=hosted, held=held,
                workspace_costs=_costs(writer.workspace))


_OFFLINE = {"begin": _begin, "calibrate": _calibrate, "finish": _finish}
_CONNECTED = {"attach": _attach, "alone": lambda root: _trial(root, use_peer=False),
              "opted": lambda root: _trial(root, use_peer=True), "dispatch": _dispatch,
              "resume": _resume, "reconcile": _reconcile}


def _worker(directory, stage):
    def reject_network(event, args):
        if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
            raise RuntimeError("This demonstration does not use a network.")
    sys.addaudithook(reject_network)
    root = Path(directory)
    workspace = root / "connected" / "studio.db"
    present = workspace.exists()
    if stage in _OFFLINE or stage in ("alone", "resume"):
        _check(not present, "Studio must be absent for the offline demonstration.")
    start = time.perf_counter_ns()
    if stage in ("alone", "opted"):
        _check(not (root / "connected" / "answer-key.json").exists(), "The label file is visible.")
    result = (_OFFLINE | _CONNECTED)[stage](root)
    result["process"] = dict(stage=stage, pid=os.getpid(), elapsed_ns=time.perf_counter_ns() - start,
                             workspace_before=present, workspace_after=workspace.exists())
    home = root / ("offline" if stage in _OFFLINE else "connected")
    _save(home / (stage + ".json"), result)


def _cold(root, stage):
    """Start a new interpreter with only this tree and the local engine dependency."""
    spec = find_spec("wasmtime")
    _check(spec and spec.origin, f"Install wasmtime=={agent_wasm.ENGINE} to run this demo.")
    launcher = ("import sys; sys.path[:0] = sys.argv[1:3]; "
                "from scripts.independence import _worker; _worker(*sys.argv[3:])")
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", launcher, str(ROOT),
                    str(Path(spec.origin).resolve().parent.parent), str(root), stage],
                   cwd=ROOT, env={}, check=True, timeout=90)
    home = root / ("offline" if stage in _OFFLINE else "connected")
    return _read(home / (stage + ".json"))


@contextmanager
def _detached(folder):
    """The disposable SQLite workspace has no open handles between workers."""
    workspace, parked = folder / "studio.db", folder / "parked.db"
    _check(not parked.exists() and workspace.is_file(), "Could not take the test workspace offline.")
    workspace.rename(parked)
    try:
        yield
    finally:
        _check(not workspace.exists(), "Unexpected workspace created while disconnected.")
        parked.rename(workspace)


def offline(directory):
    """Learn privately, stop, calibrate, restart and finish without a workspace."""
    root = Path(directory).resolve()
    home = root / "offline"
    _check(not (root / "connected").exists(), "Choose a fresh output directory.")
    home.mkdir(mode=0o700, parents=True)
    begin, calibration, finish = [_cold(root, stage) for stage in _OFFLINE]
    _check(begin["identity"] == calibration["identity"] == finish["identity"], "Agent changed.")
    return _save(home / "report.json", dict(
        stage="offline", identity=begin["identity"], tag=begin["tag"], task=begin["task"],
        processes=[v["process"] for v in (begin, calibration, finish)],
        initial_route=begin["initial"]["receipt"]["route"],
        diagnostic_in_first_answer=begin["diagnostic_in_first_answer"],
        method=begin["learned"]["digest"], measurements=calibration["measurements"],
        chosen=finish["choice"]["route"], reason=finish["choice"]["reason"],
        sha256=finish["sha256"], phases=finish["phases"], switched=finish["switched"],
        correct=finish["correct"], result=finish["final"], costs=finish["costs"]))


def connected(directory):
    """Use a temporary workspace and compare matched copies before a new offline handoff."""
    root = Path(directory).resolve()
    folder = root / "connected"
    prior = _read(root / "offline" / "report.json")
    archive = _read(root / "offline" / "portable.json")
    _check(prior["sha256"] == digest(archive["data"]) == archive["sha256"], "Archive changed.")
    folder.mkdir(mode=0o700)
    attach = _cold(root, "attach")
    expected = _workload(folder, (prior["tag"], attach["peer_tag"]))
    with _detached(folder):
        alone = _cold(root, "alone")
    opted = _cold(root, "opted")
    _check(alone["allowance"] == opted["allowance"] and alone["workload"] == opted["workload"],
           "Cannot compare different inputs or limits.")
    _check(digest(expected) == _read(folder / "commitment.json")["labels"], "Answer key changed.")
    _save(folder / "answer-key.json", expected)
    scores = dict(alone=_score(alone, expected), opted=_score(opted, expected))
    gain = scores["opted"]["exact"] - scores["alone"]["exact"]
    dispatch = _cold(root, "dispatch")
    with _detached(folder):
        resume = _cold(root, "resume")
    reconciled = _cold(root, "reconcile")
    runs = (attach, alone, opted, dispatch, resume, reconciled)
    _check(all(v["identity"] == prior["identity"] for v in runs), "Agent changed.")
    return _save(folder / "report.json", dict(
        stage="connected", identity=prior["identity"], sha256=prior["sha256"],
        processes=[v["process"] for v in runs], workload=alone["workload"],
        reviewers=[r["transfer"]["reviewer"] for r in attach["reviews"]],
        peer_used_local=attach["peer_use"]["ok"], used_peer=dispatch["consumed"]["ok"],
        scores=scores, additional_exact=gain,
        usage=dict(alone=alone["usage"], opted=opted["usage"]),
        assignment=dispatch["operation"], offline_correct=resume["correct"],
        assignment_state=reconciled["task"]["state"], hosted_turns=reconciled["hosted"],
        relay_events=reconciled["events"], replay=reconciled["repeated"],
        withdrawn_selection=reconciled["held"], workspace_costs=reconciled["workspace_costs"],
        scope="Synthetic logs. Equal per-case ceilings. Preparation excluded from arm usage. "
              "Local model prices are zero. Tool execution remains unpriced."))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["offline", "connected"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        report = (offline if args.stage == "offline" else connected)(args.directory)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
