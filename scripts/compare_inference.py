"""Run two local models against independent, predeclared checks without a Studio account."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from studio import agent_inference as ai, agent_models, client_expenses


FIRST, SECOND = agent_models.LOCAL
GOAL = "Which build failed?"
OBJECTIVE = client_expenses.objective_id(GOAL)
CHECKS = (
    ("test-log", "Build 1 passed.\nBuild 2 failed. Retry after cache warmup.\nBuild 3 passed.",
     "Build 2 failed. Retry after cache warmup."),
    ("compiler", "Build 4 passed.\nBuild 5 failed. Check compiler selection.\nBuild 6 passed.",
     "Build 5 failed. Check compiler selection."),
    ("receipt", "Build 7 failed. See issue 45.\nBuild 8 passed.", "Build 7 failed."),
)


def open_store(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def compare(path):
    db = open_store(path)
    try:
        with db:
            ai.install(db)
            for route in agent_models.LOCAL:
                ai.grant(db, "builder", route=route, payer="cpu", calls=10)
            for check, text, expected in CHECKS:
                ai.benchmark(db, "builder", objective=OBJECTIVE, check_id=check, reviewer="fixture",
                             prompt=GOAL+"\n"+text, expected=expected)
            ai.prefer(db, "builder", now=1, route=FIRST, objective=OBJECTIVE, policy="measured")
        for check, text, _ in CHECKS:
            for route in agent_models.LOCAL:
                received = ai.infer(db, "builder", GOAL+"\n"+text, request_id=check+":"+route,
                                    objective=OBJECTIVE, check_id=check, now=2, route=route, context="private")
                assert received["state"] == "completed", received
        observed = ai.measurements(db, "builder", OBJECTIVE)
    finally:
        db.close()
    db = open_store(path)
    try:
        def selected():
            return ai.choose(db, "builder", objective=OBJECTIVE)["route"]
        prompt = GOAL+"\nBuild 9 passed.\nBuild 10 failed. Check the linker."
        next_step = ai.infer(db, "builder", prompt, request_id="unseen", objective=OBJECTIVE,
                             now=3, context="private")
        assert next_step["route"] == SECOND and next_step["text"] == "Build 10 failed. Check the linker."
        with db:
            ai.prefer(db, "builder", now=4, route=FIRST, objective=OBJECTIVE)
            override = selected()
            ai.undo(db, "builder", now=5, objective=OBJECTIVE)
            recovered = selected()
            for check, _, _ in CHECKS[:-1]:
                ai.withdraw(db, "builder", check)
            retired = selected()
        assert (override, recovered, retired) == (FIRST, SECOND, FIRST)
        return dict(observed=observed, after_restart=next_step, override=override, undo=recovered,
                    after_withdrawal=retired, costs=client_expenses.summary(db, OBJECTIVE))
    finally:
        db.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        print(json.dumps(compare(Path(folder)/"person.db"), indent=2))
