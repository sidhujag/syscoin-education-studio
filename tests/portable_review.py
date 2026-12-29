"""Worker review of a deliberately shared artifact. Never read an author's private examples here."""
import json

from studio import org_expenses, org_portable_tools
from tests import portable_history as agent_tools
from studio.agent_connector import Unavailable, operation_key
from studio.agent_store import digest


def _transfer(author, learned, objective, goal, demonstrations, assigned):
    studio, binding = author._studio, author._binding
    op = operation_key(binding, "tool", learned["id"], learned["version"])
    with author.store() as db:
        # A pre-existing private tool selected for reuse was never offered.
        # Bind the generated revision to this goal and its public examples.
        proof = db.execute("""SELECT value,receipt FROM checkpoints
            WHERE phase='learn' AND goal=?""", (goal,)).fetchone()
        if (not proof or learned.get("decision") != "author" or json.loads(proof[0]) != learned
                or json.loads(proof[1]).get("demonstrations") != demonstrations):
            raise Unavailable("That method was not created from the offered examples.")
        prior = db.execute("SELECT state,revision FROM selected WHERE operation=?", (op,)).fetchone()
        if prior and (prior["revision"] != binding.revision or
                      prior["state"] in ("withdrawing", "withdrawn", "failed")):
            raise Unavailable("The original sharing permission or selection changed.")
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            raise Unavailable("The author is paused.")
    with studio._db() as db:
        studio._check(db, author.identity, "tool", expected=binding)
        if org_expenses.current(db) != objective:
            raise Unavailable("The receiving organization's objective changed.")
    if not assigned():
        raise Unavailable("The assignment was withdrawn.")
    if not prior:
        agent_tools.select(author, learned["id"], version=learned["version"])
    if not prior or prior["state"] != "shared":
        author._sync(op, assigned=assigned)
    return op


def _receipt(db, author, op, objective):
    studio, binding = author._studio, author._binding
    studio._check(db, author.identity, "tool", expected=binding)
    transfer = db.execute("""SELECT receipt FROM org_portable_operations
        WHERE operation=%s AND identity=%s AND actor=%s AND revision=%s AND state='shared'
        AND kind='tool' AND objective=%s""", (op, author.identity, binding.actor,
                                             binding.revision, objective)).fetchone()
    if not transfer or org_expenses.current(db) != objective:
        raise Unavailable("A current transfer receipt is required before review.")
    return json.loads(transfer[0])


def inspect_candidate(author, reviewers, learned, *, objective, cases, goal, demonstrations, assigned):
    """Run the blinded check once. Publication requires separate management decisions."""
    op = _transfer(author, learned, objective, goal, demonstrations, assigned)
    studio, binding = author._studio, author._binding
    # Check the reviewer's private slot before entering the shared transaction.
    # Only the coordinator's independent assignment snapshot is read inside it.
    with studio._db() as db:
        data = _receipt(db, author, op, objective)
    reviewer = reviewers.get(data["reviewer"])
    if (not reviewer or reviewer.identity == author.identity or not reviewer._studio
            or reviewer._binding.actor != data["reviewer"] or data["digest"] != learned["digest"]):
        raise Unavailable("The independent reviewer or candidate is unavailable.")
    with reviewer.store() as private:
        if private.execute("SELECT paused FROM person").fetchone()[0]:
            raise Unavailable("The reviewer is paused.")
    with studio._db(write=True) as db:
        if not assigned():
            raise Unavailable("The assignment was withdrawn.")
        if _receipt(db, author, op, objective) != data:
            raise Unavailable("The transfer changed while the reviewer was preparing.")
        reviewer._studio._check(db, reviewer.identity, "review", expected=reviewer._binding)
        key, version, who = data["id"], data["version"], data["reviewer"]
        now = studio._now()
        row, _ = org_portable_tools._version(db, key, version)
        if (row["author"] != binding.actor or row["reviewer"] != who or row["digest"] != learned["digest"]
                or row["state"] not in ("pending", "checked", "approved", "rejected")):
            raise Unavailable("The shared artifact is no longer current.")
        if row["state"] == "rejected" and not row["evidence"]:
            return dict(operation=op, reviewer=who, tool=key, version=version,
                        passed=False, fresh=[0, 0], retained=[0, 0], usage_ref=None)
        try:
            check = agent_tools.evaluate(db, who, key, version, cases, objective=objective,
                                         request_id=digest(["blind", op]), now=now)
            current, _ = org_portable_tools._version(db, key, version)
            if check["ok"] and current["state"] == "checked":
                # A cached test result can outlive the proposal or its route.
                _, remaining = org_portable_tools._review_status(db, current, now)
                if not remaining:
                    raise Unavailable("Recheck the approval request.")
                return dict(tool=key, version=version, awaiting=remaining[0])
        except ValueError:
            raise Unavailable("Recheck the current version and its reporting line.") from None
        if check["ok"] and current["state"] != "rejected" and not org_portable_tools._active(db, key, version, now):
            raise Unavailable("A later version has replaced this release.")
        previous = check.get("regression", {})
        return dict(operation=op, reviewer=who, tool=key, version=version,
                    passed=check["ok"] and current["state"] == "approved",
                    fresh=[0, 0] if check.get("phase") == "transfer" else [check["passed"], check["total"]],
                    retained=[previous.get("passed", 0), previous.get("total", 0)],
                    usage_ref=check["usage_ref"])
