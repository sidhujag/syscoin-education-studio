"""Borrow synchronous test fixtures without swallowing their cleanup failures."""
import asyncio


def fixture_owner(testcase):
    return getattr(testcase, "_fixture_owner", testcase)


def borrow_fixture(owner, fixture):
    """Forward synchronous fixture cleanups before any resource acquisition.

    Works with setUp and explicit fixture methods such as connect/workspace.
    Do not use for a child requiring its own runner, teardown, or constructor
    cleanups. The running owner reports errors with the original LIFO order.
    """
    fixture._fixture_owner = fixture_owner(owner)
    fixture.addCleanup = owner.addCleanup
    return fixture


def setup_fixture(owner, fixture, *args, **kwargs):
    """Borrow a fresh synchronous fixture, then run its setup."""
    borrow_fixture(owner,fixture).setUp(*args, **kwargs)
    return fixture


async def drain_fixture_executor():
    """Finish canceled-to-thread work before releasing test-only resources."""
    await asyncio.get_running_loop().shutdown_default_executor()
