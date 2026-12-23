#!/usr/bin/env python3
"""Offline three-member demo. The examples teach a program during this run."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
import time
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sys
from tempfile import mkdtemp
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from studio import agent_tools, catalog, org_capacity, org_runtime, org_store as store


GOAL = "Extract the failing crate and diagnostic code from unfamiliar zkSYS build logs."
AUTHOR, CHECKER, USER = "auxpow", "protocol", "marketing"
NAME = "zkSYS build diagnostics"
PURPOSE = GOAL + " Return crate|code."
START = 1_800_000_000


def _write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Examples:
    """Emit labelled fixtures, never parse a log. Each run has a new dialect."""
    def __init__(self, folder, supplied):
        self.folder, self.supplied = folder, supplied
        self.tags = secrets.token_hex(4), secrets.token_hex(4)

    def get(self, part):
        if self.supplied:
            batch = json.loads((self.supplied / (part + ".json")).read_text(encoding="utf-8"))
        else:
            def sample(n, lane):
                crate, code = f"zk_{n}" + secrets.token_hex(3), f"E{n}" + secrets.token_hex(2)
                text = (f"zkSYS build {secrets.token_hex(5)}\n"
                        f"{lane}/{self.tags[1]}{{{code}}}{lane}\n"
                        f"{lane}/{self.tags[0]}[{crate}]{lane}\ncompilation failed\n")
                return dict(input=text, output=crate + "|" + code)
            lanes = {"training": "ab", "holdout": "cd", "revision": "xx",
                     "repeat": "ef", "use": "g", "again": "h"}
            batch = [sample(n, lane) for n, lane in enumerate(lanes[part])]
        _write(self.folder / (part + ".json"), batch)
        for index, case in enumerate(batch):
            log = self.folder / f"{part}-{index}.log"
            log.write_bytes(case["input"].encode())
            case["input"] = log.read_bytes().decode()
        return batch


def _policy(actor, context, examples):
    """Local decision policy. The worker supplies the role and current inventory."""
    choice = dict(id="", version=0, name="", purpose="", input_type="", output_type="",
                  source="", cases=[], value="", reason="")
    if actor == AUTHOR:
        own = context.get("my_tools", ())
        if own:
            card = own[0]
            choice.update(id=card["id"], version=card["version"])
            if card["state"] == "private":
                return dict(choice, action="submit")
        elif context.get("agent_tools"):
            raise ValueError("The initial task unexpectedly has a tool.")
        # Missing capability or requested revision. No implementation or
        # prior tool id is supplied with the training examples.
        return dict(choice, action="synthesize", name=NAME, purpose=PURPOSE, cases=examples)
    if context.get("tool_reviews"):
        card, = context["tool_reviews"]
        if card["awaiting"] != actor:
            raise ValueError("Wrong reviewer for the current revision.")
        choice.update(id=card["id"], version=card["version"])
        if card["state"] == "pending":
            return dict(choice, action="evaluate", cases=examples)
        if card["evaluation"]["ok"]:
            return dict(choice, action="approve", reason="Every independent build fixture matched.")
        raise ValueError("No passing independent measurement.")
    if actor == USER:
        # No hardcoded ID, implementation, version, labels or author.
        available = [c for c in context.get("agent_tools", ()) if c["shared"]
                     and c["contract"] == {"input": "string", "output": "string"}]
        if not available:
            raise ValueError("No suitable approved tool.")
        return dict(choice, action="run", id=available[0]["id"], version=available[0]["version"],
                    value=examples[0]["input"])
    raise ValueError("Unexpected member.")


def _worker(path, actor, now, examples, trace):
    """Exercise a fresh real worker with an offline inference transport."""
    store.init(path, now)
    with store.database(path, write=True) as db:
        store.event(db, now, "owner", "message", "Build investigation", GOAL, peer=actor, notify=True)

    def local(name, model, context, schema, instructions, *, before_send, **kwargs):
        before_send()
        if context["you"]["id"] != actor or "agent_tool" not in schema["properties"]:
            raise ValueError("Unexpected assignment.")
        choice = _policy(actor, context, examples)
        trace.append(dict(at=now, actor=actor, action=choice["action"],
                          available=len(context.get("agent_tools", ())), version=choice["version"]))
        reply = dict(title="Build investigation", report="Waiting for the tool receipt.",
                     signal="progress", focus=GOAL, outlook="", memory="", revisit_minutes=60,
                     messages=[], read="", reference="", agent_tool=choice,
                     project=dict(action="", id=0, title="", body="", status="", lead_id=""),
                     deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0))
        if "management" in schema["properties"]:
            reply.update(team_lesson="", management=dict(action="", member_id="", rank="",
                                                         role="", region="", reason=""))
        return reply, (0, 0)

    swarm = SimpleNamespace(db_path=path, catalog=catalog._load_catalog(ROOT / "sources"),
                            model_provider="api", org_api_model="local-policy", org_api_request=local)
    if not org_runtime.process_one(swarm, clock=lambda: now):
        raise ValueError("Worker unavailable.")
    with store.database(path) as db:
        turn = db.execute("SELECT status,result FROM org_turns ORDER BY id DESC LIMIT 1").fetchone()
        if turn["status"] != "completed":
            raise ValueError("Worker did not complete. " + turn["result"])
        event = db.execute("SELECT body FROM org_events WHERE member_id=? ORDER BY id DESC LIMIT 1",
                           (actor,)).fetchone()
        trace[-1]["receipt"] = event[0]


def _cold(path, now, text):
    trace = []
    _worker(path, USER, now, [{"input": text}], trace)
    return dict(trace[0], worker_pid=os.getpid())


def replay(folder, supplied=None):
    path = folder / "team.db"
    if path.exists() or any(folder.iterdir()):
        raise ValueError("Use an empty demo directory.")
    fixtures = Examples(folder, supplied)
    store.init(path, START)
    with store.database(path, write=True) as db:
        db.execute("UPDATE org_control SET enabled=1,budget=192,goal=?", (GOAL,))
        org_capacity.start(db, 1, START, deployment="", ceiling=1)
        db.execute("CREATE TABLE org_api_start(id INTEGER PRIMARY KEY,epoch,model,budget)")
        db.execute("INSERT INTO org_api_start SELECT 1,epoch,'local-policy',budget FROM org_control")
        if agent_tools.discover(db, AUTHOR, GOAL):
            raise ValueError("Expected an empty registry.")

    trace = []
    def run(actor, examples=()):
        started = time.perf_counter_ns()
        now = START + 10 * (1 + len(trace))
        if actor == USER:
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as cold:
                step = cold.submit(_cold, path, now, examples[0]["input"]).result(timeout=30)
            if step["worker_pid"] == os.getpid():
                raise ValueError("Expected a fresh consumer process.")
            trace.append(step)
        else:
            _worker(path, actor, now, examples, trace)
        trace[-1]["wall_ns"] = time.perf_counter_ns() - started

    def candidate(part):
        run(AUTHOR, fixtures.get(part))
        with store.database(path) as db:
            card = agent_tools.versions(db, AUTHOR)[0]
            artifact = agent_tools.implementation(db, AUTHOR, card["id"], card["version"])
            stem = "generated-v" + str(card["version"])
            _write(folder / (stem + ".json"), artifact)
            data = artifact["manifest"]["source"].encode()
            (folder / (stem + ".wat")).write_bytes(data)
            trace[-1].update(source_sha256=sha256(data).hexdigest(), artifact_sha256=card["digest"],
                             capabilities=artifact["manifest"]["capabilities"])
        run(AUTHOR)

    def use(part):
        case, = fixtures.get(part)
        run(USER, [{"input": case["input"]}])
        with store.database(path) as db:
            row = db.execute("SELECT result FROM agent_tool_runs WHERE actor=? ORDER BY created DESC LIMIT 1",
                             (USER,)).fetchone()
            result = json.loads(row[0])
            if result["value"] != case["output"] or result["version"] != 1:
                raise ValueError("Discovery or independent result mismatch.")
            return result

    candidate("training")
    # The unseen fixtures are first created/opened after the proposal is frozen.
    run(CHECKER, fixtures.get("holdout"))
    run(CHECKER)
    run("engineering")
    run("coordinator")
    original = use("use")
    candidate("revision")
    run(CHECKER, fixtures.get("repeat"))
    after = use("again")
    with store.database(path) as db:
        versions = agent_tools.versions(db, AUTHOR)
        audits = [dict(row) for row in db.execute("SELECT * FROM agent_tool_decisions ORDER BY id")]
        tests = [json.loads(row[0]) for row in db.execute(
            "SELECT result FROM agent_tool_runs WHERE phase='review' ORDER BY created")]
        if ([v["state"] for v in versions] != ["rejected", "approved"]
                or original["digest"] != after["digest"] or not tests[1]["baseline"]["ok"]
                or versions[0]["digest"] == versions[1]["digest"]):
            raise ValueError("The negative revision must fail independently while the baseline passes.")
        summary = dict(workspace=str(folder), author_pid=os.getpid(), objective=GOAL, trace=trace, versions=versions,
                       evaluations=tests, decisions=audits, cold_use=original, after_rejection=after,
                       inference="Local scripted roles. Real induction, WebAssembly and Studio worker.",
                       cost_micros=None)
        _write(folder / "report.json", summary)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Empty directory for receipts and WAT sources")
    parser.add_argument("--fixtures", type=Path, help="Optional directory of labelled JSON examples")
    args = parser.parse_args()
    folder = args.out or Path(mkdtemp(prefix="studio-agent-tools-"))
    folder.mkdir(parents=True, exist_ok=True)
    report = replay(folder, args.fixtures)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
