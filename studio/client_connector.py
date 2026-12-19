"""Portable adapter errors and stable operation identities, independent of any workspace."""
from .agent_store import digest


class Unavailable(ValueError):
    """Authorization or selected material changed. No new write is allowed."""


class WorkspaceOffline(Unavailable):
    """A disconnected store has not revoked any previously received handoff."""


def operation_key(binding, kind, ref, version):
    # Revision fences eligibility, never idempotency. Refreshing permission
    # must not give an older request a second publication identity.
    return digest([binding.workspace, binding.actor, binding.identity, kind, ref, version])
