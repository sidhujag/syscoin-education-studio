"""Cold, local acceptance run. Supply problems and budgets, then tick normal personal workers.

No Studio account, paid endpoint, scripted model answer, hand-picked tool or offer list.
Requires GNU make, a C compiler and the agent's optional tools extra.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from studio import agent_inference, agent_models, agent_tools, client_expenses, org_expenses, org_store
from tests import seeded_roster
from studio.agent import Agent
from studio.agent_connector import Studio
from studio.agent_cooperation import Challenge, Problem
from studio.agent_store import digest
from studio.agent_volunteer import Volunteer


OBJECTIVE = "Which missing package has no rule to make its build target?"
LIMITS = {"auxpow": 5, "protocol": 3}
CAP = 8
NAMES = {"coordinator": "Aster", "auxpow": "Bina", "protocol": "Flint"}


def _write(path, obj):
    # Publish only complete receipts. A crashed writer must not leave a
    # partial check that blocks recovery, or replace another worker's proof.
    with TemporaryDirectory(dir=path.parent) as scratch:
        pending = Path(scratch) / "receipt"
        with pending.open("x", encoding="utf-8") as file:
            json.dump(obj, file, indent=2, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.link(pending, path)


def _build(package, channel, answer=""):
    # The only variable is the generated dependency name. Model output can
    # select a header file, never a command, a path or any source content.
    for part in (package, channel, answer or "absent"):
        if not re.fullmatch("[a-z0-9][a-z0-9-]{0,48}", part):
            raise ValueError("Invalid local package name.")
    with TemporaryDirectory() as temp:
        at = Path(temp)
        header = f"{package}-{channel}.h"
        (at / "Makefile").write_text(f"build: {header}\n\tcc -c main.c -o build\n")
        (at / "main.c").write_text(f'#include "{header}"\nint compiled = VALUE;\n')
        if answer:
            (at / f"{answer}-{channel}.h").write_text("#define VALUE 42\n")
        env = dict(PATH=os.environ["PATH"], HOME=temp, TMPDIR=temp, LC_ALL="C")
        run = subprocess.run(["make", "-srR", "build"], capture_output=True, text=True,
                             cwd=temp, env=env, timeout=20)
        ok = run.returncode == 0 and (at / "build").stat().st_size > 0
        return dict(passed=ok, exit=run.returncode, diagnostic=run.stderr.strip())


def _sample(channel="release", *, compound=False):
    package = "pkg" + secrets.token_hex(5)
    if compound:
        package += "-" + secrets.token_hex(3)
    trial = _build(package, channel)
    if trial["passed"] or package not in trial["diagnostic"]:
        raise ValueError("Expected the missing header to be identified by GNU make.")
    return dict(input=trial["diagnostic"], output=package)


class CompileCheck:
    version = "make-header-v1"

    def __init__(self, root, problems):
        self.root, self.problems = root, problems

    def verify(self, case, answer, *, operation):
        key = self.root / f"verify-{operation}.json"
        source = digest([case, self.problems[case].brief, answer])
        if key.exists():
            receipt = json.loads(key.read_text())
            if receipt["source"] != source:
                raise ValueError("The original build input changed.")
            return receipt
        trial = _build(self.problems[case].expected, "release", answer)
        receipt = dict(trial, source=source)
        _write(key, receipt)
        return receipt


def prepare(root):
    root.mkdir(mode=0o700)
    path = root / "studio.db"
    seeded_roster.init(path)
    with org_store.database(path, write=True) as db:
        db.execute("UPDATE org_control SET goal=?", (OBJECTIVE,))
    for member, name in NAMES.items():
        agent = Agent.create(root / (member + ".db"), name, actor=member)
        if member in LIMITS:
            with agent.store(write=True) as db:
                for route in agent_models.LOCAL:
                    agent_inference.grant(db, member, route=route, calls=LIMITS[member], private=True)
            Studio(path, member).authorize(agent, kinds=["tool", "read", "use", "relay", "review"],
                         peers=list(LIMITS.keys() - {member}), expires=int(time.time()) + 3600)
    # Labels for historical and newer jobs are available to one contributor.
    # Both get the same unseen inputs. The assessor retains separate holdouts.
    earlier, later = _sample(), _sample(compound=True)
    context = ("Previous build. No rule to make target. The optional recovery check for an older "
               "dependency was skipped by the build tools.\n")
    from studio import source_ref
    fixture = dict(problems={
        "initial": dict(brief=context + earlier["input"], expected=earlier["output"],
                        selection=source_ref.records(context + earlier["input"], by_format=True),
                        holdouts=[_sample(compound=True), _sample()]),
        "update": dict(brief=later["input"], expected=later["output"],
                       selection=source_ref.records(later["input"], by_format=True),
                       holdouts=[_sample("custom"), _sample("preview")])},
        examples={"auxpow": dict(initial=[_sample(), _sample()], update=[_sample("debug"), _sample("test")])})
    _write(root / "fixture.json", fixture)


def workshop(root):
    fixture = json.loads((root / "fixture.json").read_text())
    people = []
    for member, calls in LIMITS.items():
        person = Agent(root / (member + ".db"))
        person.connect(Studio(root / "studio.db", member), reconcile=False)
        people.append(Volunteer(person, calls, fixture["examples"].get(member, {})))
    problems = {case: Problem(**item) for case, item in fixture["problems"].items()}
    return Challenge(Agent(root / "coordinator.db"), "build", objective=OBJECTIVE,
                     problems=problems, volunteers=people, limit=CAP, witness=CompileCheck(root, problems))


def _ledger(root):
    # These are fresh, dedicated stores. Report model tokens and every Wasm
    # receipt, including transfer, independent evaluation and regression runs.
    portions = {}
    objective = org_expenses.objective_id(OBJECTIVE)
    with closing(sqlite3.connect(":memory:")) as merged:
        for member in [*LIMITS, "studio"]:
            path = root / (member + ".db")
            ledger = org_expenses if member == "studio" else client_expenses
            with (org_store.database(path) if member == "studio" else Agent(path).store()) as db:
                portions[member] = ledger.summary(db, objective)
                for goal, kind, actor, ref, bill, price, state, inputs, outputs in ledger.portable(db):
                    # The user of a shared method and its host both retain the
                    # same receipt. The monetary projection must count it once.
                    client_expenses.record(merged, 0, objective=goal, kind=kind, actor=actor,
                                        usage_ref=ref, charge_ref=bill, cost_micros=price,
                                        state=state, inputs=inputs, outputs=outputs)
        return dict(stores=portions, combined=client_expenses.summary(merged, objective))


def scripted_vote(root, event):
    """One simulated management turn in the new, isolated demo workspace."""
    actor, key, version = event["awaiting"], event["tool"], event["version"]
    with org_store.database(root / "studio.db", write=True) as db:
        now = int(time.time())
        card, = agent_tools.versions(db, actor, review=True, now=now)
        if (card["id"], card["version"]) != (key, version) or not card["evaluation"]["ok"]:
            raise ValueError("The example review needs a checked candidate.")
        agent_tools.approve(db, actor, key, version, reason="Demo holdouts match.", now=now)


def run(root):
    prepare(root)
    wakes = []
    for _ in range(CAP * 6 + 6):
        raw = subprocess.check_output([sys.executable, "-B", "-m", "scripts.autonomous_build",
                                       str(root), "--tick"], text=True, timeout=90)
        wake = json.loads(raw)
        wakes.append(wake)
        if wake["state"] == "review":
            scripted_vote(root, wake)
            continue
        if wake["state"] not in ("ready", "inconclusive", "verified", "rejected"):
            break
    return _report(root, wakes)


def _report(root, wakes):
    study = workshop(root)
    before = study.board.inspect()
    expenses = _ledger(root)
    # A worker can spend a call before the board receives its result. Count
    # the original usage even on a hold. Only a committed review earns delivery.
    kinds = expenses["combined"]["kinds"]
    calls = kinds.get("ordinary", 0) + kinds.get("helper", 0)
    if not before["active"] and calls != sum(j.get("calls", 0) for j in before["jobs"]):
        raise ValueError("The finished assignments do not match the model usage ledger.")
    successes = [j for j in before["jobs"] if j["state"] == "verified"]
    # A hold is resumable. Never retire its previously acknowledged answers.
    if successes and wakes[-1]["state"] == "completed" and not before["missing"]:
        study.withdraw(successes[-1]["operation"], "The witness has retired this answer check.")
    after = workshop(root).board.inspect()
    if _ledger(root) != expenses:
        raise ValueError("Withdrawal changed the execution ledger.")
    result = dict(objective=OBJECTIVE, state=wakes[-1]["state"], workers=wakes,
                  calls=calls, allowances=LIMITS,
                  interventions=sum(j.get("interventions", 0) for j in before["jobs"]),
                  expenses=expenses, deliveries=len(successes), before=before, after=after)
    _write(root / "report.json", result)
    return {k: v for k, v in result.items() if k not in ("workers", "before", "after")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="A new private directory for synthetic evidence")
    parser.add_argument("--tick", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.tick:
        step = workshop(args.directory).tick()
        print(json.dumps(dict(pid=os.getpid(), state=step["state"], operation=step.get("operation"),
                              **{k: step[k] for k in ("awaiting", "tool", "version") if k in step})))
    else:
        print(json.dumps(run(args.directory.resolve()), indent=2))
