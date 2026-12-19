"""Current Studio references for a placed independent member. No tool or artifact access."""
from heapq import nlargest
from itertools import islice, zip_longest
import re

from . import org_agent_history, org_arrivals, org_delivery, org_guides
from . import org_knowledge as knowledge, org_meet_history, org_meet_memory
from . import org_peer_dialogue, org_peer_resources as resources, org_peers, org_store as store
from .agent_history import PURPOSE
from .agent_store import digest, encode


_LIMIT = 13_000
_LINK = re.compile(r"""https?://[^\s<>"'`]+""", re.I)
_NOTE = ("id", "kind", "title", "body", "source", "created_at")
_CONTRIBUTION = ("id", "actor", "name", "target", "format", "title", "body", "source", "created",
                 "version", "checks", "uses", "local_checks", "local_uses", "recommended", "contested")


def _access(db, now, actor):
    org_agent_history._placement(db, now, actor)
    scope = resources._scope(db, now, actor)
    # An older Start can permit personal history without opening shared resources.
    live = scope if scope and scope.direction else None
    return scope, {key: resources._token(db, live, key) for key in ("knowledge", "tools")}


def binding(db, now, actor):
    """An unchanged result cannot revive an earlier placement or restored grant."""
    scope, grants = _access(db, now, actor)
    return digest([scope.grant if scope else None, grants])


def _public(match):
    # Only preserve ordinary public documentation references. Never resolve a link.
    try:
        url = org_guides._card(dict(url=match[0], title="Reference", summary="Shared source"))["url"]
        if not org_meet_history._PRIVATE.search(url) and org_peer_dialogue._safe(
                url.split("://", 1)[1].replace(".", " ")):
            return url
    except ValueError:
        pass
    return "[link omitted]"


def _safe(text):
    if len(text) <= org_meet_memory.MAX_CHARS:
        return org_peer_dialogue.reference_safe(text)
    # Notes may exceed the chat length limit. Apply the same screens to the
    # full text so an identifier or a qualification cannot straddle excerpts.
    try:
        store.clean(text, knowledge.MAX_BODY)
    except ValueError:
        return False
    return not (org_meet_history._PRIVATE.search(text) or org_meet_memory._PRIVATE.search(text)
                or org_meet_memory._DOMAIN.search(org_meet_memory._SOURCE_FILE.sub(" ", text))
                or org_delivery.REFERENCE.search(text) or org_peer_dialogue.reference_confidential(text))


def _item(row, fields):
    item = {k: row[k] for k in fields}
    for key in ("title", "body", "source", "name"):
        text = item.get(key)
        if not text:
            continue
        # Screen the surrounding text independently of the approved URL syntax.
        if not _safe(_LINK.sub("link", text)):
            return None
        item[key] = _LINK.sub(_public, text)
    return item


def _notes(db, actor, query, vector, limit):
    sector = store.member(db, actor)["sector"]

    def search(ids=None):
        return knowledge.search(db, query, only_scope="shared", member_id=actor, sector=sector,
                                limit=knowledge.MAX_RESULTS, vector=vector, ids=ids)

    rows = search()
    for row in rows:
        if item := _item(row, _NOTE):
            yield item
    if len(rows) < knowledge.MAX_RESULTS:
        return
    # The first shortlist can consist entirely of ineligible text. Only on
    # exhausting it, rank the remaining shared IDs under the same search rules.
    seen = {r["id"] for r in rows}
    remaining = (key for key, in db.execute("""SELECT id FROM org_notes WHERE shared=1
        AND withdrawn_at IS NULL AND superseded_by IS NULL""") if key not in seen)

    def extra():
        while batch := list(islice(remaining, knowledge.MAX_RESULTS)):
            for row in search(batch):
                if item := _item(row, _NOTE):
                    yield row["score"], row["created_at"], row["id"], item
    for entry in nlargest(limit + 1, extra()):
        yield entry[-1]


def _board(scope, grants, query):
    terms = set(islice(dict.fromkeys(knowledge._terms(query)), knowledge.MAX_TERMS))
    found = {"tools": [], "contributions": []}
    if not any(grants.values()):
        return found
    # Board already projects every page against today's audience, parent,
    # author, version and validation history. fetch() would read the artifact.
    for row in org_peers.Board(scope).records.values():
        if (row["kind"] != "contribution" or row["state"] != "active"
                or row["audience"] != "studio" or row.get("oversight")):
            continue
        if row["format"] == "tool" and grants["tools"]:
            category, fields = "tools", (*_CONTRIBUTION, "fingerprint")
        elif row["format"] in ("note", "recipe") and grants["knowledge"]:
            category, fields = "contributions", _CONTRIBUTION
        else:
            continue
        item = _item(row, fields)
        if item:
            text = " ".join(item[k] for k in ("title", "body", "source", "name"))
            score = len(terms.intersection(knowledge._terms(text, index=True, subphrases=True)))
            if score or not query:
                found[category].append((score, item["recommended"], item["id"], item))
    return {key: [r[-1] for r in sorted(rows, reverse=True)] for key, rows in found.items()}


def page(db, now, actor, query, *, limit=6, vector=None):
    """One read-only, repeatable projection. Keep complete items from each category."""
    scope, grants = _access(db, now, actor)
    limit = store.integer(limit, 1, 20, "reference count")
    query = store.clean(query, knowledge.MAX_QUERY, "search", optional=True)
    topic = query.removeprefix("@guides:").strip()
    notes = _notes(db, actor, topic, vector, limit) if grants["knowledge"] else ()
    candidates = dict(notes=notes, **_board(scope, grants, topic))
    result = dict(notes=[], contributions=[], tools=[], truncated=False)
    if grants["knowledge"]:
        from . import org_field_reports
        reports = org_field_reports.matches(scope, query, limit+1, vector=vector)
        if reports:
            candidates["lessons"] = reports
            result["lessons"] = []
    guides = org_guides.references(db, now, actor, query, limit=limit, shared=bool(grants["knowledge"]),
                                   vector=vector)
    if guides:
        # Keep complete cards, balanced with field reports from actual members.
        candidates = dict(guides=guides, **candidates)
        result["guides"] = []
    for group in zip_longest(*(islice(rows, limit + 1) for rows in candidates.values())):
        for key, item in zip(candidates, group):
            if item is not None:
                result[key].append(item)
                if len(result[key]) > limit or len(encode(result).encode()) > _LIMIT:
                    result[key].pop()
                    result["truncated"] = True
    return result


def record(db, now, actor, signed, page, *, purpose):
    """Record the separately authenticated selector in the page transaction.

    Managers inspect the original signature. A mail, query or delivery packet
    must never be stored here. Rechecks can have fresh serials and nonces.
    """
    scope, grants = _access(db, now, actor)
    data = signed.get("data") if isinstance(signed, dict) else None
    if (not isinstance(data, dict) or set(signed) != org_arrivals._FIELDS | {"signature"}
            or signed["action"] != "reference-search" or signed["invitation"]
            or scope and scope._arrivals.get(actor) != (signed["identity"], signed["reference"], "placed")
            or purpose != PURPOSE or set(data) != {"selector", "purpose"} or data["purpose"] != purpose
            or not org_arrivals._hex(data["selector"], 64)):
        raise ValueError("Sign only the reference selector and its purpose.")
    groups = {"knowledge": dict(notes=page["notes"], contributions=page["contributions"]),
              "tools": page["tools"]}
    counts = dict(knowledge=len(page["notes"]) + len(page["contributions"]), tools=len(page["tools"]))
    for category in ("guides","lessons"):
        if grants["knowledge"] and page.get(category):
            groups["knowledge"][category] = page[category]
            counts["knowledge"] += len(page[category])
    if any(counts[key] and not grants[key] for key in groups):
        raise store.Conflict(resources._CHANGED)
    events = {}
    for key, items in groups.items():
        if grants[key]:
            operation = digest(["reference-search", grants[key], data["selector"], items])
            label = "shared references" if key == "knowledge" else "method descriptions"
            events[key] = resources._record(db, scope, key, signed, purpose, f"Read {counts[key]} {label}.",
                                            items, operation=operation)
    return events
