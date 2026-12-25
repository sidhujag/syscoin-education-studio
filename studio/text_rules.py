"""Shared text validation for chats, team members and code reviews."""
import re
from unicodedata import normalize


CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

INLINE_SECRET = re.compile(
    r"\b(?:[A-Za-z][\w.-]*[_-])?(?:api[_-]?key|(?:access|auth|refresh)[_-]?token|client[_-]?secret|password)"
    r"""["']?\s*[:=]\s*["']?[A-Za-z0-9_./+=!-]{16,}""",
    re.IGNORECASE,
)


SECRET = re.compile(
    r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_-]{16,}\b|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/-]{20,}\b"
    r"|https?://[^/\s:@]+:[^/\s@]+@",
    re.IGNORECASE,
)


def canonical_casefold(text):
    """Match canonically equivalent text without removing accents or punctuation."""
    return normalize("NFC", normalize("NFD", text).casefold())
