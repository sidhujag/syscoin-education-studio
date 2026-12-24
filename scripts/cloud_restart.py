"""Opt-in real local LLM and disposable PostgreSQL. No live workspace or service."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.local_choices import OBJECTIVES
from studio import agent_cloud, agent_decisions, agent_inference, org_store
from tests import seeded_roster
from studio.agent import Agent
from studio.agent_connector import Studio


NOW = 1800000000
MEMBER = "engineering"
PROOF = "Personal logbook entry. The private calibration set stays here."


def _first():
    with agent_cloud.deployment() as deployment:
        actor = Agent(deployment.slot(MEMBER))
        task, = actor.inbox()
        actor.accept(task["operation"])
        actor.remember(PROOF)
        goal = actor.goal(task["text"], text="Build failed crate[mylib]",
                          examples=[dict(input="a crate[zip] @1", output="zip"),
                                    dict(input="b crate[second]!2", output="second")])
        server, = [m["route"] for m in actor.inspect()["models"] if m["provider"] == "llama"]
        decision = agent_decisions.decide(actor, goal, route=server)
        print(json.dumps(dict(pid=os.getpid(), identity=actor.identity, action=decision.get("action"),
                              state=decision["state"], method=decision.get("method"),
                              selected=decision.get("next"), receipt=decision.get("receipt"))), flush=True)
        # Lose the worker, immediately after the decision. No orderly close or export.
        os._exit(76)


def _second():
    with agent_cloud.deployment() as deployment:
        a = Agent(deployment.slot(MEMBER))
        task, = a.inbox()
        before = a.inspect()
        goal, = before["goals"]
        result = a.run(steps=2) if goal["state"] == "ready" else {}
        if result.get("state") == "completed" and result.get("text") == "mylib":
            a.reply(task["operation"], goal=goal["id"])
        snapshot = a.inspect()
        print(json.dumps(dict(pid=os.getpid(), identity=a.identity, answer=result.get("text"),
                              summary=result.get("receipt"), notebook=before["memories"][0]["text"] == PROOF,
                              checkpoints=[r["phase"] for r in snapshot["checkpoints"]],
                              pending=[r["state"] for r in a.sync()])))


def _cold(env, function, expected):
    with TemporaryDirectory() as home:
        result = subprocess.run([sys.executable, "-B", "-s", "-c",
            f"from scripts.cloud_restart import {function}; {function}()"],
            env=env, cwd=home, text=True, capture_output=True, timeout=300)
        if result.returncode != expected or list(Path(home).iterdir()):
            # A startup exception may include connection details. Never echo a DSN.
            raise RuntimeError(f"The disposable worker {function} did not complete in an empty folder.")
        return json.loads(result.stdout)


def run(alias, port):
    from tests.pg_fixture import pg_pool
    from psycopg.conninfo import make_conninfo
    key = os.urandom(32)
    with pg_pool() as pool, TemporaryDirectory() as directory:
        with pool.connection() as db:
            schema = db.execute("SELECT current_schema()").fetchone()[0]
        env = dict(AGENT_DATABASE_URL=make_conninfo(os.environ["STUDIO_TEST_PG_URL"],
                                                   options="-csearch_path="+schema),
                   AGENT_KEY=base64.b64encode(key).decode(),
                   PYTHONPATH=os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p))
        root = Path(directory)
        shared = root / "studio.sqlite"
        storage = agent_cloud.Fleet(pool, key).slot(MEMBER)
        seeded_roster.init(shared, NOW)
        actor = Agent.migrate(storage, shared, MEMBER)
        lead = Agent.migrate(root / "coordinator", shared, "coordinator")
        with actor.store(write=True) as db:
            agent_inference.grant(db, MEMBER, route="llama:"+alias, private=True, port=port, calls=3)
        sender = Studio(shared, lead.actor, clock=lambda: NOW)
        receiver = Studio(shared, actor.actor, clock=lambda: NOW)
        sender.authorize(lead, kinds=["relay"], peers=[actor.actor], expires=NOW+7200)
        receiver.authorize(actor, kinds=["relay"], peers=[lead.actor], expires=NOW+7200)
        lead.connect(sender)
        operation = lead.message(actor.actor, OBJECTIVES[1], kind="task", operation="parser")
        lead.sync()
        actor.connect(receiver)
        lead.disconnect()
        actor.disconnect()
        shared.rename(root / "closed")
        primary = _cold(env, "_first", 76)
        recovery = _cold(env, "_second", 0)
        if (shared.exists() or primary["identity"] != recovery["identity"] or primary["identity"] != actor.identity
                or not recovery["notebook"] or primary["pid"] == recovery["pid"]):
            raise RuntimeError("The unavailable workspace or personal continuity check failed.")
        (root / "closed").rename(shared)
        for _ in range(2):
            Agent(storage).connect(receiver)
            Agent(lead.path).connect(sender)
        replies = [r for r in lead.inbox() if r["kind"] == "reply" and r["parent"] == operation]
        with org_store.database(shared) as db:
            texts = [r[0] for r in db.execute("SELECT body FROM org_events")]
        if PROOF in "\n".join(texts) or len(replies) > 1:
            raise RuntimeError("Private material or an extra answer reached the team.")
        verified = bool(primary["method"] == "author" and recovery["answer"] == "mylib"
                        and primary["receipt"]["route"] == "llama:" + alias and primary.get("selected")
                        and primary["selected"]["route"] != primary["receipt"]["route"]
                        and primary["selected"]["route"] == recovery["summary"]["route"]
                        and recovery["checkpoints"].count("tool") == 1
                        and recovery["pending"] == ["queued", "queued"]
                        and [r["text"] for r in replies] == ["mylib"] and texts.count("mylib") == 1)
        return dict(primary=primary, recovery=recovery, submissions=len(replies),
                    private_note_shared=False, verified=verified)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.alias, args.port), indent=2))
