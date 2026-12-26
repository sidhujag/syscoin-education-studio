"""Owner-visible task status derived from already authorized Work records.

These labels are for display only. The original assignment state, participation
and receipt stamps still govern links, membership and every action.
"""

from typing import NamedTuple

from . import org_peer_tasks
from .peer_participation import reported_help


def _commitments(board, entry):
    # The shared worklog calls an accepted assignment "working". The exact
    # current receipt distinguishes an acceptance from a later progress report,
    # even after a transfer or a second acceptance in the same second.
    key = entry["id"]
    # The task and contribution streams have independent sequence numbers.
    # Reuse the same merge (including delayed releases) as the worklog.
    receipts = {}
    for order, event in enumerate(org_peer_tasks._timeline(board.task_log[key], board.outputs[key])):
        if "kind" in event.keys():
            release = event.get("_release_id")
            ref = ("task", release) if release else ("output", event["id"])
            receipts[ref] = order, "submit"
        else:
            receipts["task", event["id"]] = order, event["step"]
    selected = []
    for source in entry["task"]["commitments"]:
        state = source["state"]
        if state not in ("offered", "working", "changes", "submitted", "approved"):
            continue
        member = source["member"]
        item = {k: source[k] for k in ("member", "at", "body", "from_member", "reviewer",
                                      "contested", "progress") if k in source}
        if source.get("truncated"):
            item["body"] = item["body"][:299] + "…"
        if stamp := source.get("progress_source"):
            item["progress_source"] = dict(at=stamp["at"])
        order, step = receipts[board.task_receipts[key, member]]
        if state == "working" and step != "update":
            state = "accepted"
        selected.append((order, dict(item, state=state)))
    return [item for _, item in sorted(selected, key=lambda pair: pair[0], reverse=True)]


class Peer(NamedTuple):
    lane: str
    state: str
    commitments: list
    picked: dict | None = None

    def assignees(self, claimant):
        # The sender owns a transfer until acceptance. An approved worker
        # remains a participant but has finished their part of the task.
        if self.lane == "done":
            return [c["member"] for c in self.commitments]
        workers = {c["member"] for c in self.commitments
                   if c["state"] in ("working", "accepted", "changes", "submitted")}
        if claimant:
            workers.add(claimant)
        return sorted(workers)


def peer(board, entry, card):
    """Use the most urgent current commitment, newest receipt first within a tie."""
    if (not board.scope.owner or not card or card.get("historical")
            or card["state"] in ("duplicate", "held")
            or (entry["task"].get("curation") or {}).get("step") == "duplicate"):
        return
    people = _commitments(board, entry)
    if card["closed"]:
        # Closing an abandoned task is not a delivery.
        approved = [c for c in people if c["state"] == "approved"]
        return Peer("done", card["state"], approved) if approved else None
    if not board.scope.enabled:
        return Peer("attention", "paused", people)
    if card["state"] in ("question", "revise"):
        return Peer("attention", card["state"], people)
    current = [c for c in people if c["state"] in ("working", "accepted")]
    submitted = [c for c in people if c["state"] == "submitted"]
    priorities = (
        ("attention", "blocked", (c for c in current if c["progress"]["blockers"])),
        ("attention", "changes", (c for c in people if c["state"] == "changes")),
        ("attention", "contested", (c for c in submitted if c.get("contested"))),
        ("attention", "help_requested", (c for c in current if reported_help(c["progress"]))),
        ("review", "submitted", iter(submitted)),
        ("working", "working", (c for c in current if c["state"] == "working")),
        ("ready", "accepted", iter(current)),
    )
    for lane, state, candidates in priorities:
        if picked := next(candidates, None):
            return Peer(lane, state, people, picked)
    if card["state"] == "approved":
        return Peer("review", "approved", people)
    return Peer("ready", card["state"], people)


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
