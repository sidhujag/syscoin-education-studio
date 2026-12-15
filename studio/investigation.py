"""A source-backed answer with independent checks, separate from the episode pipeline."""

from collections import Counter
import json
import re
import time

from .swarm import (
    MISSION_BRIEF, STRING, StepError, _bounded_items, _clean, _packed, _refs, object_schema,
)

ANSWER_ROLES = {"analyst", "reviewer", "revision_analyst"}
REVIEWS = {
    "Evidence": "Check each factual claim against the actual passages. Is the cited deployment, network, date and scope right?",
    "Reasoning": "Challenge the strongest inference. Test an alternative, check arithmetic and units, and ask whether the answer solves the owner's actual problem.",
}
KINDS = ("fact", "inference", "assumption")
MAX_RESEARCHERS = 12
MAX_ROUNDS = 3


def question(value):
    from . import change_review
    from .manager_dispatch import commission_brief
    from .swarm import INVESTIGATION
    text, reference = change_review.resolve(commission_brief(value, INVESTIGATION))
    if reference and re.search(r"^(?:(?:please|can you|could you|would you|investigate|and|then)\s+)*"
                               r"(?:write|create|run|rerun|execute|fix|patch|implement|push|merge|approve|"
                               r"publish|send|commit|deploy|apply|edit)\b", text, re.I):
        raise ValueError("I can explain a public PR and its test changes. I can’t edit code, run tests or publish changes.")
    return commission_brief(text, INVESTIGATION)


def scope_sources(path, question, entries):
    """Keep deployment status and public observations with the question."""
    from . import operations
    pinned = {"network-status": entries["network-status"]} if "network-status" in entries else {}
    if re.search(r"\b(?:auxpow|merge[- ]?min(?:e[dr]?|ing)|mining|miner|hashing work)\b", question, re.I):
        # The Merkle path, both target rules and payment inclusion are separate checks.
        for key in ("auxpow-core", "auxpow-validation", "auxpow-target", "bitcoin-mining", "bitcoin-payment"):
            if key in entries:
                pinned[key] = entries[key]
    selected = operations._topics(question)
    # An explanatory prompt must still receive current public readings,
    # even when "why" or "investigate" kept it out of the quick-answer path.
    testnet = not re.search(r"\bmainnet\b", question, re.I) or re.search(r"\b(testnet|tanenbaum)\b", question, re.I)
    if testnet and (operations.IDLE_INTENT.search(question) or re.search(
            r"\b((?:un)?pause[ds]?|health|outage|offline|stuck|down|stale|stalled|unchanged|"
            r"not (?:moving|advancing|producing)|lagging|behind)\b", question, re.I)):
        if re.search(r"\b(bridge|usdc|tsys|sepolia|(?:outbound|inbound|reverse) routes?)\b", question, re.I):
            selected.update(operations.bridge_checks(question))
        if not operations.gateway_only(question) and re.search(r"\b(sequenc\w*|zksys|genesis)\b", question, re.I):
            selected.update(("zksys_head", "zksys_rpc", "zksys_explorer"))
    if not selected or "unsupported_mainnet" in selected:
        return pinned
    # Never attach private owner reports or an inferred process status.
    snapshot = operations.state(path, include_operator=False)
    if not snapshot["enabled"] or not snapshot["checked_at"]:
        return pinned
    now = int(time.time())
    checks = [row for row in snapshot["checks"] if row["id"] in selected and row["id"] not in operations.OPERATOR
              and operations.signal_status(row["id"], row) in ("healthy", "warning", "waiting", "unavailable")
              and row["observed_at"] and 0 <= now - row["observed_at"] <= operations.STALE_AFTER]
    checks.sort(key=lambda row: (row["status"] == "healthy", row["id"] not in ("bridge_routes", "bridge_reverse")))
    for item in checks[:4]:
        stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(item["observed_at"]))
        key = "observation-" + item["id"].replace("_", "-")
        label, host = operations.CHECKS[item["id"]]
        line = f"{stamp}. Public reading of {label} from {host} ({item['status']}). {item['detail']}"
        if item["head"] is not None:
            line += f" Reported block {item['head']}."
        if item["id"].startswith("zksys_") and re.search(r"\bgateway\b", question, re.I):
            line += " This reading covers Genesis only. Gateway health is unknown."
        pinned[key] = {"id": key, "url": "https://" + host + "/", "title": label,
                       "status": "Point-in-time public reading · " + stamp, "summary": line,
                       "excerpt": line + " This reading alone does not establish process uptime, the cause "
                                  "of a pause, validator state or end-to-end delivery. An idle testnet can "
                                  "go without new blocks. Recheck before acting."}
        if item["id"] in operations.BRIDGE_CHECKS:
            pinned[key]["source_pin"] = operations.BRIDGE_SOURCE
    return pinned


def prepare_change(swarm, task):
    """Fetch the requested PR once, without a long-running database lock."""
    from . import change_review
    from .swarm import INVESTIGATION, MAX_SOURCES, _extra_catalog
    with swarm._connection() as db:
        run = db.execute("SELECT * FROM runs WHERE id=?", (task["run_id"],)).fetchone()
    if run["presentation_format"] != INVESTIGATION or run["status"] not in ("queued", "running"):
        return
    try:
        topic, reference = change_review.resolve(run["topic"])
    except ValueError as error:
        raise StepError(str(error), unspent=True) from None
    if not reference:
        return
    catalog = json.loads(run["catalog"])
    pinned = [entry for entry in catalog.values() if entry["id"].startswith("pull-")]
    if pinned:
        if len(pinned) != 1 or not change_review.matches(pinned[0], topic, reference):
            raise StepError("The saved evidence does not match the requested PR.", unspent=True)
        return
    items, note = change_review.enrich(swarm.db_path, topic)
    if not items:
        raise StepError(note or "The requested PR has no verified evidence.", unspent=True)
    if len(items) != 1 or not change_review.matches(items[0], topic, reference):
        raise StepError("No verified GitHub source was returned.", unspent=True)
    extras = json.loads(run["extra_sources"] or "[]")
    removable = [key for key in catalog if key != "network-status" and key not in extras
                 and not key.startswith("observation-")]
    while len(catalog) + len(items) > MAX_SOURCES:
        del catalog[removable.pop()]
    changes = _extra_catalog(items, catalog, verified_change=True)
    with swarm._connection(write=True) as db:
        # Previewing a queued planner and claiming it for execution both
        # build the same input. Never overwrite another worker's snapshot.
        if not db.execute("""SELECT 1 FROM tasks WHERE id=? AND lease IS ? AND status IN ('queued','running')""",
                          (task["id"], task["lease"])).fetchone():
            return
        db.execute("UPDATE runs SET catalog=?,extra_sources=? WHERE id=?",
                   (_packed({**changes, **catalog}), _packed([*extras, *changes]), run["id"]))
        swarm._event(db, run["id"], task["id"], note)


def plan_guide(context):
    budget = context["research_budget"]
    return (
        "Plan a focused investigation for a Syscoin education team. Deliver a decision or useful explanation to the owner. "
        "First return a mission decision. Use out_of_scope with empty objective and lenses for unrelated work. "
        "Questions about reaching and teaching an audience are in scope. No account operation, outreach or financial advice. "
        f"Assign up to {budget['first_wave']} different questions to specialists. Use one lens per assignment. "
        "Only create assignments that advance the answer. Have at least two independent perspectives where possible. "
        "The lens title is a short, plain-language job label. Give it exactly ONE most relevant catalog ID. "
        "Across the team, use complementary sources. Include primary evidence and a test of the strongest counterargument. "
        "If a pull- source exists, assign it first to explain the actual public change and test scope. "
        "For an incident use the observation- sources first. Distinguish recorded readings from hypotheses. "
        "Separate network status from design. For a question about deployment give someone the network-status source. "
        "Choose source_lookup by default. Never instruct anyone to contact others or take actions in accounts. "
        "Prior limits and review objections are leads only. Assign a check for a recurring gap when relevant. "
        "Recheck against current evidence. Do not ask for a lesson, slide deck or captions."
    )


def prior_work(db, path, run):
    """Recall open questions so the next planner can address gaps without reusing unverified claims."""
    from . import operations
    from .capabilities import _words
    from .editorial import _held_ids
    hidden = set(_held_ids(path, db))
    terms = _words(run["topic"])
    if not terms:
        return []
    candidates = db.execute("""SELECT id,topic,result FROM runs WHERE presentation_format='investigation'
          AND status IN ('answered','unresolved') AND mode=? AND result IS NOT NULL ORDER BY updated_at DESC LIMIT 60""", (run["mode"],))
    ranked = [(len(terms & _words(r["topic"])), r) for r in candidates if r["id"] not in hidden]
    return [{"question": r["topic"][:260], "limit": result["limit"], "next_check": result["next_check"]}
            for score, r in sorted(ranked, key=lambda pair: -pair[0])[:3] if score >= min(2, len(terms))
            for result in [json.loads(r["result"])] if result and "limit" in result and "next_check" in result
            and not operations.has_archived_bridge(result.get("sources", []))]


def _evidence(rows, catalog):
    """Keep the source text distinct from the analyst's interpretation, including in review."""
    evidence = []
    for row in rows:
        if row["role"] != "researcher" or row["status"] != "done":
            continue
        report = json.loads(row["result"])
        key = report["source_ids"][0]
        text = catalog[key]["excerpt"]
        quote = report["evidence_quote"]
        start = text.find(quote)
        if start < 0:
            raise StepError("Could not locate a cited passage in the original source.")
        evidence.append({
            "id": f"E{len(evidence) + 1}", "source_id": key, "quote": quote,
            "passage": text[max(0, start - 380):start + len(quote) + 480],
            "finding": report["finding"], "caveat": report["caveat"],
        })
    # A single worker quote often cannot support a second-order inference.
    # Reopen the same frozen documents for the lead and both reviewers. Use
    # stable paragraph receipts so a narrower claim can cite the precise row
    # of a table even if the first specialist selected another passage.
    _supplement(evidence, catalog, rows)
    return evidence


def _supplement(evidence, catalog, rows):
    from .capabilities import _words
    plan = json.loads(rows[0]["result"])
    query = " ".join([plan["objective"], *(lens["question"] for lens in plan["lenses"])])
    terms = _words(query)
    suggestions = []
    primary = [key for key in catalog if key.startswith(("pull-", "observation-"))]
    keys = dict.fromkeys([*primary, *(e["source_id"] for e in evidence)])
    if "network-status" in catalog:
        keys["network-status"] = None
    if {"bitcoin", "auxpow", "mining"} & terms:
        for key in ("bitcoin-mining", "bitcoin-payment", "auxpow-target", "auxpow-validation"):
            if key in catalog:
                keys[key] = None
    for number, key in enumerate(keys, 1):
        text = catalog[key]["excerpt"]
        known = [e["quote"] for e in evidence if e["source_id"] == key]
        for index, portion in enumerate(text.splitlines()):
            line = portion.strip()
            if len(line) < 48 or line.startswith(("#", "Pinned upstream source:", "| ---")) or line in known:
                continue
            for offset in range(0, len(line), 900):
                quote = line[offset:offset + 900].strip()
                if len(quote) < 24:
                    continue
                score = len(terms & _words(quote))
                # A shared source quota keeps a long chapter from hiding the
                # other specialists' evidence. IDs survive sorting and restarts.
                suggestions.append((score, number, f"P{number}.{index}.{offset}", key, quote))
    used = Counter()
    remaining = 38_000
    for _, number, ident, key, quote in sorted(suggestions, key=lambda v: -v[0]):
        size = len(quote.encode())
        if used[number] + size > 11_000 or size > remaining:
            continue
        used[number] += size
        remaining -= size
        evidence.append({"id": ident, "source_id": key, "quote": quote, "finding": "", "caveat": ""})


def _references(catalog, evidence):
    return [{k: catalog[key][k] for k in ("id", "title", "url", "status", "source_pin") if k in catalog[key]}
            for key in dict.fromkeys(entry["source_id"] for entry in evidence)]


def _reviews(rows):
    collected = []
    for row in rows:
        if row["role"] == "reviewer" and row["status"] == "done":
            collected.append({**json.loads(row["result"]), "focus": json.loads(row["payload"])["focus"]})
    return collected


def context(db, run, common, role, catalog):
    rows = db.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal", (run["id"],)).fetchall()
    evidence = _evidence(rows, catalog)
    if not evidence:
        raise StepError("No source material survived review.")
    plan = json.loads(rows[0]["result"])
    draft = next((json.loads(t["result"]) for t in reversed(rows)
                  if t["role"] in ("analyst", "revision_analyst") and t["status"] == "done"), None)
    # Reviewers see the identical draft and evidence, never a colleague's vote.
    return {
        **common, "objective": plan["objective"], "evidence": evidence, "sources": _references(catalog, evidence),
        "questions_without_results": [json.loads(t["payload"])["question"] for t in rows
                                      if t["role"] == "researcher" and t["status"] == "failed"],
        "draft": draft, "objections": _reviews(rows) if role == "revision_analyst" else [],
    }


def request(swarm, task, context):
    role = task["role"]
    if role == "reviewer":
        schema = object_schema(verdict={"type": "string", "enum": ["approve", "revise"]}, note=STRING)
        instructions = (
            "Independently review the draft. " + REVIEWS[context["payload"]["focus"]] +
            " Evaluate the facts using the source passages, not just the findings. Allow explicit, justified uncertainty. "
            "Approve a partial or inconclusive answer if it accurately explains what cannot be established. "
            "Request revision for any material mistake, missing limit, missed user request or unsupported claim. "
            "Identify all material issues together in this pass, with the correction and passage ID where possible. "
            "Approve if further detail would be optional enrichment. Stay within the owner's question. "
            "Write a specific, actionable note under 520 characters. No URLs or markup."
        )
        # The CLI budget includes reasoning over multiple full source passages.
        tokens = 3600
    else:
        schema = object_schema(
            outcome={"type": "string", "enum": ["supported", "open"]}, answer=STRING,
            steps={"type": "array", "items": object_schema(
                text=STRING, kind={"type": "string", "enum": list(KINDS)},
                evidence_ids={"type": "array", "items": {"type": "string", "enum": [e["id"] for e in context["evidence"]]}})},
            counterpoint=STRING, limit=STRING, next_check=STRING,
        )
        instructions = (
            "You lead a Syscoin research team. Give a direct, concise, non-promotional answer to the actual question. "
            "Start with the decisive point, in plain language. For advice, make a concrete recommendation. "
            "Do not mention the workflow, internal roles or previous drafts. Use plain text, no links or inline citations. "
            "Build the answer from the supplied passages. If present you must cite relevant pull- and observation- "
            "sources in your steps. Preserve the time and scope of observations. Never infer a root cause from a flag. "
            "For a PR separate code visible in the sample from proposed tests and unverified behavior. "
            "Cite the exact table row or paragraph for every specific "
            "claim. Evidence P entries are additional primary source passages that can close gaps in specialist E reports. "
            "Use them to cross-check findings and cover each part of the question. Never infer details from a title. "
            "Findings are interpretations. Prior context and owner wording "
            "are not evidence. State which network or design the facts apply to. Never infer activation from a plan. "
            "Use outcome open when the central question is unanswered. Give the useful part anyway. "
            "Answer in 2-4 sentences under 700 characters. Then supply 2-6 short, distinct steps, each under 640 characters. "
            "Mark each as a documented fact, inference or assumption and attach 1-6 evidence IDs from the passages. "
            "Make any trade-off concrete. Where the question involves numbers, show inputs, units, arithmetic and bottlenecks. "
            "For incentive questions separate technical capacity, eligibility, who pays whom and what motivates participation. "
            "Distinguish an action from conditions that merely enable it. For verification show what to check and what it proves. "
            "Preserve the strongest counterpoint, a real limit and a specific next check, under 400 characters each. "
            "Do not claim a live measurement, a code review or outreach you haven't performed. "
            "When objections are present, fix every substantive issue without dropping the parts already supported. "
            "Recheck the complete answer against all passages before returning it."
        )
        tokens = 4400
    if task["attempts"] > 1:
        instructions += " The previous response did not pass validation. Use short, complete fields and exact evidence IDs."
    return swarm._request(role, task["model"], context, schema, instructions + " " + MISSION_BRIEF,
                          output_tokens=tokens, timeout=175, effort=task["model_effort"])


def _plain(value, length):
    from .community import INLINE_SECRET
    from .triage import SECRET
    text = _clean(value, length, "plain text")
    if re.search(r"(?i)\b(?:https?|file)://", text) or SECRET.search(text) or INLINE_SECRET.search(text):
        raise StepError("Only plain, public text can be included in a research answer.")
    return text


def validate(role, context, raw):
    try:
        if role == "reviewer":
            if raw["verdict"] not in ("approve", "revise"):
                raise StepError("Invalid review decision.")
            return {"verdict": raw["verdict"], "note": _plain(raw["note"], 700)}
        if raw["outcome"] not in ("supported", "open"):
            raise StepError("Invalid investigation outcome.")
        allowed = {e["id"] for e in context["evidence"]}
        steps = []
        for step in _bounded_items(raw["steps"], 2, 6, "reasoning steps"):
            if step["kind"] not in KINDS:
                raise StepError("Invalid research step.")
            steps.append({"kind": step["kind"], "text": _plain(step["text"], 800),
                          "evidence_ids": _refs(step["evidence_ids"], allowed)})
        if raw["outcome"] == "supported":
            cited = {key for step in steps for key in step["evidence_ids"]}
            for prefix in ("pull-", "observation-"):
                required = {e["id"] for e in context["evidence"] if e.get("source_id", "").startswith(prefix)}
                if required and cited.isdisjoint(required):
                    raise StepError("The conclusion needs the public observation or change that was requested.")
        return {"outcome": raw["outcome"], "answer": _plain(raw["answer"], 900), "steps": steps,
                "counterpoint": _plain(raw["counterpoint"], 600), "limit": _plain(raw["limit"], 600),
                "next_check": _plain(raw["next_check"], 600)}
    except (KeyError, TypeError, StepError) as exc:
        raise StepError("The answer or review needs a valid citation and complete fields.", retryable=True) from exc


def advance(swarm, db, run, rows):
    last = rows[-1]
    ident = run["id"]
    if last["role"] != "reviewer":
        if last["status"] == "failed":
            swarm._abort(db, ident, last["error"])
            return
        for offset, focus in enumerate(REVIEWS, 1):
            title = "Check the supporting evidence" if focus == "Evidence" else "Test the argument and its limits"
            swarm._enqueue(db, run, last["ordinal"] + offset, "reviewer", title, {"focus": focus})
        return

    index = max(i for i, r in enumerate(rows) if r["role"] in ("analyst", "revision_analyst"))
    reviews = _reviews(rows[index + 1:])
    if Counter(r["focus"] for r in reviews) != Counter(REVIEWS.keys()):
        swarm._abort(db, ident, "An independent check could not finish. The answer is still a draft.")
        return
    accepted = all(r["verdict"] == "approve" for r in reviews)
    prior = {review["note"] for review in _reviews(rows[:index]) if review["verdict"] == "revise"}
    new_gaps = any(review["note"] not in prior for review in reviews if review["verdict"] == "revise")
    if new_gaps and sum(t["role"] in ("analyst", "revision_analyst") for t in rows) < MAX_ROUNDS:
        swarm._enqueue(db, run, last["ordinal"] + 1, "revision_analyst", "Resolve the reviewers’ objections")
        swarm._event(db, ident, None, "The team found a gap. Revising the answer before checking it again.")
        return
    result = json.loads(rows[index]["result"])
    catalog = json.loads(run["catalog"])
    evidence = _evidence(rows, catalog)
    cited = {key for step in result["steps"] for key in step["evidence_ids"]}
    evidence = [e for e in evidence if e["id"] in cited]
    supported = accepted and result["outcome"] == "supported"
    if supported:
        from . import change_review
        try:
            topic, reference = change_review.resolve(run["topic"])
            missing_change = reference and not any(
                change_review.matches(catalog[e["source_id"]], topic, reference) for e in evidence)
        except ValueError:
            missing_change = True
        if missing_change:
            supported = False
            result["limit"] = "The answer lacks verified evidence from the requested PR."
    result.update(reviews=reviews, evidence=evidence, sources=_references(catalog, evidence),
                  outcome="supported" if supported else "open", reviewed=accepted)
    if not accepted:
        result["limit"] = "Unresolved review. " + " ".join(r["note"] for r in reviews if r["verdict"] != "approve")
    status = "answered" if supported else "unresolved"
    db.execute("UPDATE runs SET status=?,result=?,updated_at=? WHERE id=?", (status, _packed(result), time.time(), ident))
    swarm._event(db, ident, None, "Both checks passed. The answer is ready." if supported else
                 "The evidence leaves an open question. See the limits and next check.")
