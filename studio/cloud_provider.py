"""Fixed diagnostic vocabulary for previously recorded model receipts."""

from enum import Enum

from . import cloud_understand
from .client_provider import (
    QUOTA_CODES, _AUTH, _CAPACITY, _CONFIG, _DECLINED, _INVALID, _KEY, _LARGE, _LIMIT,
    _NETWORK, _QUOTA, _RATE, _REPLY, _SERVICE, _SIZE, _STOP, _TIMEOUT, _USAGE,
    _delay, _json, _unique, matches_reply,
)


class PrivateIssue(Enum):
    """A withheld adapter result. Never use the primary provider's retry signal."""
    RATE = "Private check was rate limited."
    LATE = "Private check arrived after the deadline."
    DECLINED = "Private check was declined."
    LIMIT = "Private check reached the output token limit."
    TIMEOUT = "Private check timed out."
    INVALID = "Private check returned an unusable reply."
    SERVICE = "Private check provider reported a service error."


# The runtime may show these fixed strings. Never include transport exceptions,
# API error bodies, credentials, or model-generated diagnostics.
SAFE_ERRORS = frozenset({cloud_understand.ERROR,_CONFIG, _SIZE, _KEY, _STOP, _AUTH, _QUOTA, _RATE, _INVALID,
                         _SERVICE, _NETWORK, _TIMEOUT, _LARGE, _DECLINED, _LIMIT, _REPLY, _USAGE, _CAPACITY,
                         *(issue.value for issue in PrivateIssue)})
