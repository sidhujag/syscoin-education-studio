"""Context guard for retained private records."""
from . import org_requests


def private(context):
    return not any(k in context for k in ("decision_request","group_request","team_result")) and org_requests._private(context)
