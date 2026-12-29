"""Native Studio registry for deliberately transferred pure tools.

Only the trusted workspace connector uses this registry. Local agent tools,
private inference and portable archives remain in the actor's own store.
Canonical manifests, case validation and the bounded runner are shared with
the actor implementation; all registry SQL and scope checks here are native.
"""
import json
import re
from uuid import uuid4

from . import agent_peer_tools, agent_wasm as wasm, org_peer_methods as audit, org_skills, text_rules
from .agent_tools import (_plain, _tests, _verified, _checked_version, _version_key,
                          _request, _measure, _passed, _card, _KEY)

_JOIN = """SELECT t.*,v.* FROM agent_tools t JOIN agent_tool_versions v ON t.id=v.tool """


def installed(db):
    return db.table_exists("agent_tools")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_tools(
        id TEXT PRIMARY KEY, author TEXT NOT NULL, name TEXT NOT NULL,
        personal BIGINT NOT NULL DEFAULT 0, shared BIGINT NOT NULL DEFAULT 0,
        UNIQUE(author,name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_tool_versions(
        tool TEXT NOT NULL REFERENCES agent_tools(id),
        version BIGINT NOT NULL, parent BIGINT NOT NULL,
        manifest TEXT NOT NULL, digest TEXT NOT NULL, origin TEXT NOT NULL, created BIGINT NOT NULL,
        validation TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT NOT NULL DEFAULT '',
        evidence TEXT NOT NULL DEFAULT '', fallback BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY(tool,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_tool_holdouts(
        ref TEXT PRIMARY KEY REFERENCES agent_tool_runs(ref), cases TEXT NOT NULL)""")


def _actor(db, actor):
    if not isinstance(actor, str) or not _KEY.fullmatch(actor):
        raise ValueError("Choose an authenticated tool user.")
    org_skills._member(db, actor)


def _reviewer(db, row):
    who = org_skills._member(db, row["author"])
    return org_skills._reviewer(db, dict(row, sector=who["sector"]))


_record = audit._record
_log = audit._log

def _version(db, tool_id, version):
    if not _version_key(tool_id, version) or not installed(db):
        raise ValueError("Choose a tool version.")
    return _checked_version(db.execute(_JOIN + "WHERE t.id=%s AND v.version=%s", (tool_id, version)).fetchone())


def _cached(db, request):
    ref, signature, _ = request
    old = db.execute("SELECT * FROM agent_tool_runs WHERE ref=%s", (ref,)).fetchone()
    if old:
        response = json.loads(old["result"])
        if old["signature"] != signature or wasm.digest(response) != old["proof"]:
            raise ValueError("That operation already has a different receipt.")
        return response


def _independent_trial(db, row):
    """The fresh-case receipt also identifies a pre-upgrade reviewer's exact suite."""
    trial = db.execute("""SELECT * FROM agent_tool_runs WHERE ref=%s AND actor=%s AND phase='review'
                          AND tool=%s AND version=%s""",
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
        saved = db.execute("SELECT cases FROM agent_tool_holdouts WHERE ref=%s",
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


def _history(db, tool_id, prior, contract, now):
    """Keep every distinct case on the retained lineage, including older private ancestors."""
    pending, visited, known = [prior], set(), {}
    while pending:
        version = pending.pop()
        if not version or version in visited:
            continue
        visited.add(version)
        row, manifest = _version(db, tool_id, version)
        if not all(0 <= row[key] < version for key in ("parent", "fallback")):
            raise ValueError("Invalid tool lineage.")
        pending.extend([row["parent"], row["fallback"]])
        if row["state"] in ("withdrawn", "rolled_back"):
            continue
        if manifest["contract"] != contract:
            raise ValueError("Use a separate tool name for a different contract.")
        if not _supported(db, row, now) or not json.loads(row["validation"])["ok"]:
            raise ValueError("Earlier tool evidence is unavailable.")
        cases = manifest["tests"]
        if row["state"] == "approved":
            cases = cases + _review_cases(db, row, manifest)
        for case in cases:
            known[wasm.digest(case)] = case
    return list(known.values())


def _regress(db, actor, now, request, tool_id, version, manifest, prior, check, *, cases=None):
    """Charge each bounded batch once. Keep blind and regression scores distinct."""
    summary = dict(version=prior, ok=False, passed=0, total=0, fuel=0, elapsed_ns=0,
                   error="", usage_refs=[])
    check.update(fresh_ok=check["ok"], regression=summary)
    try:
        if cases is None:
            cases = _history(db, tool_id, prior, manifest["contract"], now)
    except (ValueError, KeyError, TypeError) as exc:
        summary["error"] = str(exc) if type(exc) is ValueError else "Earlier tool evidence is unavailable."
    else:
        summary.update(suite_sha256=wasm.digest(cases), total=len(cases))
        size = wasm.LIMITS["cases"]
        digest = wasm.digest(manifest)
        for offset in range(0, len(cases), size):
            batch = cases[offset:offset+size]
            trial = _measure(manifest, batch)
            if trial["module_sha256"] != check["module_sha256"]:
                trial.update(ok=False, error=trial["error"] or "Compiled tool changed during testing.")
            operation = _request(actor, request[2], f"{request[0]}:{offset}", "regression",
                                 [tool_id, version, digest, prior, batch])
            result = _record(db, actor, now, operation, "regression", [wasm.digest(c["input"]) for c in batch],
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


def _private_ready(db, row, now):
    check = json.loads(row["validation"])
    if not check["ok"] or check.get("draft_for"):
        return False
    if not row["parent"]:
        return True
    if "regression" in check:
        return _passed(check["regression"], row["parent"])
    return False


def _current_proposal(db, row, now):
    if not row["shared"] and row["personal"] == row["version"]:
        return _private_ready(db, row, now)
    return (row["shared"] == json.loads(row["validation"]).get("draft_for")
            and (row["shared"] or row["personal"]) == row["parent"]
            and not db.execute("""SELECT 1 FROM agent_tool_versions WHERE tool=%s AND version>%s
                                  AND state!='failed'""", (row["id"], row["version"])).fetchone())


def submit(db, actor, tool_id, version, *, now, reviewer=None):
    """Share a candidate for checking. No other agent can run it yet."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    current = _reviewer(db, row)
    target = current if reviewer is None else reviewer
    if (row["author"] != actor or not _current_proposal(db, row, now) or row["state"] != "private"
            or not target or actor == target or target != current):
        raise ValueError("Submit your current private version to an independent reviewer.")
    _actor(db, target)
    org_skills.submit_portable(db, row)
    db.execute("""UPDATE agent_tool_versions SET reviewer=%s,state='pending',fallback=%s
                  WHERE tool=%s AND version=%s""", (target, row["shared"], tool_id, version))
    _log(db, row, actor, now, "submit", "Independent review requested.", fallback=row["shared"])
    return target


def _supported(db, row, now):
    """Recheck the exact transferred tool and its original current authority."""
    return org_skills.portable_supported(db, row, now)


def _remaining(db, row, proof):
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
    seen = {h for r in db.execute("SELECT inputs FROM agent_tool_runs WHERE tool=%s", (tool_id,))
            for h in json.loads(r[0])}
    # A portable restore need not copy run or approval records.
    for prior, in db.execute("SELECT manifest FROM agent_tool_versions WHERE tool=%s", (tool_id,)):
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
        db.execute("UPDATE agent_tool_versions SET validation=%s WHERE tool=%s AND version=%s",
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
        db.execute("INSERT INTO agent_tool_holdouts VALUES(%s,%s)", (ref, wasm.canonical(cases)))
    db.execute("UPDATE agent_tool_versions SET state=%s,evidence=%s WHERE tool=%s AND version=%s",
               (state, ref, tool_id, version))
    _log(db, row, actor, now, state, result["error"] or "All unseen cases matched.",
         evidence=wasm.digest(result), fallback=row["fallback"])
    if not result["ok"] and row["personal"] == version:
        db.execute("UPDATE agent_tools SET personal=%s WHERE id=%s",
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
            saved = db.execute("""SELECT result,proof FROM agent_tool_runs WHERE ref=%s AND actor=%s
                                  AND phase='regression' AND tool=%s AND version=%s""",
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
    _review_cases(db, row, manifest)
    if row["fallback"]:
        cases = _history(db, tool_id, row["fallback"], manifest["contract"], now)
        trial = db.execute("SELECT result FROM agent_tool_runs WHERE ref=%s", (row["evidence"],)).fetchone()
        if json.loads(trial[0])["regression"]["suite_sha256"] != wasm.digest(cases):
            raise ValueError("The previous cases changed. Submit a new candidate.")
    if len(pending) > 1:
        _log(db, row, actor, now, "endorse", reason, evidence=proof, fallback=row["fallback"])
        return None
    _log(db, row, actor, now, "approve", reason, evidence=proof, fallback=row["fallback"])
    db.execute("UPDATE agent_tool_versions SET state='approved' WHERE tool=%s AND version=%s",
               (tool_id, version))
    db.execute("UPDATE agent_tools SET shared=%s,personal=%s WHERE id=%s", (version, version, tool_id))
    return version


def reject(db, actor, tool_id, version, *, now, reason):
    """Request a new revision. Do not change the approved release."""
    row, _ = _version(db, tool_id, version)
    proof, _ = _independent(db, row, actor, now)
    _log(db, row, actor, now, "reject", reason, evidence=proof or "", fallback=row["fallback"])
    db.execute("UPDATE agent_tool_versions SET state='rejected' WHERE tool=%s AND version=%s",
               (tool_id, version))
    if row["personal"] == version:
        db.execute("UPDATE agent_tools SET personal=%s WHERE id=%s",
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
    return bool(proof and db.execute("""SELECT 1 FROM agent_tool_decisions WHERE tool=%s AND version=%s
        AND actor=%s AND digest=%s AND evidence=%s AND fallback=%s AND decision='approve'""",
        (row["id"], row["version"], "coordinator",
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
    return 0


def withdraw(db, actor, tool_id, version, *, now, reason):
    """Revoke evidence immediately. Future rollbacks also skip this version."""
    _actor(db, actor)
    row, _ = _version(db, tool_id, version)
    if actor not in (row["author"], row["reviewer"]):
        raise ValueError("Only the author or assigned reviewer may withdraw this evidence.")
    if row["state"] != "withdrawn":
        _log(db, row, actor, now, "withdraw", reason, evidence=row["evidence"])
        db.execute("UPDATE agent_tool_versions SET state='withdrawn' WHERE tool=%s AND version=%s",
                   (tool_id, version))
        db.execute("UPDATE agent_tools SET shared=%s,personal=%s WHERE id=%s",
                   (_fallback(db, row, now, shared=True) if row["shared"] == version else row["shared"],
                    _fallback(db, row, now, shared=False) if row["personal"] == version else row["personal"],
                    tool_id))


def _available(db, actor, row, shared_only, now):
    if row["shared"] == row["version"] and _approved(db, row, now):
        return "shared"
    if (not shared_only and not row["shared"] and actor == row["author"] and row["personal"] == row["version"]
            and row["state"] in ("private", "pending", "checked") and _supported(db, row, now)
            and _private_ready(db, row, now)):
        return "personal"
    return None


def team_versions(db, now, *, selection=None, shared=False, artifact=False):
    """Project live Team releases or just the public catalog, optionally by (ID, version)."""
    if not installed(db):
        return
    # Repeated transfers can leave older proposals pending. Only the current
    # personal pointer or newest non-failed proposal can pass _current_proposal.
    # Discard earlier manifests before fetching. _review_status remains authoritative.
    where = " AND t.id=%s AND v.version=%s" if selection else ""
    if shared:
        where += " AND v.state='approved'"
    with db.stream("""SELECT t.*,v.*,coalesce((
            SELECT max(d.created) FROM agent_tool_decisions d
            WHERE d.tool=v.tool AND d.version=v.version AND d.digest=v.digest
        ),v.created) AS updated
        FROM agent_tools t JOIN agent_tool_versions v ON t.id=v.tool
        WHERE ((v.version=t.shared AND v.state='approved') OR
          (v.state IN ('pending','checked') AND v.fallback=t.shared AND
            ((t.shared=0 AND v.version=t.personal) OR NOT EXISTS (
                SELECT 1 FROM agent_tool_versions newer WHERE newer.tool=t.id
                AND newer.version>v.version AND newer.state!='failed'))))""" + where, selection or ()) as rows:
        # Only a few manifests in memory at once, even with many shared releases.
        while batch := rows.fetchmany(8):
            for candidate in batch:
                try:
                    row, manifest = _checked_version(candidate)
                    remaining = ()
                    if row["state"] == "approved":
                        if not _approved(db, row, now):
                            continue
                        if shared:
                            # Match the worker's public projection. Tests stay with the author.
                            public = {k:manifest[k] for k in agent_peer_tools._PUBLIC}
                            fingerprint = agent_peer_tools.fingerprint(public)
                    else:
                        _, remaining = _review_status(db, row, now)
                        if not remaining:
                            continue
                        _actor(db, remaining[0])
                except (ValueError, KeyError, TypeError):
                    continue
                item = dict(key=f"wasm:{row['id']}:{row['version']}", kind="tool", title=row["name"],
                            version=row["version"], author=row["author"], state=row["state"],
                            updated=row["updated"], reviewer=remaining[0] if remaining else "",
                            reviews_left=len(remaining), reference="")
                if shared:
                    item.update(body=manifest["purpose"], fingerprint=fingerprint)
                    if artifact and selection:
                        item["artifact"] = public
                yield item


def team_usage(db, items, now):
    """Count successful runs and distinct other users. Raw outputs stay in the registry."""
    shown = {item["key"].split(":")[1]:item for item in items
             if item["state"] == "approved" and item["key"].startswith("wasm:")}
    if shown:
        for ident, version, runs, people in db.execute("""SELECT t.id,v.version,count(r.ref),
            count(DISTINCT r.actor) FILTER (WHERE r.actor!=t.author)
            FROM agent_tools t JOIN agent_tool_versions v ON v.tool=t.id AND v.version=t.shared
            LEFT JOIN agent_tool_runs r ON r.tool=t.id AND r.version=v.version AND r.created<=%s
            AND r.phase='run' AND CASE WHEN r.proof=encode(sha256(convert_to(r.result,'UTF8')),'hex')
                THEN r.result::jsonb @> jsonb_build_object('ok',true,'id',t.id,'version',v.version,
                    'digest',v.digest,'usage_ref',r.ref) END
            WHERE t.id=ANY(%s::text[]) GROUP BY t.id,v.version""", (now,list(shown))):
            if shown[ident]["version"] == version:
                shown[ident].update(runs=runs, reusers=people)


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
                             t.shared,CASE WHEN t.author=%s AND NOT %s THEN t.personal END)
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
    selector = "v.state IN ('pending','checked') AND t.author!=%s" if review else "t.author=%s"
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
                WHERE tool=%s AND version=%s AND decision='reject' ORDER BY id DESC LIMIT 1""",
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
        if row["evidence"] and (trial := db.execute("SELECT result FROM agent_tool_runs WHERE ref=%s",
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


def implementation(db, actor, tool_id, version, *, now=None):
    """The current reviewer can audit the implementation without receiving test data."""
    _actor(db, actor)
    row, manifest = _version(db, tool_id, version)
    if row["author"] == actor and row["state"] != "withdrawn" and _supported(db, row, now):
        return dict(manifest=manifest, digest=row["digest"])
    _independent(db, row, actor, now)
    return dict(manifest={k:v for k,v in manifest.items() if k!="tests"},
                digest=row["digest"], review=True)


def import_candidate(db, actor, data, *, objective, request_id, now):
    """Stage an explicitly selected manifest for independent review, not execution."""
    _actor(db, actor)
    if type(data) is not dict or set(data) != {"manifest", "digest"}:
        raise ValueError("Only a selected artifact may be transferred.")
    manifest = _verified(data["manifest"], data["digest"])
    checksum = wasm.digest(manifest)
    # Validate original request and objective exactly as the actor-side contract.
    request = _request(actor, objective, request_id, "author", ["transfer", checksum])
    if old := _cached(db, request):
        return old
    name = manifest["name"]
    tool = db.execute("SELECT * FROM agent_tools WHERE author=%s AND name=%s", (actor,name)).fetchone()
    ident = tool["id"] if tool else uuid4().hex
    parent = (tool["shared"] or tool["personal"]) if tool else 0
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM agent_tool_versions WHERE tool=%s",
                         (ident,)).fetchone()[0]
    check = dict(ok=None, total=None, passed=None, draft_for=tool["shared"] if tool else 0)
    if not tool:
        db.execute("INSERT INTO agent_tools(id,author,name) VALUES(%s,%s,%s)", (ident,actor,name))
    db.execute("""INSERT INTO agent_tool_versions
        (tool,version,parent,manifest,digest,origin,created,validation,state)
        VALUES(%s,%s,%s,%s,%s,'transfer',%s,%s,'private')""",
        (ident,version,parent,wasm.canonical(manifest),checksum,now,wasm.canonical(check)))
    return dict(id=ident,version=version,digest=checksum,deferred=True)
