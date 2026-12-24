"""Service-plane lifecycle guards, not model or resource authorization.

Independent requests still need the exact signed seat, action, grant, resource
and lease checks at their own dispatch boundary. Old hosted receipts may be
reconciled after Stop or an obsolete epoch, never turned into a new send.
"""
from . import org_store


def shutdown(swarm):
    stop = getattr(swarm, "org_shutdown", None)
    return stop is not None and stop.is_set() is True


def maintenance_allowed(db, swarm, *, epoch=None):
    if shutdown(swarm):
        return False
    ctl = org_store.settings(db)
    return not ctl["enabled"] or (epoch is not None and epoch != ctl["epoch"])
