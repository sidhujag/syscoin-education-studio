"""Owner-visible task status derived from already authorized Work records.

These labels are for display only. The original assignment state, participation
and receipt stamps still govern links, membership and every action.
"""

from typing import NamedTuple

from .peer_participation import reported_help


class Peer(NamedTuple):
    lane: str
    state: str
    assignees: list
    picked: dict | None = None


# A blocked contributor takes precedence over a different contributor's
# submission. Within each priority, use the latest exact receipt.
_PRIORITY = ("blocked", "changes", "contested", "help_requested", "submitted", "working", "accepted")


def _status(person, step):
    state = person["state"]
    if state == "working":
        progress = person["progress"]
        if progress["blockers"]:
            return "blocked"
        if reported_help(progress):
            return "help_requested"
        # Acceptance alone establishes responsibility, not progress.
        return "working" if step == "update" else "accepted"
    if state == "submitted" and person.get("contested"):
        return "contested"
    return state


def peer(board, entry, card):
    """Read only current commitments already resolved by the authorized task projection."""
    if (not board.scope.owner or not card or card.get("historical")
            or card["state"] in ("duplicate", "held")
            or (entry["task"].get("curation") or {}).get("step") == "duplicate"):
        return
    people = entry["task"]["commitments"]
    key = entry["id"]
    if card["closed"]:
        # Closing an abandoned task is not a delivery. Retain the current
        # approvals in receipt order, including same-second reviews.
        approved = [c["member"] for c in people if c["state"] == "approved"]
        approved.sort(key=lambda m: board.task_steps[key, m][0], reverse=True)
        return Peer("done", card["state"], approved) if approved else None

    # Worklog participation includes former contributors. Current owners
    # include the sender of a transfer only until it is accepted.
    workers = {c["member"] for c in people if c["state"] in ("working", "changes", "submitted")}
    if entry["claimant"]:
        workers.add(entry["claimant"])
    assignees = sorted(workers)
    if not board.scope.enabled:
        return Peer("attention", "paused", assignees)
    if card["state"] in ("question", "revise"):
        return Peer("attention", card["state"], assignees)

    best = None
    for person in people:
        if person["state"] not in ("working", "changes", "submitted"):
            continue
        order, step = board.task_steps[key, person["member"]]
        state = _status(person, step)
        rank = _PRIORITY.index(state), -order
        if best is None or rank < best:
            best, selected, picked = rank, state, person
    if best is not None:
        lane = {"submitted": "review", "working": "working", "accepted": "ready"}.get(selected, "attention")
        return Peer(lane, selected, assignees, picked)
    if card["state"] == "approved":
        return Peer("review", "approved", assignees)
    return Peer("ready", card["state"], assignees)


def case(status, active, decision):
    if status == "answered":
        return "done", status
    if not active:
        return "attention", "needs_assignment"
    if decision:
        # The owner answers this request on the case, outside the direction queue.
        return "attention", "needs_decision"
    lane = {"waiting_release": "attention", "uncertain": "attention", "drafted": "review"}
    return lane.get(status, "ready"), status
