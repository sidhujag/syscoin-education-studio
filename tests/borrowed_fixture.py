"""Borrow synchronous test fixtures without swallowing their cleanup failures."""
import asyncio


def fixture_owner(testcase):
    return getattr(testcase, "_fixture_owner", testcase)


def setup_fixture(owner, fixture, *args, **kwargs):
    """Fresh synchronous fixture: register setup cleanups on the running owner.

    For fixtures that only use setUp/addCleanup/enterContext, this preserves
    LIFO ordering, including partially failed setup, and reports the original
    cleanup exception to the owner's unittest result. Do not use for a child
    requiring its own test runner, tearDown, or constructor-time cleanups.
    """
    fixture._fixture_owner = fixture_owner(owner)
    fixture.addCleanup = owner.addCleanup
    fixture.setUp(*args, **kwargs)
    return fixture


async def drain_fixture_executor():
    """Finish canceled-to-thread work before releasing test-only resources."""
    await asyncio.get_running_loop().shutdown_default_executor()
