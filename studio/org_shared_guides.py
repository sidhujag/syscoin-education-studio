"""A read-only selection for a worker exploring methods on its own initiative.

Unlike a personal history lookup this is a public question. An existing signed
use receipt is enough to recheck the exact result without storing another copy.
"""
import json

from . import org_agent_library, org_peer_access, org_peer_resources as resources
from . import org_store as store
from .agent_store import digest, encode, identifier


def _read(scope, data):
    db, actor = scope.db, scope.actor
    if (not scope.direction or not data.get("grant")
            or data["grant"] != resources._token(db, scope, "knowledge")):
        raise store.Conflict(resources._CHANGED)
    from . import org_field_reports
    query = store.clean(data.get("query"),180,"reference topic",optional="before" in data)
    query = query.removeprefix("@guides:").strip()
    if "before" in data:
        before = store.integer(data["before"],0,2**63-1,"earlier reports")
        result = []
        for item in org_field_reports.matches(scope,query,limit=12,before=before):
            if len(encode([*result,item]).encode())>6000:
                break
            result.append(item)
        return result
    if not query:
        raise ValueError("Choose a public topic to research.")
    if key := org_agent_library.citation(query):
        cards = org_agent_library.cited(db, scope.now, actor, scope, {"knowledge": True, "tools": False}, key)
        items = next(iter(cards.values()), [])
        return items if len(encode(items).encode()) <= 6000 else []
    # Screen the same public projection as exact citations and signed
    # history, before the guide limit. Restricted examples cannot displace
    # an eligible result or escape through this older topic lookup.
    cards = org_agent_library.matching_guides(db, scope.now, actor, scope,
                                              {"knowledge": True, "tools": False},
                                              "@guides:" + query, 6, None)
    reports = org_field_reports.matches(scope, query)
    # Deliberately exclude conversations, private notes, team shelves and
    # executable artifacts. Member contributions retain their actual results.
    field = org_agent_library._board(scope, {"knowledge": True, "tools": False}, query)["contributions"]
    result = []
    # Keep the complete startup chapters when a topic has many observations.
    for item in [*cards, *reports, *field[:2]]:
        if len(encode([*result, item]).encode()) <= 6000:
            result.append(item)
    return result


def current(scope, event):
    db = scope.db
    event = store.integer(event, 1, 2**53-1, "reference use")
    if org_peer_access.installed(db, "org_peer_use"):
        prior = db.execute("""SELECT request,binding,result_digest FROM org_peer_use
            WHERE id=%s AND actor=%s AND resource='knowledge'""", (event,scope.actor)).fetchone()
        if prior and prior["binding"] == resources._token(db, scope, "knowledge"):
            data = json.loads(prior["request"])["data"]
            if data.get("action") == "guides":
                result = _read(scope, data)
                if digest(result) == prior["result_digest"]:
                    return result
    raise store.Conflict("Refresh the guide and the evidence before sharing.")


def exchange(scope, signed, data):
    if data.get("action") == "guide_check" and set(data)=={"action","reference"}:
        try:
            return dict(cards=current(scope,data["reference"]))
        except store.Conflict:
            # A confirmed change retires the old read. Network interruptions
            # have no signed answer and may be retried.
            return dict(current=False)
    if set(data)-{"before"}!={"action","grant","purpose","query","operation"} or data["action"]!="guides":
        raise ValueError("Describe the reference lookup.")
    purpose = resources._purpose(data["purpose"])
    op = digest(["guides", scope.grant, identifier(data["operation"])])
    if org_peer_access.installed(scope.db, "org_peer_use"):
        prior = scope.db.execute("""SELECT id,request FROM org_peer_use
            WHERE actor=%s AND resource='knowledge' AND operation=%s""",(scope.actor,op)).fetchone()
        if prior:
            if json.loads(prior["request"])["data"]!=data:
                raise store.Conflict("Use a new operation for a different topic.")
            return dict(reference=prior["id"],cards=current(scope,prior["id"]))
    cards = _read(scope, data)
    event = resources._record(scope.db, scope, "knowledge", signed, purpose,
                              f"Read {len(cards)} shared references.", cards, operation=op)
    return dict(reference=event, cards=cards)
