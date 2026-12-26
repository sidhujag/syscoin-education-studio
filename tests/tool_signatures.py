"""Explicit decisions for synthetic test rosters only. Never used by a worker."""
from studio import agent_tools, org_roster


def sign_release(db, reviewer, key, version, *, now, reason, registry=agent_tools):
    path = org_roster._lineage(db, reviewer)
    for member in path:
        actor = member["id"]
        card, = [r for r in registry.versions(db, actor, review=True, now=now)
                 if (r["id"], r["version"]) == (key, version)]
        assert card["awaiting"] == actor and card["evaluation"]["ok"]
        approved = registry.approve(db, actor, key, version, now=now, reason=reason)
        assert approved == (version if actor == "coordinator" else None)
    return approved
