"""Choose a local text method by demonstration. No examples go to inference."""
import json

from . import agent_synthesis, agent_tools, agent_wasm
from .agent_store import digest, encode, task_title


def assignment(examples, value):
    if type(examples) is not list or not 2 <= len(examples) < agent_wasm.LIMITS["cases"]:
        raise ValueError("Provide two to five different text examples.")
    agent_tools._tests(examples, dict(input="string", output="string"))
    if value is not None:
        agent_wasm.encode(value, "string")
    return dict(input=value, examples=examples)


def _match(db, actor, row, examples, objective, request, now, preferred, *, retry_unavailable=False):
    # Try at most three local candidates. A name alone is insufficient.
    # The candidate has to agree on every demonstration.
    options = [item for item in agent_tools.discover(db, actor, row["objective"], now=now)
               if item["author"] == actor and not item.get("manual_only")
               and item["contract"] == dict(input="string", output="string")]
    if preferred:
        options.sort(key=lambda item: item["id"] != preferred)
    # Reusing a reader must preserve the input contract that a fresh worker
    # would learn. A broader method can return all the right sample values.
    expected = agent_synthesis.demonstrated(examples) if options else None
    checked = []
    unavailable = False
    for tool in options[:3]:
        if tool.get("reader") != expected:
            checked.append(dict(id=tool["id"], version=tool["version"], result="mismatch"))
            continue
        for case in examples:
            try:
                receipt = agent_tools.execute(db, actor, tool["id"], tool["version"], case["input"],
                    objective=objective, request_id=digest([request, tool["id"], tool["digest"], case]), now=now,
                    defer_unavailable=True)
            except agent_wasm.RunnerUnavailable:
                # This case never ran. A named retry may still reuse it;
                # keep the existing author fallback's version/parent fence.
                unavailable = True
                break
            if not receipt["ok"] or receipt["value"] != case["output"]:
                checked.append(dict(id=tool["id"], version=tool["version"], result="mismatch"))
                break
        else:
            return dict(ok=True, decision="reuse", id=tool["id"], version=tool["version"],
                        digest=tool["digest"], checked=checked, passed=len(examples))
        if unavailable:
            break
    name = "method-" + objective.split(":")[-1][:16]
    purpose = task_title(row["objective"])[:220]
    method = agent_tools.synthesize(db, actor, name, examples, purpose=purpose, objective=objective,
                                    request_id=request, now=now, retry_unavailable=retry_unavailable,
                                    unavailable=unavailable)
    return dict(method, decision="author", checked=checked)


def learn(db, actor, row, objective, request, now, *, preferred=None, retry_unavailable=False):
    """The artifact, selection, learning note and next step commit together."""
    task = json.loads(row["arguments"])
    parts = assignment(task["examples"], task["input"])
    method = _match(db, actor, row, parts["examples"], objective, request, now, preferred,
                    retry_unavailable=retry_unavailable)
    if method["ok"]:
        summary = dict(id=method["id"], version=method["version"], digest=method["digest"],
                       decision=method["decision"], checked=method["checked"], passed=method["passed"])
        db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,?,?,?,?,?)",
                   (row["id"], row["step"], "learn", encode(summary), encode({
                       "usage_ref": method.get("usage_ref"), "demonstrations": digest(parts["examples"])}), now))
        if method["decision"] == "author":
            note = (f'{row["objective"]} · Local method {method["id"]} v{method["version"]} passed '
                    f'{method["passed"]} practice cases. Independent evaluation is still needed for sharing.')
            db.execute("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,?,?)",
                       (digest([method["id"], method["version"]]), note, "local practice", now))
        db.execute("""UPDATE goals SET phase='plan',step=step+1,tool=?,arguments=?,state='ready',reason=''
                      WHERE id=?""", (method["id"], encode(parts["input"]), row["id"]))
    return method
