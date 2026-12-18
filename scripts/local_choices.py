"""Check private authoring with a real, operator-supplied llama.cpp model."""
import argparse
import json
from pathlib import Path

from studio import agent_decisions, agent_inference
from studio.agent import Agent


OBJECTIVES = (
    "I need a reusable extractor for future logs. Which package failed?",
    "Please learn how to extract the name of a crate from build errors. Two examples are in my workspace. "
    "Apply what you learn to the new error.",
    "My team keeps getting the same kind of error. Make a tool from my examples that can extract the "
    "package name in a repeatable way, then use it on this failure.",
    "Which library failed to build? I will need to do this for many other logs next week.",
    "Test a reusable parser against my two examples, then use it on this log. I only need the package name.",
    "Build a private parser that I can reuse. Validate it using my two local examples.",
)


def trial(path, route, port, objective):
    a = Agent.create(path, "Local author")
    with a.store(write=True) as db:
        agent_inference.grant(db, a.actor, route=route, private=True, port=port, calls=3)
    goal = a.goal(objective, text="Build failed crate[mylib]",
                  examples=[dict(input="a crate[zip] @1", output="zip"),
                            dict(input="b crate[second]!2", output="second")])
    decision = agent_decisions.decide(a, goal, route=route)
    step = decision
    if decision["state"] == "ready":
        step = Agent(path).run(goal=goal, steps=2)
    snapshot = Agent(path).inspect()
    used = [c for c in snapshot["checkpoints"] if c["phase"] == "tool"]
    return dict(objective=objective, action=decision.get("action"), state=step["state"],
                outcome=step.get("text", ""), receipt=decision.get("receipt"),
                preference=decision.get("next"), tool=decision.get("tool"),
                checked=decision.get("passed"), executions=len(used),
                correct_tool=bool(used and decision.get("method") == "author"
                                  and step["state"] == "completed" and step.get("text") == "mylib"))


TYPED = (
    ("Write a reusable private WebAssembly method to return the first UTF-8 byte of a one-line ASCII "
     "package name as a one-character string. Test with two distinct sample words.", "mylib", "m"),
    ("Author a new byte-preserving identity tool. Copy all input to output, return the input length. "
     "Test with two different strings.", "unseen", "unseen"),
    ("Make a tool to double a single-digit integer between 0 and 4. Verify the expected result for 1 and 2.", 4, 8),
)


def typed_trial(path, route, port, objective, argument, expected):
    """Generate source from a description, with no examples or reference implementation."""
    a = Agent.create(path, "Local author")
    with a.store(write=True) as db:
        agent_inference.grant(db, a.actor, route=route, private=True, port=port, calls=3)
    goal = a.goal(objective, args=argument)
    decision = a.run(goal=goal, decide=True, route=route)
    outcome = decision
    if decision.get("state") == "ready":
        outcome = Agent(path).run(goal=goal, steps=1)
    used = [c for c in Agent(path).inspect()["checkpoints"] if c["phase"] == "tool"]
    observed = used[0]["value"] if used else None
    return dict(objective=objective, action=decision.get("action"), state=outcome["state"],
                reason=outcome.get("reason", outcome.get("text")), receipt=decision.get("receipt"),
                tool=decision.get("tool"), checked=decision.get("passed"), executions=len(used),
                observed=observed, expected=expected, correct_tool=bool(
                    decision.get("action") == "author" and len(used) == 1
                    and type(observed) is type(expected) and observed == expected))


def run(directory, alias, port, *, typed=False):
    root = Path(directory)
    root.mkdir(parents=True)
    if typed:
        trials = [typed_trial(root / f"task-{n}.sqlite", "llama:"+alias, port, *case)
                  for n, case in enumerate(TYPED, 1)]
    else:
        trials = [trial(root / f"task-{n}.sqlite", "llama:"+alias, port, obj)
                  for n, obj in enumerate(OBJECTIVES, 1)]
    report = dict(model=alias, correct_tools=sum(t["correct_tool"] for t in trials), trials=trials)
    (root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--typed", action="store_true", help="Ask for new programs without labelled examples")
    args = parser.parse_args()
    print(json.dumps(run(args.directory, args.alias, args.port, typed=args.typed), ensure_ascii=False, indent=2))
