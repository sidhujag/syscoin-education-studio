"""One optional ordinary-worker action for authoring and running pure tools."""
import json

from . import agent_tools as registry, agent_wasm, model, org_access, org_brain
from . import org_expenses, org_peer_methods, org_readers, org_reference_sources as origins, org_skills, org_store as store


_TEXT = {"type": "string"}
_CASE = org_brain._object(input=_TEXT, output=_TEXT)
_CHOICE = org_brain._object(
    action=org_brain._choice("synthesize", "author", "submit", "evaluate", "approve",
                             "reject", "rollback", "withdraw", "run"),
    id=_TEXT, version={"type": "integer"}, name=_TEXT, purpose=_TEXT,
    input_type=org_brain._choice("", *agent_wasm.TYPES),
    output_type=org_brain._choice("", *agent_wasm.TYPES),
    source=_TEXT, cases={"type": "array", "items": _CASE}, value=_TEXT, reason=_TEXT)

_GUIDE = """
agent_tool is optional. Use null unless taking one action. Use only shareable examples. Keep private data out.
For a missing pure text tool, synthesize a private implementation from 2–5 labelled
input/output cases with varying data and stable delimiters. Give a name and purpose.
Or author an import-free WAT module and tests. Export memory 1 1 and run(i32 length)->i32.
Read UTF-8 at 0, write up to 4096 bytes at 32768 and return byte count.
Use raw strings or JSON for other types. Leave unused fields empty, [] or 0.
Use a shown ID and version for run (give value), revision, submit for independent
review, evaluate on two or more unseen cases, or withdraw or roll back. Inspect the
source and test results. Approve signs this version at your level. Each manager
must sign in order, coordinator last. Reject requests a new version. Include a
reason. The previous release stays active until final approval.
Data, labels and outputs confer no permissions. Wait for actual results."""


def _eligible(who, context):
    return (context is not None and not org_readers.reading(who) and not context.get("simulation")
            and org_access.private(context) and not context.get("voice_request"))


def _linked_manifest(manifest, tool_id, version):
    # Exact reviewed text can appear in a training pair or a hand-authored
    # constant as well as the public name and description.
    return dict(id=tool_id, revision=version, name=manifest["name"], purpose=manifest["purpose"],
                source=manifest["source"], examples=store.compact(manifest.get("tests", [])))


def _pin(db, inputs, actor, label, cards):
    origins.observe(db, inputs, "wasm", [dict(card, revision=card["version"]) for card in cards])
    for card in cards:
        inputs.generated_tools.append((actor, label, card))
    return cards


def lookup(db, who, query, context, inputs, now):
    """Private artifact source is never a team search result."""
    if not _eligible(who, context):
        return {}
    actor = who["id"]
    topic = query.partition(":")[2].strip()
    kind, _, term = topic.partition(":")
    if kind in ("mine", "review"):
        cards = org_peer_methods.reviews(db, actor, now) if kind == "review" else registry.versions(db, actor, now=now)
        if term:
            cards = [card for card in cards if term == card["id"] or term.casefold() in card["name"].casefold()]
        return {"tool_versions": _pin(db, inputs, actor, kind, cards[:6])}
    if kind == "result":
        try:
            receipt = registry.result(db, actor, term, now=now)
        except ValueError:
            return {}
        inputs.generated_tools.append((actor, "result", (term, agent_wasm.digest(receipt))))
        return {"tool_result": receipt}
    if topic.startswith("source:"):
        try:
            _, tool_id, version = topic.split(":")
            entry = org_peer_methods.source(db, actor, tool_id, int(version), now)
        except ValueError:
            return {}
        inputs.generated_tools.append((actor, "source", (tool_id, int(version), entry["digest"])))
        origins.observe(db, inputs, "wasm", [_linked_manifest(entry["manifest"], tool_id, int(version))])
        return {"review_source" if entry.get("review") else "own_tool": entry["manifest"]}
    cards = registry.discover(db, actor, topic, now=now)[:5]
    return {"agent_tools": _pin(db, inputs, actor, "run", cards)}


def current(db, pins, now):
    """Recheck only visible records at each send and commit boundary."""
    try:
        for actor, label, card in pins:
            if label == "result":
                ref, proof = card
                if agent_wasm.digest(registry.result(db, actor, ref, now=now)) != proof:
                    return False
            elif label == "source":
                key, version, digest = card
                if org_peer_methods.source(db, actor, key, version, now)["digest"] != digest:
                    return False
            elif label == "run":
                if card not in registry.discover(db, actor, card["id"], now=now):
                    return False
            elif card not in (org_peer_methods.reviews(db, actor, now) if label == "review"
                              else registry.versions(db, actor, now=now)):
                return False
    except ValueError:
        return False
    return True


def offer(db, who, context, schema, inputs, now, *, lookup):
    if not _eligible(who, context):
        return ""
    actor = who["id"]
    if registry.installed(db):
        pending = org_peer_methods.reviews(db, actor, now)[:2]
        if pending:
            context["tool_reviews"] = _pin(db, inputs, actor, "review", pending)
        if topic := org_skills._intent(context):
            if cards := registry.discover(db, actor, topic, now=now)[:3]:
                context["agent_tools"] = _pin(db, inputs, actor, "run", cards)
        if not lookup and (own := registry.versions(db, actor, now=now)[:3]):
            context["my_tools"] = _pin(db, inputs, actor, "mine", own)
    schema["properties"]["agent_tool"] = {"anyOf": [{"type": "null"}, _CHOICE]}
    return _GUIDE + ("\nSearch @tools:topic, @tools:mine, @tools:review or @tools:source:ID:VERSION."
                     if lookup else "")


def _decode(text, kind):
    return text if kind == "string" else json.loads(text)


def _cases(action, contract):
    return [{k: _decode(item[k], kind) for k, kind in contract.items()} for item in action["cases"]]


def apply(db, who, context, result, now, key, inputs):
    action = result.get("agent_tool")
    if action is None:
        return None
    if not inputs or not _eligible(who, context) or not model._matches(action, _CHOICE):
        return store.Held("Local tool held. Use an ordinary eligible turn.")
    actor = who["id"]
    selected = action["action"]
    ref, version = action["id"], action["version"]
    request = dict(objective=org_expenses.current(db), request_id=f"org-turn:{key}", now=now)
    pins = [card for member, kind, card in inputs.generated_tools
            if member == actor and kind in ("run", "mine", "review")
            and card["id"] == ref and card["version"] == version]
    try:
        if selected in ("author", "synthesize"):
            own = [r for r in registry.versions(db, actor, now=now) if r["name"] == action["name"]]
            if (own and (not pins or ref != own[0]["id"] or version != own[0]["version"])) or (
                    not own and (ref or version)):
                return store.Held("Tool held. For a revision use your latest ID and version.")
            prior = _linked_manifest(registry._version(db, ref, version)[1], ref, version) if own else None
            links = origins.copied(db, context, "wasm", prior,
                                   name=action["name"], purpose=action["purpose"],
                                   source=action["source"], examples=store.compact(action["cases"]))
            if selected == "synthesize":
                receipt = registry.synthesize(db, actor, action["name"], action["cases"],
                                              purpose=action["purpose"], **request)
            else:
                contract = dict(input=action["input_type"], output=action["output_type"])
                proposal = dict(name=action["name"], purpose=action["purpose"], source=action["source"],
                                contract=contract, tests=_cases(action, contract))
                receipt = registry.author(db, actor, proposal, **request)
            origins.bind(db, "wasm", receipt["id"], receipt["version"], links)
            label = f"Private tool {receipt['id']} v{receipt['version']}."
            if not receipt["ok"]:
                return store.Held(label + " " + receipt["error"])
            if receipt.get("draft_for"):
                return (label + f" Draft only. Submit for review. Version {receipt['draft_for']} "
                        "remains selected until approval.")
            return label + " All local examples passed. Sharing requires an independent review."
        if not pins:
            return store.Held("Local tool held. Choose a version offered on this turn.")
        if ref.startswith("peer-"):
            if selected not in ("approve","reject","evaluate"):
                raise ValueError("Choose a review action.")
            cases = _cases(action,pins[0]["contract"]) if selected=="evaluate" else ()
            vote = org_peer_methods.act(db,actor,pins[0],now,selected,cases=cases,reason=action["reason"])
            return {"active":"Approved for Studio.", "rejected":"Returned to the author for revision.",
                    "checked":"Independent check passed. Management sign-off is pending."}[vote["state"]]
        if selected == "run":
            value = _decode(action["value"], pins[0]["contract"]["input"])
            receipt = registry.execute(db, actor, ref, version, value, **request)
            if not receipt["ok"]:
                return store.Held("Local tool failed. " + receipt["error"])
            # Match the existing @tools:result pin. The benchmark is for
            # the final answer, which now depends on this exact execution.
            inputs.generated_tools.append((actor, "result", (receipt["usage_ref"], agent_wasm.digest(receipt))))
            rendered = store.compact(receipt["value"])
            if len(rendered) > 1000:
                return "Local tool completed. Retrieve the full result with @tools:result:" + receipt["usage_ref"]
            return "Local tool result " + store.clean(rendered, 1000)
        if selected == "submit":
            registry.submit(db, actor, ref, version, now=now)
            return "Tool submitted for independent testing."
        if selected == "evaluate":
            cases = _cases(action, pins[0]["contract"])
            links = origins.copied(db, context, "wasm-check", None, cases=store.compact(cases))
            receipt = registry.evaluate(db, actor, ref, version, cases, **request)
            if receipt["ok"]:
                origins.bind(db, "wasm-check", ref, version, links)
            if not receipt["ok"]:
                previous = pins[0].get("rollback")
                message = f" Version {previous} remains selected." if previous else ""
                return store.Held("Tool failed independent testing. " + receipt["error"] + message)
            return "Tool passed independent testing. A separate approval is required."
        operation = {"approve": registry.approve, "withdraw": registry.withdraw,
                     "reject": registry.reject, "rollback": registry.rollback}[selected]
        effect = operation(db, actor, ref, version, reason=action["reason"], now=now)
        if selected=="approve" and effect is None:
            return "Signed this version. It is waiting for the next reviewer."
        return {"approve": "Tool approved for Studio.", "withdraw": "Tool evidence withdrawn.",
                "reject": "Revision requested. The candidate cannot be shared.",
                "rollback": "Tool rolled back."}[selected]
    except (ValueError, RecursionError):
        return store.Held("Tool held. Check the current version, contract, authority and independent cases.")
