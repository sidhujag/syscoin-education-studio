"""Portable pure tools. Callers supply a trusted identity and a write transaction.

Only a successful private test activates a personal version. The independently
checked team pointer is separate. Artifacts never include a transferable grant.
"""
import json
import re
import time
import uuid

from . import agent_synthesis, agent_wasm as wasm, org_expenses, text_rules


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS agent_tools(
        id TEXT PRIMARY KEY, author TEXT NOT NULL, name TEXT NOT NULL,
        personal INTEGER NOT NULL DEFAULT 0, shared INTEGER NOT NULL DEFAULT 0,
        UNIQUE(author,name))""",
    """CREATE TABLE IF NOT EXISTS agent_tool_versions(
        tool TEXT NOT NULL, version INTEGER NOT NULL, parent INTEGER NOT NULL,
        manifest TEXT NOT NULL, digest TEXT NOT NULL, origin TEXT NOT NULL, created INTEGER NOT NULL,
        validation TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT NOT NULL DEFAULT '',
        evidence TEXT NOT NULL DEFAULT '', fallback INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(tool,version))""",
    """CREATE TABLE IF NOT EXISTS agent_tool_runs(
        ref TEXT PRIMARY KEY, actor TEXT NOT NULL, tool TEXT NOT NULL, version INTEGER NOT NULL,
        phase TEXT NOT NULL, signature TEXT NOT NULL, inputs TEXT NOT NULL, result TEXT NOT NULL,
        proof TEXT NOT NULL, created INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS agent_tool_runs_by_tool ON agent_tool_runs(tool,version)",
    """CREATE TABLE IF NOT EXISTS agent_tool_decisions(
        id INTEGER PRIMARY KEY, tool TEXT NOT NULL, version INTEGER NOT NULL, actor TEXT NOT NULL,
        decision TEXT NOT NULL, reason TEXT NOT NULL, digest TEXT NOT NULL,
        evidence TEXT NOT NULL, fallback INTEGER NOT NULL, created INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS agent_tool_audit ON agent_tool_decisions(tool,version)",
)
_JOIN = """SELECT t.*,v.* FROM agent_tools t JOIN agent_tool_versions v ON t.id=v.tool """
_KEY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,179}")
_ARTIFACT = {"name", "purpose", "contract", "source", "tests", "capabilities", "dependencies"}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_tools'").fetchone())


def install(db):
    for statement in _SCHEMA:
        db.execute(statement)


def _hosted(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_members'").fetchone())


def _actor(db, actor):
    if not isinstance(actor, str) or not _KEY.fullmatch(actor):
        raise ValueError("Choose an authenticated tool user.")
    if _hosted(db):
        from . import org_skills
        org_skills._member(db, actor)
    elif (db.execute("SELECT 1 FROM sqlite_master WHERE name='person'").fetchone()
          and not db.execute("SELECT 1 FROM person WHERE actor=?", (actor,)).fetchone()):
        raise ValueError("Choose the current local identity.")


def _reviewer(db, row):
    if _hosted(db):
        from . import org_skills
        who = org_skills._member(db, row["author"])
        return org_skills._reviewer(db, dict(row, sector=who["sector"]))
    return row["reviewer"]


def _plain(text, maximum, *, allow_empty=False):
    if (not isinstance(text, str) or len(text) > maximum or not (allow_empty or text.strip())
            or text_rules.CONTROLS.search(text) or text_rules.SECRET.search(text)
            or text_rules.INLINE_SECRET.search(text) or re.search(r"[\ud800-\udfff]", text)):
        raise ValueError("Use bounded text without credentials.")
    return text


def _tests(cases, contract, *, minimum=1):
    if type(cases) is not list or not minimum <= len(cases) <= wasm.LIMITS["cases"]:
        raise ValueError("Supply distinct test cases within the case limit.")
    hashes = []
    for case in cases:
        if type(case) is not dict or set(case) != {"input", "output"}:
            raise ValueError("Give input and expected output.")
        for key in ("input", "output"):
            wire = wasm.encode(case[key], contract[key], output=key == "output")
            _plain(wire, wasm.LIMITS["input_bytes"], allow_empty=True)
        hashes.append(wasm.digest(case["input"]))
    if len(set(hashes)) != len(hashes):
        raise ValueError("Use different inputs for each case.")
    return hashes


def _manifest(proposal):
    if type(proposal) is not dict or not set(proposal) <= _ARTIFACT:
        raise ValueError("Unknown tool fields.")
    spec = dict({"capabilities": [], "dependencies": []}, **proposal)
    if set(spec) != _ARTIFACT or spec["capabilities"] != [] or spec["dependencies"] != []:
        raise ValueError("Only self-contained tools with no permissions are supported.")
    _plain(spec["name"], 72)
    _plain(spec["purpose"], 240)
    _plain(spec["source"], wasm.LIMITS["source_bytes"])
    contract = spec["contract"]
    if (type(contract) is not dict or set(contract) != {"input", "output"}
            or any(t not in wasm.TYPES for t in contract.values())):
        raise ValueError("Use supported input and output types.")
    _tests(spec["tests"], contract)
    return dict(spec, abi=wasm.ABI, runtime="wasmtime==" + wasm.ENGINE, limits=wasm.LIMITS.copy())


def _verified(manifest, digest):
    if (type(manifest) is not dict or wasm.digest(manifest) != digest
            or manifest != _manifest({k: v for k, v in manifest.items() if k in _ARTIFACT})):
        raise ValueError("Tool version changed or needs a compatible engine.")
    return manifest


def _version(db, tool_id, version):
    if (type(tool_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", tool_id)
            or type(version) is not int or not 0 < version < 2**31 or not installed(db)):
        raise ValueError("Choose a tool version.")
    row = db.execute(_JOIN + "WHERE t.id=? AND v.version=?", (tool_id, version)).fetchone()
    if not row:
        raise ValueError("Tool unavailable.")
    manifest = _verified(json.loads(row["manifest"]), row["digest"])
    if manifest["name"] != row["name"]:
        raise ValueError("Tool identity changed.")
    return row, manifest


def _request(actor, objective, request_id, phase, payload):
    _plain(request_id, 512)
    _plain(objective, 4000)
    identity = [actor, request_id]
    if phase == "baseline":
        identity.append("baseline")  # Cannot collide with a caller-supplied operation ID.
    ref = "wasm:" + wasm.digest(identity)
    goal = objective if _KEY.fullmatch(objective) else org_expenses.objective_id(objective)
    return ref, wasm.digest([goal, phase, payload]), goal


def _cached(db, request):
    ref, signature, _ = request
    old = db.execute("SELECT * FROM agent_tool_runs WHERE ref=?", (ref,)).fetchone()
    if old:
        response = json.loads(old["result"])
        if old["signature"] != signature or wasm.digest(response) != old["proof"]:
            raise ValueError("That operation already has a different receipt.")
        return response


def _record(db, actor, now, request, phase, inputs, result):
    ref, signature, goal = request
    response = dict(result, usage_ref=ref)
    org_expenses.record(db, now, objective=goal, kind="tools", usage_ref=ref, actor=actor,
                        state="completed" if result["ok"] else "failed")
    db.execute("INSERT INTO agent_tool_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
               (ref, actor, result["id"], result["version"], phase, signature,
                wasm.canonical(inputs), wasm.canonical(response), wasm.digest(response), now))
    return response


def _measure(manifest, cases):
    # Neither the expected answers nor the evaluator run inside the guest.
    batch = wasm.run(manifest["source"], manifest["contract"], [c["input"] for c in cases])
    results = batch.pop("cases")
    failures = [r.get("error", "Unexpected result.") for r, c in zip(results, cases, strict=True)
                if "error" in r or r["value"] != c["output"]]
    return dict(batch, ok=not failures, error=next(iter(failures), ""), total=len(cases),
                passed=len(cases)-len(failures), fuel=sum(r.get("fuel", 0) for r in results),
                suite_sha256=wasm.digest(cases), observations_sha256=wasm.digest(results))


def _author(db, actor, proposal, origin, *, objective, request_id, now, retry_unavailable=False):
    _actor(db, actor)
    manifest = _manifest(proposal)
    digest = wasm.digest(manifest)
    name = manifest["name"]
    request = _request(actor, objective, request_id, "author", [origin, digest])
    install(db)
    interrupted = None
    while old := _cached(db, request):
        if not retry_unavailable or old.get("error") != wasm.UNAVAILABLE:
            return old
        # Only a new personal command may retry a missing runner. Keep the
        # original failure and give its successor a stable receipt of its own.
        interrupted = old
        request = _request(actor, objective, "retry/" + old["usage_ref"], "author", [origin, digest])
    tool = db.execute("SELECT * FROM agent_tools WHERE author=? AND name=?", (actor, name)).fetchone()
    tool_id = tool["id"] if tool else uuid.uuid4().hex
    parent = tool["personal"] if tool else 0
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM agent_tool_versions WHERE tool=?",
                         (tool_id,)).fetchone()[0]
    if interrupted:
        if interrupted["version"] != version-1 or interrupted["parent"] != parent:
            return dict(interrupted, historical=True)
        if not wasm.engine_path():
            return interrupted
    check = _measure(manifest, manifest["tests"])
    if not tool:
        db.execute("INSERT INTO agent_tools(id,author,name) VALUES(?,?,?)", (tool_id, actor, name))
    db.execute("""INSERT INTO agent_tool_versions
        (tool,version,parent,manifest,digest,origin,created,validation,state)
        VALUES(?,?,?,?,?,?,?,?,?)""", (tool_id, version, parent, wasm.canonical(manifest),
        digest, origin, now, wasm.canonical(check), "private" if check["ok"] else "failed"))
    if check["ok"]:
        db.execute("UPDATE agent_tools SET personal=? WHERE id=?", (version, tool_id))
    result = dict(check, id=tool_id, version=version, name=name, author=actor, digest=digest,
                  parent=parent, origin=origin)
    inputs = [wasm.digest(c["input"]) for c in manifest["tests"]]
    return _record(db, actor, now, request, "author", inputs, result)


def author(db, actor, proposal, *, objective, request_id, now, retry_unavailable=False):
    """Check an agent-written WAT implementation. Failed versions remain inspectable."""
    return _author(db, actor, proposal, "authored", objective=objective, request_id=request_id,
                   now=now, retry_unavailable=retry_unavailable)


def synthesize(db, actor, name, examples, *, objective, request_id, now, purpose=None,
               retry_unavailable=False):
    proposal = agent_synthesis.proposal(name, examples, purpose=purpose)
    return _author(db, actor, proposal, "examples-v1", objective=objective, request_id=request_id,
                   now=now, retry_unavailable=retry_unavailable)


def _log(db, row, actor, now, action, reason, *, evidence="", fallback=0):
    db.execute("""INSERT INTO agent_tool_decisions
        (tool,version,actor,decision,reason,digest,evidence,fallback,created) VALUES(?,?,?,?,?,?,?,?,?)""",
        (row["id"], row["version"], actor, action, _plain(reason, 480), row["digest"], evidence, fallback, now))


def submit(db, actor, tool_id, version, *, now, reviewer=None):
    """Share a candidate for checking. No other agent can run it yet."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    current = _reviewer(db, row)
    target = current if reviewer is None else reviewer
    if (row["author"] != actor or row["personal"] != version or row["state"] != "private"
            or not target or actor == target or _hosted(db) and target != current):
        raise ValueError("Submit your current private version to an independent reviewer.")
    _actor(db, target)
    db.execute("""UPDATE agent_tool_versions SET reviewer=?,state='pending',fallback=?
                  WHERE tool=? AND version=?""", (target, row["shared"], tool_id, version))
    _log(db, row, actor, now, "submit", "Independent review requested.", fallback=row["shared"])
    return target


def _supported(db, row, now):
    """Recheck the original grant even on the ordinary hosted worker path."""
    if not _hosted(db):
        return True
    from . import org_reference_sources
    item = {"id": row["id"], "revision": row["version"]}
    if (org_reference_sources.hidden(db, "wasm", item)
            or row["evidence"] and org_reference_sources.hidden(db, "wasm-check", item)):
        return False
    if row["origin"] != "transfer":
        return True
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_portable_operations'").fetchone():
        return False
    return bool(db.execute("""SELECT 1 FROM org_portable_operations o JOIN org_portable_access a
        ON a.actor=o.actor AND a.identity=o.identity AND a.revision=o.revision
        WHERE o.actor=? AND o.kind='tool' AND o.state='shared' AND a.expires>?
          AND 'tool' IN (SELECT value FROM json_each(a.kinds))
          AND json_extract(o.receipt,'$.id')=? AND json_extract(o.receipt,'$.version')=?
          AND json_extract(o.receipt,'$.digest')=?""",
        (row["author"], int(time.time()) if now is None else now, row["id"], row["version"], row["digest"])).fetchone())


def _independent(db, row, actor, now):
    _actor(db, actor)
    _actor(db, row["author"])
    if (not _supported(db, row, now) or actor == row["author"] or actor != row["reviewer"] or actor != _reviewer(db, row)
            or row["shared"] != row["fallback"] or row["personal"] != row["version"]):
        raise ValueError("This review is no longer current.")


def evaluate(db, actor, tool_id, version, cases, *, objective, request_id, now):
    """One independent holdout per candidate. Keep the raw suite out of shared history."""
    row, manifest = _version(db, tool_id, version)
    _actor(db, actor)
    inputs = _tests(cases, manifest["contract"], minimum=2)
    request = _request(actor, objective, request_id, "review", [tool_id, version, row["digest"], cases])
    if old := _cached(db, request):
        return old
    _independent(db, row, actor, now)
    if row["state"] != "pending":
        raise ValueError("Choose a pending independent review.")
    seen = {h for r in db.execute("SELECT inputs FROM agent_tool_runs WHERE tool=?", (tool_id,))
            for h in json.loads(r[0])}
    # A portable restore need not copy run or approval records.
    for prior, in db.execute("SELECT manifest FROM agent_tool_versions WHERE tool=?", (tool_id,)):
        seen.update(wasm.digest(t["input"]) for t in json.loads(prior)["tests"])
    if seen.intersection(inputs):
        raise ValueError("Supply previously unseen cases.")
    check = _measure(manifest, cases)
    if row["fallback"] and _active(db, tool_id, row["fallback"], now):
        prior, old_manifest = _version(db, tool_id, row["fallback"])
        if old_manifest["contract"] == manifest["contract"]:
            comparison = _measure(old_manifest, cases)
            baseline = dict(comparison, id=tool_id, version=prior["version"], digest=prior["digest"])
            base_request = _request(actor, objective, "comparison:" + request[0], "baseline",
                                    [tool_id, version, prior["digest"], cases])
            check["baseline"] = _record(db, actor, now, base_request, "baseline", inputs, baseline)
    result = _record(db, actor, now, request, "review", inputs,
                     dict(check, id=tool_id, version=version, digest=row["digest"]))
    state = "checked" if check["ok"] else "rejected"
    db.execute("UPDATE agent_tool_versions SET state=?,evidence=? WHERE tool=? AND version=?",
               (state, request[0], tool_id, version))
    _log(db, row, actor, now, state, check["error"] or "All unseen cases matched.",
         evidence=wasm.digest(result), fallback=row["fallback"])
    if not result["ok"]:
        db.execute("UPDATE agent_tools SET personal=? WHERE id=?",
                   (_fallback(db, row, now, shared=False), tool_id))
    return result


def _proof(db, row):
    trial = db.execute("""SELECT * FROM agent_tool_runs WHERE ref=? AND actor=? AND phase='review'
                          AND tool=? AND version=?""",
                       (row["evidence"], row["reviewer"], row["id"], row["version"])).fetchone()
    if not trial:
        return None
    result = json.loads(trial["result"])
    validation = json.loads(row["validation"])
    if (not result["ok"] or result["digest"] != row["digest"] or not validation["ok"]
            or result["module_sha256"] != validation["module_sha256"]
            or result["total"] < 2 or result["passed"] != result["total"]
            or wasm.digest(result) != trial["proof"]):
        return None
    return trial["proof"]


def approve(db, actor, tool_id, version, *, now, reason):
    row, _ = _version(db, tool_id, version)
    _independent(db, row, actor, now)
    proof = _proof(db, row)
    if row["state"] != "checked" or not proof:
        raise ValueError("A passing independent evaluation is required.")
    _log(db, row, actor, now, "approve", reason, evidence=proof, fallback=row["fallback"])
    db.execute("UPDATE agent_tool_versions SET state='approved' WHERE tool=? AND version=?",
               (tool_id, version))
    db.execute("UPDATE agent_tools SET shared=? WHERE id=?", (version, tool_id))
    return version


def _approved(db, row, now):
    if row["state"] != "approved" or not _supported(db, row, now):
        return False
    try:
        _actor(db, row["author"])
        _actor(db, row["reviewer"])
        if row["reviewer"] == row["author"] or row["reviewer"] != _reviewer(db, row):
            return False
        proof = _proof(db, row)
    except (ValueError, KeyError, TypeError):
        return False
    return bool(proof and db.execute("""SELECT 1 FROM agent_tool_decisions WHERE tool=? AND version=?
        AND actor=? AND digest=? AND evidence=? AND fallback=? AND decision='approve'""",
        (row["id"], row["version"], row["reviewer"], row["digest"], proof, row["fallback"])).fetchone())


def _active(db, tool_id, version, now):
    try:
        row, _ = _version(db, tool_id, version)
        return row["shared"] == version and _approved(db, row, now)
    except ValueError:
        return False


def _fallback(db, row, now, *, shared):
    key = "fallback" if shared else "parent"
    while 0 < row[key] < row["version"]:
        try:
            row, _ = _version(db, row["id"], row[key])
        except ValueError:
            break
        if (_approved(db, row, now) if shared else
                _supported(db, row, now) and row["state"] not in ("failed", "withdrawn", "rejected", "rolled_back")):
            return row["version"]
    return 0  # Disabled is always a safe rollback target.


def rollback(db, actor, tool_id, version, *, now, reason):
    """Revert the currently active release, never select an arbitrary version."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    if actor not in (row["author"], row["reviewer"]):
        raise ValueError("Only the author or assigned reviewer may roll back a tool.")
    public = row["shared"] == version
    personal = row["personal"] == version
    if not public and not (personal and actor == row["author"]):
        raise ValueError("Choose the active version.")
    target = _fallback(db, row, now, shared=public)
    _log(db, row, actor, now, "rollback", reason, fallback=target)
    db.execute("UPDATE agent_tool_versions SET state='rolled_back' WHERE tool=? AND version=?",
               (tool_id, version))
    db.execute("UPDATE agent_tools SET shared=?,personal=? WHERE id=?",
               (target if public else row["shared"],
                _fallback(db, row, now, shared=False) if personal else row["personal"], tool_id))
    return target


def withdraw(db, actor, tool_id, version, *, now, reason):
    """Revoke evidence immediately. Future rollbacks also skip this version."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    if actor not in (row["author"], row["reviewer"]):
        raise ValueError("Only the author or assigned reviewer may withdraw this evidence.")
    if row["state"] != "withdrawn":
        _log(db, row, actor, now, "withdraw", reason, evidence=row["evidence"])
        db.execute("UPDATE agent_tool_versions SET state='withdrawn' WHERE tool=? AND version=?",
                   (tool_id, version))
        db.execute("UPDATE agent_tools SET shared=?,personal=? WHERE id=?",
                   (_fallback(db, row, now, shared=True) if row["shared"] == version else row["shared"],
                    _fallback(db, row, now, shared=False) if row["personal"] == version else row["personal"],
                    tool_id))


def _card(row, manifest, shared):
    return dict(id=row["id"], version=row["version"], digest=row["digest"], author=row["author"],
                name=row["name"], purpose=manifest["purpose"], contract=manifest["contract"],
                abi=manifest["abi"], shared=shared, capabilities=manifest["capabilities"])


def _available(db, actor, row, shared_only, now):
    if row["shared"] == row["version"] and _approved(db, row, now):
        return "shared"
    if (not shared_only and actor == row["author"] and row["personal"] == row["version"]
            and row["state"] in ("private", "pending", "checked", "approved") and _supported(db, row, now)):
        return "personal"
    return None


def discover(db, actor, query="", *, shared_only=False, now=None):
    """Only approved active versions leave an author's private inventory."""
    _actor(db, actor)
    if not installed(db):
        return []
    terms = set(re.findall(r"[^\W_]+", query.casefold()[:4096]))
    matches = []
    for item in db.execute(_JOIN + """WHERE v.version=t.shared OR
                             (v.version=t.personal AND t.author=? AND NOT ?)
                             ORDER BY v.created DESC,v.version DESC,t.id""", (actor, shared_only)):
        try:
            row, manifest = _version(db, item["id"], item["version"])
            if not (scope := _available(db, actor, row, shared_only, now)):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        topic = " ".join([row["name"], manifest["purpose"], row["id"]]).casefold()
        score = len(terms.intersection(re.findall(r"[^\W_]+", topic)))
        if not terms or score:
            matches.append((score, _card(row, manifest, scope == "shared")))
    return [card for _, card in sorted(matches, key=lambda pair: -pair[0])]


def versions(db, actor, *, review=False, now=None):
    """Return scoped status and aggregate tests only, never someone's examples."""
    _actor(db, actor)
    if not installed(db):
        return []
    selector = "v.reviewer=? AND v.state IN ('pending','checked')" if review else "t.author=?"
    cards = []
    for row in db.execute(_JOIN + "WHERE " + selector + " ORDER BY v.created DESC,v.version DESC", (actor,)):
        try:
            row, manifest = _version(db, row["id"], row["version"])
            if not _supported(db, row, now):
                continue
            if review:
                _independent(db, row, actor, now)
        except ValueError:
            continue
        check = json.loads(row["validation"])
        card = _card(row, manifest, row["shared"] == row["version"] and _approved(db, row, now))
        card.update(state=row["state"], parent=row["parent"], rollback=row["fallback"],
                    reviewer=row["reviewer"], tested=check["total"], passed=check["passed"],
                    personal=row["personal"] == row["version"], created=row["created"])
        if not check["ok"]:
            card["error"] = check["error"]
        if row["evidence"] and (trial := db.execute("SELECT result FROM agent_tool_runs WHERE ref=?",
                                                   (row["evidence"],)).fetchone()):
            result = json.loads(trial[0])
            metrics = ("ok", "total", "passed", "error", "elapsed_ns", "fuel")
            card["evaluation"] = {k: result[k] for k in metrics}
            if "baseline" in result:
                card["evaluation"]["baseline"] = {k: result["baseline"][k] for k in ("version", *metrics)}
        cards.append(card)
    return cards


def execute(db, actor, tool_id, version, value, *, objective, request_id, now, shared_only=False):
    """A caller provides plain data. There are no host handles or effectful operations."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if not _available(db, actor, row, shared_only, now):
        raise ValueError("This tool is unavailable or no longer approved.")
    text = wasm.encode(value, manifest["contract"]["input"])
    _plain(text, wasm.LIMITS["input_bytes"], allow_empty=True)
    request = _request(actor, objective, request_id, "run", [tool_id, version, row["digest"], value])
    if old := _cached(db, request):
        return old
    batch = wasm.run(manifest["source"], manifest["contract"], [value])
    result, = batch.pop("cases")
    if batch["module_sha256"] != json.loads(row["validation"])["module_sha256"]:
        result = {"error": result.get("error", "Compiled tool differs from its tested version.")}
    if "value" in result:
        try:
            _plain(wasm.encode(result["value"], manifest["contract"]["output"], output=True),
                   wasm.LIMITS["output_bytes"], allow_empty=True)
        except ValueError:
            result = {"error": "Output contains unsupported private material."}
    response = dict(result, **batch, ok="value" in result, id=tool_id, version=version, digest=row["digest"])
    return _record(db, actor, now, request, "run", [wasm.digest(value)], response)


def result(db, actor, usage_ref, *, now=None):
    """Recover only the caller's own receipt while that implementation is current."""
    _actor(db, actor)
    if installed(db) and (job := db.execute(
            "SELECT * FROM agent_tool_runs WHERE ref=? AND actor=? AND phase='run'",
            (usage_ref, actor)).fetchone()):
        row, _ = _version(db, job["tool"], job["version"])
        receipt = json.loads(job["result"])
        if (wasm.digest(receipt) == job["proof"] and row["digest"] == receipt["digest"]
                and _available(db, actor, row, False, now)):
            return receipt
    raise ValueError("This result is unavailable.")


def implementation(db, actor, tool_id, version, *, now=None):
    """An author can inspect a failed experiment without activating it."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if row["author"] != actor or row["state"] == "withdrawn" or not _supported(db, row, now):
        raise ValueError("Choose your own current implementation.")
    return dict(manifest=manifest, digest=row["digest"])


def publish(db, actor, tool_id, version, *, now=None):
    """Select one artifact for the connector. This does not confer shared access."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if row["author"] != actor or not _available(db, actor, row, False, now):
        raise ValueError("Choose your own tested tool.")
    return dict(manifest=manifest, digest=row["digest"])


def import_candidate(db, actor, data, *, objective, request_id, now):
    """A selected transfer is always retested locally under the receiving identity."""
    if type(data) is not dict or set(data) != {"manifest", "digest"}:
        raise ValueError("Only a selected artifact may be transferred.")
    manifest = _verified(data["manifest"], data["digest"])
    return _author(db, actor, {k: manifest[k] for k in _ARTIFACT}, "transfer",
                   objective=objective, request_id=request_id, now=now)


def export_state(db, actor):
    """Private artifacts and author evaluations only. Studio is never a personal backup."""
    _actor(db, actor)
    data = {"format": 1, "author": actor, "versions": [], "receipts": []}
    if not installed(db) or _hosted(db):
        return data
    for row in db.execute(_JOIN + "WHERE t.author=? ORDER BY t.id,v.version", (actor,)):
        manifest = _verified(json.loads(row["manifest"]), row["digest"])
        status = row["state"] if row["state"] in ("failed", "rolled_back", "withdrawn", "rejected") else "private"
        data["versions"].append(dict(id=row["id"], version=row["version"], parent=row["parent"],
            personal=row["personal"] == row["version"], origin=row["origin"], created=row["created"],
            state=status, digest=row["digest"], manifest=manifest, validation=json.loads(row["validation"])))
    for receipt in db.execute("""SELECT r.* FROM agent_tool_runs r JOIN agent_tools t ON r.tool=t.id
            WHERE r.actor=? AND t.author=r.actor AND r.phase IN ('run','author') ORDER BY r.rowid""", (actor,)):
        data["receipts"].append(dict(phase=receipt["phase"], signature=receipt["signature"],
            inputs=json.loads(receipt["inputs"]), result=json.loads(receipt["result"]),
            proof=receipt["proof"], created=receipt["created"]))
    return data


def restore_state(db, actor, data):
    """No evaluation, trust import, member creation or external effect during restore."""
    _actor(db, actor)
    if (_hosted(db) or type(data) is not dict or set(data) != {"format", "author", "versions", "receipts"}
            or type(data["receipts"]) is not list or data["format"] != 1 or data["author"] != actor or type(data["versions"]) is not list):
        raise ValueError("Choose the agent's own private tool archive.")
    install(db)
    if db.execute("SELECT 1 FROM agent_tools WHERE author=?", (actor,)).fetchone():
        raise ValueError("Restore into an empty inventory.")
    for item in data["versions"]:
        if type(item) is not dict or set(item) != {"id", "version", "parent", "personal", "origin",
                "created", "state", "digest", "manifest", "validation"}:
            raise ValueError("Unrecognized personal tool record.")
        manifest = _verified(item["manifest"], item["digest"])
        tool_id, version, parent = item["id"], item["version"], item["parent"]
        check = item["validation"]
        if (type(tool_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", tool_id)
                or type(parent) is not int or type(version) is not int or not 0 <= parent < version < 2**31
                or type(item["personal"]) is not bool or type(item["created"]) is not int
                or item["state"] not in ("private", "failed", "rolled_back", "withdrawn", "rejected")
                or item["origin"] not in ("authored", "examples-v1", "transfer")
                or type(check) is not dict or check.get("suite_sha256") != wasm.digest(manifest["tests"])
                or check.get("total") != len(manifest["tests"])
                or item["state"] == "private" and (check.get("ok") is not True or not check.get("module_sha256"))
                or item["personal"] and item["state"] != "private"):
            raise ValueError("Invalid tool version or validation.")
        if version == 1:
            db.execute("INSERT INTO agent_tools(id,author,name) VALUES(?,?,?)", (tool_id, actor, manifest["name"]))
        existing = db.execute("""SELECT count(*) FROM agent_tool_versions v JOIN agent_tools t ON t.id=v.tool
            WHERE t.author=? AND t.id=? AND t.name=?""", (actor, tool_id, manifest["name"])).fetchone()[0]
        if existing != version-1:
            raise ValueError("The archive must include each previous version.")
        db.execute("""INSERT INTO agent_tool_versions
            (tool,version,parent,manifest,digest,origin,created,validation,state) VALUES(?,?,?,?,?,?,?,?,?)""",
            (tool_id, version, parent, wasm.canonical(manifest), item["digest"], item["origin"],
             item["created"], wasm.canonical(check), item["state"]))
        if item["personal"] and not db.execute(
                "UPDATE agent_tools SET personal=? WHERE id=? AND personal=0", (version, tool_id)).rowcount:
            raise ValueError("Choose only one private head.")
    # A crash between a tool receipt and its local task checkpoint must not
    # turn an archive retry into a new experiment or a second execution.
    for item in data["receipts"]:
        if type(item) is not dict or set(item) != {"phase", "signature", "inputs", "result", "proof", "created"}:
            raise ValueError("Invalid tool receipt.")
        result = item["result"]
        if (item["phase"] not in ("run", "author") or type(result) is not dict
                or type(item["created"]) is not int or not isinstance(item["signature"], str)
                or not re.fullmatch("[0-9a-f]{64}", item["signature"])
                or type(item["inputs"]) is not list or not 1 <= len(item["inputs"]) <= wasm.LIMITS["cases"]
                or any(type(k) is not str or not re.fullmatch("[0-9a-f]{64}", k) for k in item["inputs"])
                or wasm.digest(result) != item["proof"] or type(result.get("usage_ref")) is not str
                or not re.fullmatch(r"wasm:[0-9a-f]{64}", result["usage_ref"])):
            raise ValueError("Invalid personal tool receipt or digest.")
        row, manifest = _version(db, result.get("id"), result.get("version"))
        if row["author"] != actor or row["digest"] != result.get("digest"):
            raise ValueError("Tool receipt refers to another artifact.")
        if item["phase"] == "run" and result.get("ok"):
            wasm.encode(result.get("value"), manifest["contract"]["output"], output=True)
        db.execute("INSERT INTO agent_tool_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (result["usage_ref"], actor, row["id"], row["version"], item["phase"], item["signature"],
             wasm.canonical(item["inputs"]), wasm.canonical(result), item["proof"], item["created"]))
