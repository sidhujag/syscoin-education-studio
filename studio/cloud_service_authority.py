"""Shared service-plane lifecycle guard, not operation authorization."""


def shutdown(swarm):
    stop = getattr(swarm, "org_shutdown", None)
    return stop is not None and stop.is_set() is True
