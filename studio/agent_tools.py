"""Portable pure tools. Callers supply a trusted identity and a write transaction.

Revisions must preserve earlier cases. Once a tool has a team release,
its replacement stays a draft until independent approval. Artifacts never
include a transferable grant or a reviewer's cases.
"""
import json
import re
import uuid

from . import agent_synthesis, agent_wasm as wasm, client_expenses, text_rules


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
    # Private evaluator data. Never include in manifests, receipts, search,
    # inspection, personal exports or connector transfers.
    """CREATE TABLE IF NOT EXISTS agent_tool_holdouts(
        ref TEXT PRIMARY KEY, cases TEXT NOT NULL)""",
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


def _version_key(tool_id, version):
    return (type(tool_id) is str and bool(re.fullmatch(r"[0-9a-f]{32}", tool_id))
            and type(version) is int and 0 < version < 2**31)


def _checked_version(row):
    if not row:
        raise ValueError("Tool unavailable.")
    if not _version_key(row["id"], row["version"]):
        raise ValueError("Choose a tool version.")
    manifest = _verified(json.loads(row["manifest"]), row["digest"])
    if manifest["name"] != row["name"]:
        raise ValueError("Tool identity changed.")
    return row, manifest


def _version(db, tool_id, version):
    if not _version_key(tool_id, version) or not installed(db):
        raise ValueError("Choose a tool version.")
    return _checked_version(db.execute(_JOIN + "WHERE t.id=? AND v.version=?", (tool_id, version)).fetchone())


def _request(actor, objective, request_id, phase, payload):
    _plain(request_id, 512)
    _plain(objective, 4000)
    identity = [actor, request_id]
    if phase in ("baseline", "regression", "transfer"):
        identity.append(phase)  # Cannot collide with a caller-supplied operation ID.
    ref = "wasm:" + wasm.digest(identity)
    goal = objective if _KEY.fullmatch(objective) else client_expenses.objective_id(objective)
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
    # The candidate can pass the fresh examples and fail its separately
    # metered regression batch. Only the latter invocation failed.
    client_expenses.record(db, now, objective=goal, kind="tools", usage_ref=ref, actor=actor,
                        state="completed" if result.get("fresh_ok", result["ok"]) else "failed")
    db.execute("INSERT INTO agent_tool_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
               (ref, actor, result["id"], result["version"], phase, signature,
                wasm.canonical(inputs), wasm.canonical(response), wasm.digest(response), now))
    return response


def _measure(manifest, cases, *, unavailable=False, defer_unavailable=False):
    # Neither the expected answers nor the evaluator run inside the guest.
    # A matching practice candidate may already have established that the
    # runner cannot start. Preserve the failed author receipt without trying
    # another guest or treating a later engine appearance as a new method.
    batch = (dict(cases=[dict(error=wasm.UNAVAILABLE) for _ in cases],module_sha256="",elapsed_ns=0)
             if unavailable else wasm.run(manifest["source"], manifest["contract"], [c["input"] for c in cases],
                                          defer_unavailable=defer_unavailable))
    results = batch.pop("cases")
    failures = [r.get("error", "Unexpected result.") for r, c in zip(results, cases, strict=True)
                if "error" in r or r["value"] != c["output"]]
    return dict(batch, ok=not failures, error=next(iter(failures), ""), total=len(cases),
                passed=len(cases)-len(failures), fuel=sum(r.get("fuel", 0) for r in results),
                suite_sha256=wasm.digest(cases), observations_sha256=wasm.digest(results))


def _independent_trial(db, row):
    """The fresh-case receipt also identifies a pre-upgrade reviewer's exact suite."""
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
    return trial


def _review_cases(db, row, manifest, cases=None):
    """Only the exact labelled holdout in the independent receipt may be replayed."""
    if cases is None:
        available = db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_tool_holdouts'").fetchone()
        saved = available and db.execute("SELECT cases FROM agent_tool_holdouts WHERE ref=?",
                                         (row["evidence"],)).fetchone()
        if not saved:
            raise ValueError("Restore the original review cases before replacing this release.")
        cases = json.loads(saved[0])
    hashes = _tests(cases, manifest["contract"], minimum=2)
    trial = _independent_trial(db, row)
    if (not trial or json.loads(trial["inputs"]) != hashes
            or json.loads(trial["result"])["suite_sha256"] != wasm.digest(cases)):
        raise ValueError("The original independent cases do not match the receipt.")
    return cases


def restore_review_cases(db, actor, tool_id, version, cases, *, now):
    """Recover a pre-upgrade suite from the original reviewer, without granting an approval."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if (actor == row["author"] or actor != row["reviewer"] or actor != _reviewer(db, row)
            or row["state"] not in ("checked", "approved") or not _supported(db, row, now)):
        raise ValueError("Choose a current review of your own.")
    _review_cases(db, row, manifest, cases)
    install(db)
    db.execute("""INSERT INTO agent_tool_holdouts VALUES(?,?)
                  ON CONFLICT(ref) DO UPDATE SET cases=excluded.cases""",
               (row["evidence"], wasm.canonical(cases)))


def _history_cases(db, tool_id, prior, contract, now, *, version_at, supported, review_cases):
    """Keep every distinct case on the retained lineage, including older private ancestors."""
    pending, visited, known = [prior], set(), {}
    while pending:
        version = pending.pop()
        if not version or version in visited:
            continue
        visited.add(version)
        row, manifest = version_at(db, tool_id, version)
        if not all(0 <= row[key] < version for key in ("parent", "fallback")):
            raise ValueError("Invalid tool lineage.")
        pending.extend([row["parent"], row["fallback"]])
        if row["state"] in ("withdrawn", "rolled_back"):
            continue
        if manifest["contract"] != contract:
            raise ValueError("Use a separate tool name for a different contract.")
        if not supported(db, row, now) or not json.loads(row["validation"])["ok"]:
            raise ValueError("Earlier tool evidence is unavailable.")
        cases = manifest["tests"]
        if row["state"] == "approved":
            cases = cases + review_cases(db, row, manifest)
        for case in cases:
            known[wasm.digest(case)] = case
    return list(known.values())


def _history(db, tool_id, prior, contract, now):
    return _history_cases(db, tool_id, prior, contract, now, version_at=_version,
                          supported=_supported, review_cases=_review_cases)


def _regression_batches(db, actor, now, request, tool_id, version, manifest, prior, check, *,
                        cases=None, history, measure, request_for, record):
    """Charge each bounded batch once. Keep blind and regression scores distinct."""
    summary = dict(version=prior, ok=False, passed=0, total=0, fuel=0, elapsed_ns=0,
                   error="", usage_refs=[])
    check.update(fresh_ok=check["ok"], regression=summary)
    try:
        if cases is None:
            cases = history(db, tool_id, prior, manifest["contract"], now)
    except (ValueError, KeyError, TypeError) as exc:
        summary["error"] = str(exc) if type(exc) is ValueError else "Earlier tool evidence is unavailable."
    else:
        summary.update(suite_sha256=wasm.digest(cases), total=len(cases))
        size = wasm.LIMITS["cases"]
        digest = wasm.digest(manifest)
        for offset in range(0, len(cases), size):
            batch = cases[offset:offset+size]
            trial = measure(manifest, batch)
            if trial["module_sha256"] != check["module_sha256"]:
                trial.update(ok=False, error=trial["error"] or "Compiled tool changed during testing.")
            operation = request_for(actor, request[2], f"{request[0]}:{offset}", "regression",
                                 [tool_id, version, digest, prior, batch])
            result = record(db, actor, now, operation, "regression", [wasm.digest(c["input"]) for c in batch],
                             dict(trial, id=tool_id, version=version, digest=digest, prior=prior))
            summary["usage_refs"].append(result["usage_ref"])
            for key in ("passed", "fuel", "elapsed_ns"):
                summary[key] += trial[key]
            if not trial["ok"]:
                summary["error"] = summary["error"] or trial["error"]
        summary["ok"] = bool(cases) and not summary["error"] and summary["passed"] == len(cases)
    if not summary["ok"]:
        check["ok"] = False
        reason = summary["error"] or "No previous cases available."
        if summary["total"] and reason != wasm.UNAVAILABLE:
            reason = f"Matched {summary['passed']}/{summary['total']} previous cases. " + reason
        check["error"] = reason


def _regress(db, actor, now, request, tool_id, version, manifest, prior, check, *, cases=None):
    return _regression_batches(db, actor, now, request, tool_id, version, manifest, prior, check,
                               cases=cases, history=_history, measure=_measure,
                               request_for=_request, record=_record)


def author_batches(db, actor, name, contract, now):
    """Batch bound and optional exact private suite for this writer only."""
    install(db)
    tool = db.execute("SELECT * FROM agent_tools WHERE author=? AND name=?", (actor, name)).fetchone()
    if not tool or tool["shared"] or not tool["personal"]:
        return 1, None
    try:
        cases = _history(db, tool["id"], tool["personal"], contract, now)
    except (ValueError, KeyError, TypeError):
        # _regress rejects unavailable history without dispatching a batch.
        return 1, None
    size = wasm.LIMITS["cases"]
    checked = None if _hosted(db) else (tool["id"], tool["personal"], contract, cases)
    return 1 + (len(cases) + size - 1) // size, checked


def _author(db, actor, proposal, origin, *, objective, request_id, now, retry_unavailable=False,
            unavailable=False, defer_unavailable=False, checked_history=None):
    _actor(db, actor)
    manifest = _manifest(proposal)
    digest = wasm.digest(manifest)
    name = manifest["name"]
    request = _request(actor, objective, request_id, "author", [origin, digest])
    install(db)
    interrupted = None
    while old := _cached(db, request):
        if unavailable or not retry_unavailable or old.get("error") != wasm.UNAVAILABLE:
            return old
        # Only a new personal command may retry a missing runner. Keep the
        # original failure and give its successor a stable receipt of its own.
        interrupted = old
        request = _request(actor, objective, "retry/" + old["usage_ref"], "author", [origin, digest])
    tool = db.execute("SELECT * FROM agent_tools WHERE author=? AND name=?", (actor, name)).fetchone()
    tool_id = tool["id"] if tool else uuid.uuid4().hex
    parent = (tool["shared"] or tool["personal"]) if tool else 0
    cases = None
    if checked_history is not None:
        key, previous, contract, cases = checked_history
        if (tool_id, parent, manifest["contract"]) != (key, previous, contract):
            raise ValueError("The selected method changed. Review it again.")
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM agent_tool_versions WHERE tool=?",
                         (tool_id,)).fetchone()[0]
    if interrupted:
        if interrupted["version"] != version-1 or interrupted["parent"] != parent:
            return dict(interrupted, historical=True)
        if not wasm.engine_path():
            return interrupted
    # A receiving Studio has only been asked to *submit* this program.
    # Defer every run and do not install it on the author's hosted seat.
    deferred = origin == "transfer" and _hosted(db)
    if deferred:
        check = dict(ok=None, total=None, passed=None, draft_for=tool["shared"] if tool else 0)
    else:
        check = _measure(manifest, manifest["tests"], unavailable=unavailable,
                         defer_unavailable=defer_unavailable)
    if check["ok"] and tool and tool["shared"]:
        # Freeze this proposal without making it callable, even by the author.
        # The reviewer owns the replay and sees the independent scores.
        check["draft_for"] = tool["shared"]
    elif check["ok"] and parent:
        _regress(db, actor, now, request, tool_id, version, manifest, parent, check, cases=cases)
        if check["ok"]:
            # Passing simple examples cannot silently retire a verified
            # source-boundary contract on an active private reader. A new
            # reader must still prove its own executable selectors.
            prior, prior_manifest = _version(db, tool_id, parent)
            if _card(prior, prior_manifest, False).get("reader"):
                candidate = _card(dict(id=tool_id, version=version, digest=digest, author=actor,
                                       name=name, origin=origin), manifest, False)
                if not candidate.get("reader"):
                    check.update(ok=False, error="The revised reader cannot establish its input boundaries. "
                                                "Verify a reader or choose a separate tool name.")
    if not tool:
        db.execute("INSERT INTO agent_tools(id,author,name) VALUES(?,?,?)", (tool_id, actor, name))
    db.execute("""INSERT INTO agent_tool_versions
        (tool,version,parent,manifest,digest,origin,created,validation,state)
        VALUES(?,?,?,?,?,?,?,?,?)""", (tool_id, version, parent, wasm.canonical(manifest),
        digest, origin, now, wasm.canonical(check), "private" if deferred or check["ok"] else "failed"))
    if deferred:
        return dict(id=tool_id, version=version, digest=digest, deferred=True)
    if check["ok"] and not check.get("draft_for"):
        db.execute("UPDATE agent_tools SET personal=? WHERE id=?", (version, tool_id))
    result = dict(check, id=tool_id, version=version, name=name, author=actor, digest=digest,
                  parent=parent, origin=origin)
    inputs = [wasm.digest(c["input"]) for c in manifest["tests"]]
    return _record(db, actor, now, request, "author", inputs, result)


def author(db, actor, proposal, *, objective, request_id, now, retry_unavailable=False,
           defer_unavailable=False):
    """Check an agent-written WAT implementation. Failed versions remain inspectable."""
    return _author(db, actor, proposal, "authored", objective=objective, request_id=request_id,
                   now=now, retry_unavailable=retry_unavailable, defer_unavailable=defer_unavailable)


def _revise(db, actor, proposal, card, *, objective, request_id, now):
    """Validate the selected revision and labels before any guest can start."""
    from .agent_store import digest
    name, contract = proposal["name"], proposal["contract"]
    if card["name"] != name or card["contract"] != contract:
        raise ValueError("A revision must keep the selected name and types.")
    prior = publish(db, actor, card["id"], card["version"], now=now)
    if (prior["digest"] != card["digest"] or prior["manifest"]["name"] != name
            or prior["manifest"]["contract"] != contract):
        raise ValueError("The selected method changed. Review it again.")
    previous = _history(db, card["id"], card["version"], contract, now)
    by_input = {digest(test["input"]): test for test in proposal["tests"]}
    for test in previous:
        if by_input.setdefault(digest(test["input"]), test) != test:
            raise ValueError("A revision cannot silently change an existing expected result.")
    # Only this internal private write preflight can supply a checked suite.
    # The isolated guest has no database access; other paths validate fresh.
    checked = (None if card.get("shared") or _hosted(db) else
               (card["id"], card["version"], contract, previous))
    result = _author(db, actor, proposal, "authored", objective=objective, request_id=request_id,
                     now=now, defer_unavailable=True, checked_history=checked)
    return result, len(by_input) - len(previous)


def synthesize(db, actor, name, examples, *, objective, request_id, now, purpose=None,
               retry_unavailable=False, unavailable=False):
    proposal = agent_synthesis.proposal(name, examples, purpose=purpose)
    return _author(db, actor, proposal, "examples-v1", objective=objective, request_id=request_id,
                   now=now, retry_unavailable=retry_unavailable, unavailable=unavailable)


def _log(db, row, actor, now, action, reason, *, evidence="", fallback=0):
    db.execute("""INSERT INTO agent_tool_decisions
        (tool,version,actor,decision,reason,digest,evidence,fallback,created) VALUES(?,?,?,?,?,?,?,?,?)""",
        (row["id"], row["version"], actor, action, _plain(reason, 480), row["digest"], evidence, fallback, now))


def _passed(summary, prior):
    return (isinstance(summary, dict) and summary.get("ok") is True and summary.get("version") == prior
            and bool(summary.get("suite_sha256")) and type(summary.get("total")) is int
            and summary["total"] > 0 and summary.get("passed") == summary["total"])


def _private_ready(db, row, now):
    check = json.loads(row["validation"])
    if not check["ok"] or check.get("draft_for"):
        return False
    if not row["parent"]:
        return True
    if "regression" in check:
        return _passed(check["regression"], row["parent"])
    # Older typed revisions merged prior cases into their own tests. A
    # receipt for a disjoint suite cannot establish backward compatibility.
    manifest = json.loads(row["manifest"])
    try:
        earlier = _history(db, row["id"], row["parent"], manifest["contract"], now)
    except (KeyError, TypeError, ValueError):
        return False
    return bool(earlier) and all(c in manifest["tests"] for c in earlier)


def _current_proposal(db, row, now):
    if not row["shared"] and row["personal"] == row["version"]:
        return _private_ready(db, row, now)
    return (row["shared"] == json.loads(row["validation"]).get("draft_for")
            and (row["shared"] or row["personal"]) == row["parent"]
            and not db.execute("""SELECT 1 FROM agent_tool_versions WHERE tool=? AND version>?
                                  AND state!='failed'""", (row["id"], row["version"])).fetchone())


def submit(db, actor, tool_id, version, *, now, reviewer=None):
    """Share a candidate for checking. No other agent can run it yet."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    current = _reviewer(db, row)
    target = current if reviewer is None else reviewer
    if (row["author"] != actor or not _current_proposal(db, row, now) or row["state"] != "private"
            or not target or actor == target or _hosted(db) and target != current):
        raise ValueError("Submit your current private version to an independent reviewer.")
    _actor(db, target)
    if _hosted(db):
        from . import org_skills
        org_skills.submit_portable(db, row)
    db.execute("""UPDATE agent_tool_versions SET reviewer=?,state='pending',fallback=?
                  WHERE tool=? AND version=?""", (target, row["shared"], tool_id, version))
    _log(db, row, actor, now, "submit", "Independent review requested.", fallback=row["shared"])
    return target


def _supported(db, row, now):
    """Recheck the original grant even on the ordinary hosted worker path."""
    if not _hosted(db):
        return True
    from . import org_skills
    return org_skills.portable_supported(db, row, now)


def _remaining(db, row, proof):
    if not _hosted(db):
        # A standalone registry has one assigned reviewer and no Studio access.
        return () if row["state"] == "approved" else (row["reviewer"],)
    from . import org_skills
    return org_skills.portable_reviews(db, row, proof)


def _review_status(db, row, now):
    """Use the same live proposal and evidence for the inbox, author and decision."""
    _actor(db, row["author"])
    if (not _supported(db, row, now) or row["shared"] != row["fallback"]
            or not _current_proposal(db, row, now)):
        return None, ()
    if row["reviewer"] != _reviewer(db, row):
        raise ValueError("A fresh review is required on the current reporting line.")
    proof = _proof(db, row, now) if row["state"] == "checked" else None
    if row["state"] != "pending" and not proof:
        return None, ()
    return proof, _remaining(db, row, proof)


def _independent(db, row, actor, now):
    _actor(db, actor)
    proof, pending = _review_status(db, row, now)
    if not pending:
        raise ValueError("This review is no longer current.")
    if actor == row["author"] or actor != pending[0]:
        raise ValueError("Only the next reviewer can decide this version.")
    return proof, pending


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
    install(db)
    seen = {h for r in db.execute("SELECT inputs FROM agent_tool_runs WHERE tool=?", (tool_id,))
            for h in json.loads(r[0])}
    # A portable restore need not copy run or approval records.
    for prior, in db.execute("SELECT manifest FROM agent_tool_versions WHERE tool=?", (tool_id,)):
        seen.update(wasm.digest(t["input"]) for t in json.loads(prior)["tests"])
    if seen.intersection(inputs):
        raise ValueError("Supply previously unseen cases.")
    if json.loads(row["validation"])["ok"] is None:
        # The first reviewer's authorized evaluation owns the receiving
        # workspace's test run. A failed replay stops before the holdout.
        examples = manifest["tests"]
        calibration = _measure(manifest, examples)
        calibration["draft_for"] = row["fallback"]
        if calibration["ok"] and row["parent"] and not row["fallback"]:
            _regress(db, actor, now, request, tool_id, version, manifest, row["parent"], calibration)
        db.execute("UPDATE agent_tool_versions SET validation=? WHERE tool=? AND version=?",
                   (wasm.canonical(calibration), tool_id, version))
        replay = (_request(actor, objective, request[0], "transfer", row["digest"])
                  if calibration["ok"] else request)
        transfer = _record(db, actor, now, replay, "transfer", [wasm.digest(c["input"]) for c in examples],
                           dict(calibration, id=tool_id, version=version, digest=row["digest"], phase="transfer"))
        if not calibration["ok"]:
            return _reviewed(db, row, actor, now, transfer, None)
    check = _measure(manifest, cases)
    if row["fallback"]:
        _regress(db, actor, now, request, tool_id, version, manifest, row["fallback"], check)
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
    return _reviewed(db, row, actor, now, result, cases)


def _reviewed(db, row, actor, now, result, cases):
    tool_id, version, ref = row["id"], row["version"], result["usage_ref"]
    state = "checked" if result["ok"] else "rejected"
    if result["ok"]:
        db.execute("INSERT INTO agent_tool_holdouts VALUES(?,?)", (ref, wasm.canonical(cases)))
    db.execute("UPDATE agent_tool_versions SET state=?,evidence=? WHERE tool=? AND version=?",
               (state, ref, tool_id, version))
    _log(db, row, actor, now, state, result["error"] or "All unseen cases matched.",
         evidence=wasm.digest(result), fallback=row["fallback"])
    if not result["ok"] and row["personal"] == version:
        db.execute("UPDATE agent_tools SET personal=? WHERE id=?",
                   (_fallback(db, row, now, shared=False), tool_id))
    return result


def _proof(db, row, now=None):
    trial = _independent_trial(db, row)
    if not trial:
        return None
    if row["fallback"]:
        result = json.loads(trial["result"])
        regression = result.get("regression", {})
        if not _passed(regression, row["fallback"]):
            return None
        count = 0
        for ref in regression["usage_refs"]:
            saved = db.execute("""SELECT result,proof FROM agent_tool_runs WHERE ref=? AND actor=?
                                  AND phase='regression' AND tool=? AND version=?""",
                               (ref, row["reviewer"], row["id"], row["version"])).fetchone()
            if not saved:
                return None
            batch = json.loads(saved[0])
            if (wasm.digest(batch) != saved[1] or not batch["ok"] or batch["digest"] != row["digest"]
                    or batch["module_sha256"] != result["module_sha256"] or batch["prior"] != row["fallback"]):
                return None
            count += batch["passed"]
        if count != regression["total"]:
            return None
    elif row["parent"] and not _private_ready(db, row, now):
        # A pre-upgrade version could have replaced a private method
        # before becoming the first team release.
        return None
    return trial["proof"]


def approve(db, actor, tool_id, version, *, now, reason):
    row, manifest = _version(db, tool_id, version)
    proof, pending = _independent(db, row, actor, now)
    if row["state"] != "checked" or not proof:
        raise ValueError("A passing independent evaluation is required.")
    install(db)
    _review_cases(db, row, manifest)
    if row["fallback"]:
        cases = _history(db, tool_id, row["fallback"], manifest["contract"], now)
        trial = db.execute("SELECT result FROM agent_tool_runs WHERE ref=?", (row["evidence"],)).fetchone()
        if json.loads(trial[0])["regression"]["suite_sha256"] != wasm.digest(cases):
            raise ValueError("The previous cases changed. Submit a new candidate.")
    if len(pending) > 1:
        _log(db, row, actor, now, "endorse", reason, evidence=proof, fallback=row["fallback"])
        return None
    _log(db, row, actor, now, "approve", reason, evidence=proof, fallback=row["fallback"])
    db.execute("UPDATE agent_tool_versions SET state='approved' WHERE tool=? AND version=?",
               (tool_id, version))
    db.execute("UPDATE agent_tools SET shared=?,personal=? WHERE id=?", (version, version, tool_id))
    return version


def reject(db, actor, tool_id, version, *, now, reason):
    """Request a new revision. Do not change the approved release."""
    row, _ = _version(db, tool_id, version)
    proof, _ = _independent(db, row, actor, now)
    _log(db, row, actor, now, "reject", reason, evidence=proof or "", fallback=row["fallback"])
    db.execute("UPDATE agent_tool_versions SET state='rejected' WHERE tool=? AND version=?",
               (tool_id, version))
    if row["personal"] == version:
        db.execute("UPDATE agent_tools SET personal=? WHERE id=?",
                   (_fallback(db, row, now, shared=False), tool_id))


def _approved(db, row, now):
    if row["state"] != "approved" or not _supported(db, row, now):
        return False
    try:
        _actor(db, row["author"])
        _actor(db, row["reviewer"])
        if row["reviewer"] == row["author"] or row["reviewer"] != _reviewer(db, row):
            return False
        proof = _proof(db, row, now)
        if not proof or _remaining(db, row, proof):
            return False
    except (ValueError, KeyError, TypeError):
        return False
    return bool(proof and db.execute("""SELECT 1 FROM agent_tool_decisions WHERE tool=? AND version=?
        AND actor=? AND digest=? AND evidence=? AND fallback=? AND decision='approve'""",
        (row["id"], row["version"], "coordinator" if _hosted(db) else row["reviewer"],
         row["digest"], proof, row["fallback"])).fetchone())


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
        if (_approved(db, row, now) if shared or row["state"] == "approved" else
                _supported(db, row, now) and row["state"] in ("private", "pending", "checked")
                and _private_ready(db, row, now)):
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


def _card(row, manifest, shared, *, reader_metadata=True):
    card = dict(id=row["id"], version=row["version"], digest=row["digest"], author=row["author"],
                name=row["name"], purpose=manifest["purpose"], contract=manifest["contract"],
                abi=manifest["abi"], shared=shared, capabilities=manifest["capabilities"])
    # Status-only Inspection has already verified the manifest and current
    # approval. It does not display or dispatch a learned reader. A
    # status projection must never be mistaken for an automatic selector.
    if not reader_metadata:
        return dict(card, manual_only=True)
    try:
        # A probe can restrict automation after transfer. Only a matching
        # executable can establish which fields the reader actually uses.
        learned = row["origin"] == "examples-v1" or agent_synthesis.has_probe(manifest["tests"])
        reader = agent_synthesis.reader(manifest, synthesized=learned)
    except ValueError:
        # Keep the release visible for review without inferring that its
        # executable checks the same field boundaries as its examples.
        card["manual_only"] = True
    else:
        if reader:
            card["reader"] = reader
    return card


def _available(db, actor, row, shared_only, now):
    if row["shared"] == row["version"] and _approved(db, row, now):
        return "shared"
    if (not shared_only and not row["shared"] and actor == row["author"] and row["personal"] == row["version"]
            and row["state"] in ("private", "pending", "checked") and _supported(db, row, now)
            and _private_ready(db, row, now)):
        return "personal"
    return None


def discover(db, actor, query="", *, shared_only=False, now=None, reader_metadata=True):
    """Only approved active versions leave an author's private inventory."""
    _actor(db, actor)
    if not installed(db):
        return []
    terms = set(re.findall(r"[^\W_]+", text_rules.canonical_casefold(query)[:4096]))
    # Seek the active pointers by the version primary key, not every retained
    # failed, withdrawn or superseded revision. The full row is read once.
    rows = db.execute("""SELECT t.*,v.* FROM agent_tools t CROSS JOIN agent_tool_versions v
                         WHERE v.tool=t.id AND v.version IN (
                             t.shared,CASE WHEN t.author=? AND NOT ? THEN t.personal END)
                         ORDER BY v.created DESC,v.version DESC,t.id""", (actor, shared_only))
    return _discover_rows(db, actor, rows, terms, shared_only, now, reader_metadata=reader_metadata)


def _discover_rows(db, actor, rows, terms, shared_only, now, *, reader_metadata=True):
    """Apply the same version, availability and card checks to selected rows."""
    matches = []
    for item in rows:
        try:
            row, manifest = _checked_version(item)
            if not (scope := _available(db, actor, row, shared_only, now)):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        topic = text_rules.canonical_casefold(" ".join([row["name"], manifest["purpose"], row["id"]]))
        score = len(terms.intersection(re.findall(r"[^\W_]+", topic)))
        if not terms or score:
            matches.append((score, _card(row, manifest, scope == "shared", reader_metadata=reader_metadata)))
    return [card for _, card in sorted(matches, key=lambda pair: -pair[0])]


def versions(db, actor, *, review=False, now=None, reader_metadata=True):
    """Return scoped status and aggregate tests only, never someone's examples."""
    _actor(db, actor)
    if not installed(db):
        return []
    selector = "v.state IN ('pending','checked') AND t.author!=?" if review else "t.author=?"
    cards = []
    for row in db.execute(_JOIN + "WHERE " + selector + " ORDER BY v.created DESC,v.version DESC", (actor,)):
        try:
            row, manifest = _checked_version(row)
            if not _supported(db, row, now):
                continue
            if review:
                _, pending = _independent(db, row, actor, now)
        except ValueError:
            continue
        check = json.loads(row["validation"])
        scope = _available(db, actor, row, False, now)
        card = _card(row, manifest, scope == "shared", reader_metadata=reader_metadata)
        card.update(state=row["state"], parent=row["parent"], rollback=row["fallback"],
                    reviewer=row["reviewer"], tested=check["total"], passed=check["passed"],
                    personal=bool(scope) and row["personal"] == row["version"], created=row["created"])
        if row["state"] in ("pending", "checked"):
            try:
                if not review:
                    _, pending = _review_status(db, row, now)
                if pending:
                    card.update(awaiting=pending[0], reviews_left=len(pending))
                else:
                    card["review_closed"] = True
            except ValueError:
                card["review_changed"] = True
        elif row["state"] == "rejected":
            request = db.execute("""SELECT reason FROM agent_tool_decisions
                WHERE tool=? AND version=? AND decision='reject' ORDER BY id DESC LIMIT 1""",
                (row["id"], row["version"])).fetchone()
            if request:
                card["revision_request"] = request[0]
        if check["ok"] is False:
            card["error"] = check["error"]
        metrics = ("ok", "total", "passed", "error", "elapsed_ns", "fuel")
        if "regression" in check:
            card["regression"] = {k: check["regression"][k] for k in ("version", *metrics)}
        if "draft_for" in check and row["state"] == "private":
            card["draft_for"] = check["draft_for"]
        if row["evidence"] and (trial := db.execute("SELECT result FROM agent_tool_runs WHERE ref=?",
                                                   (row["evidence"],)).fetchone()):
            result = json.loads(trial[0])
            card["evaluation"] = {k: result[k] for k in metrics}
            if "fresh_ok" in result:
                card["evaluation"]["fresh_ok"] = result["fresh_ok"]
            for suite in ("baseline", "regression"):
                if suite in result:
                    card["evaluation"][suite] = {k: result[suite][k] for k in ("version", *metrics)}
        cards.append(card)
    return cards


def execute(db, actor, tool_id, version, value, *, objective, request_id, now, shared_only=False,
            defer_unavailable=False):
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
    batch = wasm.run(manifest["source"], manifest["contract"], [value],
                     defer_unavailable=defer_unavailable)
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


def _verified_run(db, actor, usage_ref):
    _actor(db, actor)
    if installed(db) and (job := db.execute(
            "SELECT * FROM agent_tool_runs WHERE ref=? AND actor=? AND phase='run'",
            (usage_ref, actor)).fetchone()):
        row, _ = _version(db, job["tool"], job["version"])
        receipt = json.loads(job["result"])
        if wasm.digest(receipt) == job["proof"] and row["digest"] == receipt["digest"]:
            return row, receipt
    raise ValueError("This result is unavailable.")


def result(db, actor, usage_ref, *, now=None):
    """Recover only the caller's own receipt while that implementation is current."""
    row, receipt = _verified_run(db, actor, usage_ref)
    if _available(db, actor, row, False, now):
        return receipt
    raise ValueError("This result is unavailable.")


def comparison(db, actor, usage_ref, *, now):
    """A draft changes future choices, not the execution that supplied an answer."""
    row, _ = _verified_run(db, actor, usage_ref)
    if _available(db, actor, row, False, now):
        return "current"
    if (row["author"] == actor and row["state"] in ("private", "pending", "checked")
            and _supported(db, row, now) and _private_ready(db, row, now)):
        return "historical"
    raise ValueError("This check is unavailable.")


def implementation(db, actor, tool_id, version, *, now=None):
    """The current reviewer can audit the implementation without receiving test data."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if row["author"] == actor and row["state"] != "withdrawn" and _supported(db, row, now):
        return dict(manifest=manifest, digest=row["digest"])
    _independent(db, row, actor, now)
    return dict(manifest={k:v for k,v in manifest.items() if k!="tests"},
                digest=row["digest"], review=True)


def publish(db, actor, tool_id, version, *, now=None):
    """Select one artifact for the connector. This does not confer shared access."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if row["author"] != actor or not _available(db, actor, row, False, now):
        raise ValueError("Choose your own tested tool.")
    return dict(manifest=manifest, digest=row["digest"])


def import_candidate(db, actor, data, *, objective, request_id, now):
    """Stage a Studio import for independent retesting. Private imports run locally."""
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
        validation = json.loads(row["validation"])
        if validation.get("draft_for") and row["state"] == "approved" and _proof(db, row):
            # Preserve the local compatibility result only. Never copy the
            # reviewer's cases, usage records or the ability to share.
            trial = _independent_trial(db, row)
            guard = json.loads(trial["result"])["regression"]
            validation.pop("draft_for")
            validation["regression"] = {k: guard[k] for k in
                ("version", "ok", "passed", "total", "suite_sha256", "elapsed_ns", "fuel", "error")}
        data["versions"].append(dict(id=row["id"], version=row["version"], parent=row["parent"],
            personal=row["personal"] == row["version"], origin=row["origin"], created=row["created"],
            state=status, digest=row["digest"], manifest=manifest, validation=validation))
    for receipt in db.execute("""SELECT r.* FROM agent_tool_runs r JOIN agent_tools t ON r.tool=t.id
            WHERE r.actor=? AND t.author=r.actor AND r.phase IN ('run','author','regression') ORDER BY r.rowid""", (actor,)):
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
        if (item["phase"] not in ("run", "author", "regression") or type(result) is not dict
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
