"""Check for sensitive material in a member's shared speaking context."""
import re

from . import org_store

MAX_CHARS = 1400

_PRIVATE = re.compile(
    r"@|://|\b(?:www\.|mailto:|tel:)|\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b"
    r"|\b(?:pass(?:word|code|phrase)|api[ _-]?key|private[ _-]?key|seed[ _-]?phrase|bearer|"
    r"(?:access|refresh|auth)[ _-]?token|client[ _-]?secret|one[ -]?time[ -]?(?:code|password))\b"
    r"|\b[\w-]+[_-](?:key|password|passcode|secret|token)\b"
    r"|\b(?:token|secret|pin|otp|authorization)\b[\"']?\s*(?:[:=]|\bis\b)"
    r"|\bWEBVTT\b|\d{2}:\d{2}[.,]\d{3}\s*-->|\bSpeaker\s+\d+\s*:"
    r"|\"(?:speaker_uuid|speaker_name|timestamp_ms|transcription)\"\s*:",
    re.I,
)

_DOMAIN = re.compile(r"\b[\w-]+\.[a-z]{2,}\b", re.I)

_SOURCE_FILE = re.compile(
    r"(?:^|[\s('\"`])(?:"
    r"(?:src|test|tests|include|lib|studio|scripts|web)/(?:[\w-]+/)*[\w-]+\."
    r"(?:cc|cpp|cxx|hpp|hxx|py|rs|go|js|ts|tsx|java|sol)"
    r"|[\w-]+\.(?:cpp|cxx|hpp|hxx)|(?:test_\w+|\w+_test)\.py"
    r")(?=[.,;:!?]?(?:$|[\s)'\"`]))"
)

def safe_body(text):
    """Accept a complete, plain takeaway or omit it, never cut a qualification."""
    try:
        body = org_store.clean(text, MAX_CHARS)
    except ValueError:
        return ""
    # Screen the original wording for private data, including filenames.
    if _PRIVATE.search(body) or _DOMAIN.search(_SOURCE_FILE.sub(" ", body)):
        return ""
    return body
