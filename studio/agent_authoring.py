"""Typed private implementation choices for first-person model decisions.

Only types, the public task brief and private tool descriptions reach the
selected primary. The local argument, prior source and tests stay here.
"""
from importlib.util import find_spec

from . import agent_tools, agent_wasm
from .agent_store import digest, text


def input_type(row, value):
    # A named tool or an example-based assignment already has a contract.
    # Ordinary text replies don't need the extra schema or its token cost.
    if (row["phase"] == "learn" or row["tool"] not in ("", "auto")
            or value is None and (row["tool"] != "auto" or not row["brief"].strip())
            or not find_spec("wasmtime")):
        return ""
    for kind in agent_wasm.TYPES:
        try:
            agent_wasm.encode(value if value is not None else "", kind)
        except ValueError:
            continue
        return kind
    return ""


def _object(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def describe(kind, methods, fields, actions):
    """Extend the decision only on goals supplied with local work."""
    actions.append("author")
    actions.extend(name.replace("use:", "revise:") for name in methods)
    string = dict(type="string")
    types = dict(string=string, integer=dict(type="integer"), boolean=dict(type="boolean"),
                 strings=dict(type="array", items=string))
    case = _object(input=types[kind], output=dict(anyOf=list(types.values())))
    program = _object(name=string, purpose=string, source=string,
                      output_type=dict(type="string", enum=list(types)),
                      tests=dict(type="array", items=case))
    fields["text"] = dict(anyOf=[string, program])
    return (f" For an unmet local calculation on {kind} input choose author to create a private tool."
            " For author or revise, text is an object with a short name, purpose, source"
            " and 2 to 6 distinct typed tests. Write a self-contained WebAssembly text module"
            " with no imports. Export memory (1 page, max 1) and run(i32 byte_length)->i32."
            " Read at byte 0. Write at byte 32768, return byte count. Raw UTF-8 for strings,"
            " JSON for all other types. No permissions. For revise:N retain the name and types"
            " of use:N. Prior tests must still pass. No action has been executed.")


def build(db, actor, choices, action, implementation, *, objective, key, now):
    tests = implementation["tests"]
    contract = dict(input=choices.authoring, output=implementation["output_type"])
    agent_tools._tests(tests, contract, minimum=2)
    fresh = len(tests)
    name = implementation["name"]
    if action == "author":
        if agent_tools.installed(db) and db.execute(
                "SELECT 1 FROM agent_tools WHERE author=? AND name=? AND personal>0", (actor, name)).fetchone():
            raise ValueError("Select the specific private version to revise or use a new name.")
    else:
        card = choices.methods[action.replace("revise:", "use:")]
        if card["name"] != name or card["contract"] != contract:
            raise ValueError("A revision must keep the selected name and types.")
        prior = agent_tools.publish(db, actor, card["id"], card["version"], now=now)
        if (prior["digest"] != card["digest"] or prior["manifest"]["name"] != name
                or prior["manifest"]["contract"] != contract):
            raise ValueError("The selected method changed. Review it again.")
        # The registry replays the entire retained lineage in bounded batches.
        # Check changed labels before running anything, including older cases
        # that need no longer appear in the selected version's own manifest.
        previous = agent_tools._history(db, card["id"], card["version"], contract, now)
        by_input = {digest(test["input"]): test for test in tests}
        for test in previous:
            if by_input.setdefault(digest(test["input"]), test) != test:
                raise ValueError("A revision cannot silently change an existing expected result.")
        fresh = len(by_input) - len(previous)
    proposal = dict(name=name, purpose=implementation["purpose"], source=implementation["source"],
                    contract=contract, tests=tests)
    # The completed decision already chose this exact artifact. If no guest
    # could start, leave it at that decision rather than saving a failed plan.
    result = agent_tools.author(db, actor, proposal, objective=objective, request_id=key, now=now,
                                defer_unavailable=True)
    if (history := result.get("regression")) and history["total"]:
        # Only a passing submission reaches regression. Count overlapping inputs
        # once in the decision, preserving each actual batch's receipt and cost.
        result = dict(result, passed=fresh + history["passed"], total=fresh + history["total"])
    if result["ok"]:
        note = text(f'Private method {name} v{result["version"]} passed {result["passed"]} local cases. '
                    "Independent evaluation is required before sharing.", 500)
        db.execute("INSERT INTO memories VALUES(?,?,?,?)",
                   (digest([result["id"], result["version"]]), note, "local practice", now))
    return result
