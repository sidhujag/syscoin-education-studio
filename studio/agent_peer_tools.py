"""Opt-in, local checks and use of intentionally shared WebAssembly methods.

The caller owns the transaction, authenticates the actor and checks board grants
and revisions. Nothing here connects to Studio. Only share() produces a public
artifact. Check receipts, pins, reasons and outputs stay in the personal store.
"""
from dataclasses import dataclass
import json
import re

from . import agent_practice, agent_skill, agent_synthesis, agent_tools as tools, agent_wasm as wasm, client_expenses


_CODE = ("source", "contract", "abi", "runtime")
_PUBLIC = ("name", "purpose", *_CODE)


def validate(artifact):
    """Check the wire envelope without loading, compiling or invoking a guest."""
    if agent_skill.is_skill(artifact):
        return agent_skill.validate(artifact)
    if type(artifact) is not dict or set(artifact) != set(_PUBLIC):
        raise ValueError("Share only the public method fields.")
    contract = artifact["contract"]
    if (artifact["abi"] != wasm.ABI or artifact["runtime"] != "wasmtime==" + wasm.ENGINE
            or type(contract) is not dict or set(contract) != {"input", "output"}
            or any(kind not in wasm.TYPES for kind in contract.values())):
        raise ValueError("Unsupported method contract, ABI or runtime.")
    tools._plain(artifact["name"], 72)
    tools._plain(artifact["purpose"], 240)
    source = tools._plain(artifact["source"], wasm.LIMITS["source_bytes"])
    # This rejects obvious imports at ingress. Only the isolated compiler
    # decides module validity and enforces no imports, memory and export types.
    if (len(source.encode()) > wasm.LIMITS["source_bytes"] or not re.match(r"\s*\(module\b", source)
            or not source.rstrip().endswith(")") or re.search(r"\(\s*import\b", source)):
        raise ValueError("Use a bounded self-contained WebAssembly text module.")
    return dict(artifact, contract=contract.copy())


def _fingerprint(checked):
    if agent_skill.is_skill(checked):
        return agent_skill.fingerprint(checked)
    return wasm.digest({key: checked[key] for key in _CODE})


def fingerprint(artifact):
    """Group identical implementations even when the captions differ."""
    return _fingerprint(validate(artifact))


def _local(db, actor):
    if tools._hosted(db):
        raise ValueError("Use a personal tool store.")
    tools._actor(db, actor)
    if (db.execute("SELECT 1 FROM sqlite_master WHERE name='person'").fetchone()
            and db.execute("SELECT paused FROM person WHERE actor=?", (actor,)).fetchone()[0]):
        raise ValueError("The local agent is paused.")


def share(db, actor, tool_id, version, *, now):
    """Explicit projection only. The registry manifest also contains private tests."""
    _local(db, actor)
    manifest = tools.publish(db, actor, tool_id, version, now=now)["manifest"]
    return validate({key: manifest[key] for key in _PUBLIC})


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_peer_tool_receipts'").fetchone()


@dataclass(frozen=True)
class _Action:
    actor: str
    goal: str
    kind: str
    ref: str
    signature: str
    now: int


def _read(row):
    if not row or wasm.digest(list(row)[1:-1]) != row["proof"]:
        raise ValueError("Missing or damaged private method receipt.")
    return json.loads(row["result"])


def receipt(db, actor, ref):
    """Retrieve a historical result without reviving an earlier decision."""
    _local(db, actor)
    if _installed(db):
        return _read(db.execute("SELECT * FROM agent_peer_tool_receipts WHERE actor=? AND ref=?",
                                (actor, ref)).fetchone())
    raise ValueError("Unknown private method receipt.")


def _begin(db, actor, objective, request_id, now, kind, payload):
    _local(db, actor)
    client_expenses._number(now)
    key, signature, goal = tools._request(actor, objective, request_id, "peer-" + kind, payload)
    action = _Action(actor, goal, kind, "peer:" + key, signature, now)
    if not _installed(db):
        db.execute("""CREATE TABLE agent_peer_tool_receipts(
            seq INTEGER PRIMARY KEY, ref TEXT NOT NULL UNIQUE, actor TEXT NOT NULL,
            goal TEXT NOT NULL, kind TEXT NOT NULL, signature TEXT NOT NULL,
            fingerprint TEXT NOT NULL, inputs TEXT NOT NULL, result TEXT NOT NULL,
            retained TEXT NOT NULL, proof TEXT NOT NULL)""")
        db.execute("""CREATE INDEX agent_peer_tool_scope
            ON agent_peer_tool_receipts(actor,fingerprint,goal,seq)""")
    row = db.execute("SELECT * FROM agent_peer_tool_receipts WHERE ref=?", (action.ref,)).fetchone()
    if row and row["signature"] != signature:
        raise ValueError("This request already has a different method receipt.")
    if not row and client_expenses.installed(db) and db.execute(
            "SELECT 1 FROM org_cost_usage WHERE usage_ref=?", (action.ref,)).fetchone():
        # A portable archive includes expense metadata but no private peer data.
        raise ValueError("This attempt is already recorded on a different store.")
    return action, _read(row) if row else None


def _save(db, action, result, *, artifact=None, inputs=(), retain=False):
    response = dict(calls=0, executions=0, elapsed_ns=0, error="", cost_micros=None,
                    receipt_id=action.ref, kind=action.kind, created=action.now)
    response.update(result)
    if artifact:
        response.update(fingerprint=fingerprint(artifact), artifact_digest=wasm.digest(artifact))
    if action.kind in ("evaluate", "run") and result.get("assessment") != "examples":
        response["usage_ref"] = action.ref
        # A chain already counted its actual primitive batches and guest invocations.
        if "calls" not in result:
            response.update(calls=1, executions=response["total"] if response["module_sha256"] else 0)
        if not response["executions"]:
            inputs = ()
        client_expenses.record(db, action.now, objective=action.goal, kind="tools", actor=action.actor,
                            usage_ref=action.ref, state="completed" if result["ok"] else "failed")
    fields = [action.ref, action.actor, action.goal, action.kind, action.signature,
              response.get("fingerprint", ""), wasm.canonical(inputs), wasm.canonical(response),
              wasm.canonical(artifact) if retain else ""]
    db.execute("INSERT INTO agent_peer_tool_receipts VALUES(NULL,?,?,?,?,?,?,?,?,?,?)",
               (*fields, wasm.digest(fields)))
    # Current pin inventory groups one objective's validation heads. The
    # fingerprint-first index above still serves cross-objective input checks.
    # Upgrade only on a new validation receipt, in the same transaction.
    if action.kind in ("evaluate", "pin", "suspend") and not db.execute(
            "SELECT 1 FROM pragma_index_list('agent_peer_tool_receipts') WHERE name='agent_peer_tool_pins'").fetchone():
        db.execute("""CREATE INDEX agent_peer_tool_pins
            ON agent_peer_tool_receipts(actor,goal,fingerprint)
            WHERE kind IN ('evaluate','pin','suspend')""")
    return response


def _register(db, action, proposal, origin, *, checked_history=None):
    try:
        manifest = tools._manifest(proposal)
        method = validate({key: manifest[key] for key in _PUBLIC})
    except ValueError as exc:
        # Valid examples can still synthesize a module larger than the cap.
        # No candidate or sandbox usage exists in that case.
        return _save(db, action, dict(ok=False, passed=0, total=0, error=str(exc)))
    record = tools._author(db, action.actor, proposal, origin, objective=action.goal,
                           request_id=action.ref, now=action.now, checked_history=checked_history)
    regression = record.get("regression", {})
    # An unavailable sandbox still consumes an attempt. Count guest executions
    # only for batches where the runner actually instantiated a module.
    batches = regression.get("usage_refs", [])
    executions = record["total"] if record["module_sha256"] else 0
    for ref in batches:
        batch = json.loads(db.execute("SELECT result FROM agent_tool_runs WHERE ref=?", (ref,)).fetchone()[0])
        if batch["module_sha256"]:
            executions += batch["total"]
    record.update(calls=1 + len(batches), executions=executions,
                  elapsed_ns=record["elapsed_ns"] + regression.get("elapsed_ns", 0))
    # An author's own examples must not count as local blind tests on a
    # renamed publication of the same implementation.
    inputs = [wasm.digest(t["input"]) for t in manifest["tests"]]
    return _save(db, action, record, artifact=method, inputs=inputs)


def create(db, actor, examples, *, name, purpose, objective, request_id, now):
    """Learn from local examples and test the candidate in the personal registry."""
    return _create(db, actor, examples, name=name, purpose=purpose, objective=objective,
                   request_id=request_id, now=now)


def _create(db, actor, examples, *, name, purpose, objective, request_id, now, checked_history=None):
    """Internal same-writer study preflight may reuse its exact verified suite."""
    agent_practice.assignment(examples, None)
    tools._plain(name, 72)
    tools._plain(purpose, 240)
    action, old = _begin(db, actor, objective, request_id, now, "create", [name, purpose, examples])
    if old:
        return old
    try:
        proposal = agent_synthesis.proposal(name, examples, purpose=purpose)
    except ValueError as exc:
        return _save(db, action, dict(ok=False, passed=0, total=0, error=str(exc)))
    return _register(db, action, proposal, "examples-v1", checked_history=checked_history)


def _head(db, actor, artifact, objective):
    _local(db, actor)
    identity = fingerprint(artifact)
    goal = tools._request(actor, objective, "read", "peer-read", None)[2]
    if _installed(db):
        return db.execute("""SELECT * FROM agent_peer_tool_receipts
            WHERE actor=? AND fingerprint=? AND goal=? AND kind IN ('evaluate','suspend','pin')
            ORDER BY seq DESC LIMIT 1""", (actor, identity, goal)).fetchone()


def _validation(db, actor, artifact, row, check):
    if row["kind"] == "suspend":
        return dict(check, ok=False, current=False, pinned=False)
    if row["kind"] == "pin":
        check = receipt(db, actor, check["validation_ref"])
    if check["artifact_digest"] == wasm.digest(artifact):
        return dict(check, current=check["ok"], pinned=bool(row["retained"]))


def validation(db, actor, artifact, *, objective):
    """Current check or hold. Changed captions do not inherit an earlier approval."""
    if row := _head(db, actor, artifact, objective):
        return _validation(db, actor, artifact, row, _read(row))


def _require_current(check):
    if not check or not check["current"]:
        raise ValueError("Check this exact method locally for the chosen objective first.")
    return check


def _checked(db, actor, artifact, objective):
    return _require_current(validation(db, actor, artifact, objective=objective))


def _seen(db, actor, artifact, hashes):
    if db.execute("""SELECT 1 FROM agent_peer_tool_receipts r, json_each(r.inputs) h
        WHERE r.actor=? AND r.fingerprint=? AND h.value IN (SELECT value FROM json_each(?)) LIMIT 1""",
        (actor, fingerprint(artifact), wasm.canonical(hashes))).fetchone():
        return True
    # A personal archive can contain the original program and its run history
    # even when it predates the board or omits all peer checks and pins.
    if not agent_skill.is_skill(artifact) and tools.installed(db):
        for tool, version, raw in db.execute("""SELECT v.tool,v.version,v.manifest
                FROM agent_tools t JOIN agent_tool_versions v ON v.tool=t.id
                WHERE t.author=? AND json_extract(v.manifest,'$.source')=?""",
                (actor, artifact["source"])):
            manifest = json.loads(raw)
            if any(manifest[key] != artifact[key] for key in _CODE):
                continue
            if any(wasm.digest(case["input"]) in hashes for case in manifest["tests"]):
                return True
            if db.execute("""SELECT 1 FROM agent_tool_runs r, json_each(r.inputs) h
                    WHERE r.actor=? AND r.tool=? AND r.version=?
                    AND h.value IN (SELECT value FROM json_each(?)) LIMIT 1""",
                    (actor, tool, version, wasm.canonical(hashes))).fetchone():
                return True
    return False


def _inputs(method, cases):
    if agent_skill.is_skill(method):
        return agent_skill.inputs(method, cases)
    return tools._tests(cases, method["contract"], minimum=2)


def _measure(method, cases, components):
    if not agent_skill.is_skill(method):
        if components:
            raise ValueError("A primitive tool takes no component list.")
        return tools._measure(method, cases)
    if not method["steps"]:
        if components:
            raise ValueError("Guidance has no executable steps.")
        batch = dict(cases=[dict(value=c["observed"]) for c in cases],
                     assessment="examples", elapsed_ns=0, calls=0, executions=0)
    else:
        batch = agent_skill.batch(method, [c["input"] for c in cases], components)
    return tools._assessment(batch, cases)


def measure(artifact, cases, *, components=()):
    """Shared review check. Only typed inputs enter isolated tools."""
    method = validate(artifact)
    return _inputs(method, cases), _measure(method, cases, components)


def evaluate(db, actor, artifact, cases, *, objective, request_id, now, pin=False, components=()):
    """Compare with the recipient's private cases, or record worked examples."""
    method = validate(artifact)
    inputs = _inputs(method, cases)
    if type(pin) is not bool:
        raise ValueError("Choose whether to keep this method.")
    action, old = _begin(db, actor, objective, request_id, now, "evaluate", [method, cases, pin])
    if old:
        return old
    if _seen(db, actor, method, inputs):
        raise ValueError("Supply previously unseen local check inputs.")
    result = _measure(method, cases, components)
    result["pinned"] = pin and result["ok"]
    return _save(db, action, result, artifact=method, retain=result["pinned"], inputs=inputs)


def run(db, actor, artifact, value, *, objective, request_id, now, components=()):
    """One explicit use. Repeated inputs remain useful locally but are not fresh evidence."""
    method = validate(artifact)
    if agent_skill.is_skill(method) and not method["steps"]:
        raise ValueError("Worked examples do not authorize program execution.")
    contract = method["contract"]
    tools._plain(wasm.encode(value, contract["input"]), wasm.LIMITS["input_bytes"], allow_empty=True)
    action, old = _begin(db, actor, objective, request_id, now, "run", [method, value])
    if old:
        return old
    check = _checked(db, actor, method, objective)
    inputs = [wasm.digest(value)]
    fresh = not _seen(db, actor, method, inputs)
    if agent_skill.is_skill(method):
        batch = agent_skill.batch(method, [value], components)
    else:
        if components:
            raise ValueError("A primitive tool takes no component list.")
        batch = wasm.run(method["source"], contract, [value])
    result, = batch.pop("cases")
    if batch["module_sha256"] != check["module_sha256"]:
        result = {"error": result.get("error", "Compiled method changed after local validation.")}
    if "value" in result:
        try:
            tools._plain(wasm.encode(result["value"], contract["output"], output=True),
                         wasm.LIMITS["output_bytes"], allow_empty=True)
        except ValueError:
            result = {"error": "Output contains unsupported private material."}
    result.update(batch, ok="value" in result, total=1, fresh=fresh, validation_ref=check["receipt_id"])
    return _save(db, action, result, artifact=method, inputs=inputs)


def suspend(db, actor, artifact, *, objective, reason, request_id, now):
    """Decline a candidate or stop local use until a new opt-in check passes."""
    method = validate(artifact)
    tools._plain(reason, 400)
    action, old = _begin(db, actor, objective, request_id, now, "suspend", [method, reason])
    return old or _save(db, action, dict(ok=True, suspended=True, reason=reason), artifact=method)


def pin(db, actor, artifact, *, objective, request_id, now):
    """Retain a checked copy on this device only, outside automatic discovery."""
    method = validate(artifact)
    action, old = _begin(db, actor, objective, request_id, now, "pin", method)
    if old:
        return old
    check = _checked(db, actor, method, objective)
    return _save(db, action, dict(ok=True, pinned=True, validation_ref=check["receipt_id"]),
                 artifact=method, retain=True)


def _pinned_checks(db, actor, *, objective):
    _local(db, actor)
    goal = tools._request(actor, objective, "read", "peer-read", None)[2]
    if not _installed(db):
        return
    for row in db.execute("""SELECT * FROM agent_peer_tool_receipts WHERE retained!='' AND seq IN
            (SELECT max(seq) FROM agent_peer_tool_receipts WHERE actor=? AND goal=?
             AND kind IN ('evaluate','pin','suspend') GROUP BY fingerprint) ORDER BY seq""", (actor, goal)):
        check = _read(row)
        method = validate(json.loads(row["retained"]))
        # This snapshot already selected the latest row for its fingerprint.
        if _fingerprint(method) != row["fingerprint"]:
            raise ValueError("Missing or damaged private method receipt.")
        yield method, _require_current(_validation(db, actor, method, row, check))


def pinned(db, actor, *, objective):
    """List only currently checked, explicitly kept methods for this objective."""
    return [method for method, _ in _pinned_checks(db, actor, objective=objective)]


def fork(db, actor, artifact, cases, *, name, purpose, objective, request_id, now):
    """Explicitly make a new, independently tested personal tool, eligible for export."""
    method = validate(artifact)
    if agent_skill.is_skill(method):
        raise ValueError("Compose a new skill from current tools.")
    tools._tests(cases, method["contract"])
    tools._plain(name, 72)
    tools._plain(purpose, 240)
    action, old = _begin(db, actor, objective, request_id, now, "fork", [method, name, purpose, cases])
    if old:
        return old
    _checked(db, actor, method, objective)
    if name == method["name"] or (tools.installed(db) and db.execute(
            "SELECT 1 FROM agent_tools WHERE author=? AND name=?", (actor, name)).fetchone()):
        raise ValueError("Choose a new local name for the fork.")
    return _register(db, action, dict(name=name, purpose=purpose, contract=method["contract"],
                                     source=method["source"], tests=cases), "authored")
