"""Shared text validation for chats, team members and code reviews."""
from collections import Counter
import re
import unicodedata
from urllib.parse import urlsplit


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
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold())


# Match the portal's ASCII scheme-prefix boundary, not Unicode word
# boundaries: East Asian prose may place a URL directly after a word.
_URL = re.compile(r'(?<![A-Za-z0-9_+.-])(?ai:https?)://')
_OPEN = {")": "(", "]": "[", "}": "{",
         "）": "（", "］": "［", "｝": "｛", "】": "【", "」": "「", "』": "『", "》": "《", "〉": "〈"}


def prose_links(body):
    """Mirror the chat renderer's trailing punctuation and balanced brackets."""
    found = {}
    cursor = 0
    while match := _URL.search(body, cursor):
        start, cursor = match.span()
        wrapper = body[start-1] if start else ""
        # Pair brackets in reading order. Remember where the URL would end
        # if a possible wrapper before a path, query or fragment is final.
        depth = Counter()
        cut, boundary = cursor, None
        while cursor < len(body):
            c = body[cursor]
            if c.isspace() or c in '\ufeff<>"\x60':
                break
            cursor += 1
            if c in _OPEN.values():
                if boundary is not None and _URL.match(body, cursor):
                    break
                depth[c] += 1
            elif c in _OPEN:
                opener = _OPEN[c]
                if not depth[opener]:
                    if opener == wrapper:
                        boundary = cut
                        if not body.startswith(("/", "?", "#"), cursor):
                            break
                    continue
                depth[opener] -= 1
            elif c in ".,!?:;’”»'。，、！？،؛؟۔":
                continue
            cut = cursor
        if not (wrapper == "<" and body.startswith(">", cursor)):
            cursor = boundary if boundary is not None else cut
        url = body[start:cursor]
        if "\\" in url or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in url):
            continue
        if len(url.encode("utf-16-le")) > 4096:
            continue
        try:
            parts = urlsplit(url)
            if (not parts.hostname or "@" in parts.netloc or "%" in parts.netloc
                    or parts.port == 0):
                continue
        except ValueError:
            continue
        found[url] = None
    return list(found)
