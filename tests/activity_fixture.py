"""Keep genuine worker activity reporters inside a disposable fixture lifetime."""
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from studio import agent_activity
from tests.borrowed_fixture import fixture_owner


def track_activity_reporters(testcase, *, owns=lambda agent: True, timeout=10):
    """Drain real reporter threads before closing the fixture's stores.

    Production's best-effort activity sender intentionally does not hold up
    work. Tests, however, must not drop their private schemas while a sender
    still uses them. Keep the actual reporter and its original transport;
    only observe construction. Register after acquiring both stores.
    """
    reporters = []
    create = agent_activity._Reporter

    def remember(*args, **kwargs):
        reporter = create(*args, **kwargs)
        if owns(reporter.agent):
            reporters.append(reporter)
        return reporter

    testcase.enterContext(patch.object(agent_activity, "_Reporter", remember))

    def drain():
        deadline = monotonic() + timeout
        for reporter in reporters:
            with agent_activity._changed:
                thread = reporter.thread
            if thread:
                thread.join(max(0, deadline - monotonic()))
        with agent_activity._changed:
            outstanding = sum(bool(r.sessions or r.thread and r.thread.is_alive())
                              for r in reporters)
        if outstanding:
            raise AssertionError(f"{outstanding} fixture activity reporters did not settle")

    owner = fixture_owner(testcase)
    if not hasattr(owner, "_fixture_activity_drains"):
        owner._fixture_activity_drains = []
    owner._fixture_activity_drains.append(drain)
    testcase.addCleanup(drain)
    return SimpleNamespace(reporters=reporters,drain=drain)


def register_activity_drains(testcase):
    """Newly acquired pool cleanup must also run after any existing senders."""
    for drain in getattr(fixture_owner(testcase), "_fixture_activity_drains", ()):
        testcase.addCleanup(drain)
