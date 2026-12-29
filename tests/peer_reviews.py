"""Walk a real peer candidate up its installed reporting line in an isolated test Studio."""
from studio import agent_peer_review, org_peer_methods as methods, org_tool_review


COPY = [dict(input=s, output=s) for s in ("Another public example.", "A different public check.")]
LABELS = [dict(input=f"review first{{{s}}} done", output=s) for s in ("centaur", "orion")]


def report(db, now, card, cases):
    source = methods.source(db, card["awaiting"], card["id"], card["version"], now)
    if source["digest"] != card["digest"]:
        raise AssertionError("Wrong implementation offered.")
    return agent_peer_review.report(dict(record=dict(review=card),artifact=source["manifest"]),cases)


def review(db, now, target, cases=COPY):
    actor, audience, state = db.execute(
        "SELECT actor,audience,state FROM org_peer_entries WHERE id=%s", (target,)).fetchone()
    if audience == "team" and state == "active":
        return
    if state != "pending":
        raise AssertionError("A submitted Studio method must wait for review.")
    managers = org_tool_review.path(db, actor)
    for i, manager in enumerate(managers):
        def pending():
            return next(c for c in methods.reviews(db, manager, now) if c["id"] == methods.key(target))
        card = pending()
        if i == 0:
            methods.act(db, manager, card, now, "evaluate", report=report(db,now,card,cases))
            card = pending()
        elif methods.source(db, manager, card["id"], card["version"], now)["digest"] != card["digest"]:
            raise AssertionError("Wrong implementation offered.")
        if not card["evaluation"]["ok"]:
            raise AssertionError("Independent examples failed.")
        outcome = methods.act(db, manager, card, now, "approve", reason="Reviewed source and passing examples.")
        if outcome["state"] != ("active" if i == len(managers)-1 else "checked"):
            raise AssertionError("Incorrect approval sequence.")
