"""A skill is guidance and an optional bounded chain of reviewed, pure tools.

The caller obtains current signed board responses. Neither writing a skill nor
resolving its components runs a program. No instruction is ever a tool call.
"""
import re

from . import agent_tools as tools, agent_wasm as wasm

ABI = "studio.skill.v1"
MAX_STEPS = 4
MAX_INSTRUCTIONS = 4000
_FIELDS = {"abi", "name", "purpose", "instructions", "steps", "contract"}
_PIN = {"id", "version", "fingerprint"}
_TEXT = dict(input="string", output="string")


def is_skill(artifact):
    return type(artifact) is dict and artifact.get("abi") == ABI


def validate(artifact):
    if not is_skill(artifact) or set(artifact) != _FIELDS:
        raise ValueError("Share only a skill's public fields.")
    for key, size in (("name", 72), ("purpose", 240), ("instructions", MAX_INSTRUCTIONS)):
        tools._plain(artifact[key], size)
    steps, contract = artifact["steps"], artifact["contract"]
    if (type(steps) is not list or len(steps) > MAX_STEPS or type(contract) is not dict
            or set(contract) != set(_TEXT) or any(k not in wasm.TYPES for k in contract.values())
            or not steps and contract != _TEXT):
        raise ValueError("Check the skill's steps and contract.")
    for step in steps:
        if (type(step) is not dict or set(step) != _PIN
                or any(type(step[k]) is not int or not 1 <= step[k] < 2**53 for k in ("id", "version"))
                or type(step["fingerprint"]) is not str or not re.fullmatch("[a-f0-9]{64}", step["fingerprint"])):
            raise ValueError("Pin each step to one exact tool version.")
    return dict(artifact, steps=[s.copy() for s in steps], contract=contract.copy())


def fingerprint(artifact):
    """Captions cannot turn the same executable steps into fresh evidence."""
    skill = validate(artifact)
    implementations = [step["fingerprint"] for step in skill["steps"]]
    return wasm.digest([ABI, skill["contract"], implementations or skill["instructions"]])


def _primitive(artifact):
    from . import agent_peer_tools
    if is_skill(artifact):
        raise ValueError("Choose a primitive tool for each step.")
    return agent_peer_tools.validate(artifact)


def _contract(parts):
    if not parts:
        return _TEXT.copy()
    for first, second in zip(parts, parts[1:]):
        if first["contract"]["output"] != second["contract"]["input"]:
            raise ValueError("Each output type must match the next tool's input.")
    return dict(input=parts[0]["contract"]["input"], output=parts[-1]["contract"]["output"])


def compose(*, name, purpose, instructions, components=()):
    """Keep only version pins from signed fetch responses, never code or tests."""
    from . import agent_peer_tools
    if type(components) not in (tuple, list) or len(components) > MAX_STEPS:
        raise ValueError("Choose a bounded list of current tools.")
    steps, parts = [], []
    for response in components:
        row = response.get("record") if type(response) is dict else None
        if (type(row) is not dict or row.get("kind") != "contribution" or row.get("format") != "tool"
                or row.get("state") != "active" or row.get("audience") != "studio"
                or row.get("skill") or row.get("historical") or row.get("oversight")):
            raise ValueError("Choose a current approved Studio tool.")
        part = _primitive(response.get("artifact"))
        if agent_peer_tools._fingerprint(part) != row.get("fingerprint"):
            raise ValueError("The selected implementation changed.")
        steps.append({key: row.get(key) for key in _PIN})
        parts.append(part)
    return validate(dict(abi=ABI, name=name, purpose=purpose, instructions=instructions,
                         steps=steps, contract=_contract(parts)))


def resolve(artifact, fetch):
    """Reopen exact current versions under the caller's grant before use."""
    skill = validate(artifact)
    current = {key: fetch(key) for key in dict.fromkeys(s["id"] for s in skill["steps"])}
    responses = [current[s["id"]] for s in skill["steps"]]
    if compose(name=skill["name"], purpose=skill["purpose"], instructions=skill["instructions"],
               components=responses) != skill:
        raise ValueError("The selected skill's tools or contract changed.")
    return tuple(_primitive(item["artifact"]) for item in responses)


def inputs(skill, cases):
    if skill["steps"]:
        return tools._tests(cases, skill["contract"], minimum=2)
    if type(cases) is not list or not 2 <= len(cases) <= wasm.LIMITS["cases"]:
        raise ValueError("Give at least two independent worked examples.")
    for case in cases:
        if type(case) is not dict or set(case) != {"input", "output", "observed"}:
            raise ValueError("Supply the input, expected output and observed response.")
        for k in case:
            tools._plain(wasm.encode(case[k], "string", output=k != "input"), wasm.LIMITS["input_bytes"])
    return tools._tests([dict(input=c["input"], output=c["output"]) for c in cases], _TEXT, minimum=2)


def batch(skill, values, components):
    """Apply the whole chain to a bounded batch. Never pass a failed case onward."""
    from . import agent_peer_tools
    skill = validate(skill)
    if not skill["steps"] or type(components) not in (tuple, list) or len(components) != len(skill["steps"]):
        raise ValueError("Resolve this skill's executable steps first.")
    parts = [_primitive(part) for part in components]
    if (_contract(parts) != skill["contract"]
            or any(agent_peer_tools._fingerprint(part) != step["fingerprint"]
                   for part, step in zip(parts, skill["steps"]))):
        raise ValueError("Use the exact approved implementations in order.")
    results = [dict(value=v, fuel=0) for v in values]
    modules = []
    elapsed = calls = executions = 0
    for part in parts:
        pending = [r for r in results if "value" in r]
        if not pending:
            break
        stage = wasm.run(part["source"], part["contract"], [r["value"] for r in pending])
        calls += 1
        elapsed += stage["elapsed_ns"]
        if stage["module_sha256"]:
            modules.append(stage["module_sha256"])
            executions += len(pending)
        for row, outcome in zip(pending, stage["cases"], strict=True):
            row.pop("value")
            row["fuel"] += outcome.get("fuel", 0)
            if "value" not in outcome:
                row["error"] = outcome["error"]
                continue
            try:
                wire = wasm.encode(outcome["value"], part["contract"]["output"], output=True)
                tools._plain(wire, wasm.LIMITS["output_bytes"], allow_empty=True)
            except ValueError:
                row["error"] = "Output contains unsupported private material."
            else:
                row["value"] = outcome["value"]
    return dict(cases=results, module_sha256=wasm.digest(modules) if len(modules) == len(parts) else "",
                elapsed_ns=elapsed, calls=calls, executions=executions)
