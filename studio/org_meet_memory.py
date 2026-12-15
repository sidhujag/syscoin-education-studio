"""Aster's owner-approved standup lessons, separate from general Studio recall."""

from dataclasses import dataclass, field
import re

from . import org_store


SOURCE = "Approved for standup"
MAX_LESSONS = 5
MAX_CHARS = 1400

# Restrict the audience and author before reading any text. Missing attribution
# is not approval. Neither titles nor the rest of the owner's library travel.
_APPROVED = """
    SELECT n.id,n.body FROM org_notes n JOIN org_authors a ON a.note_id=n.id
    WHERE n.sector='studio' AND n.member_id='coordinator' AND n.group_id='' AND n.shared=0
      AND n.kind='lesson' AND n.source=? AND a.author='owner'
      AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
"""
# In addition to Studio's standard credential checks, reject contact details,
# meeting links/codes, short credentials and recognizable caption exports.
_PRIVATE = re.compile(
    r"@|://|\b(?:www\.|mailto:|tel:)|\b[\w-]+\.[a-z]{2,}\b|\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b"
    r"|\b(?:pass(?:word|code|phrase)|api[ _-]?key|private[ _-]?key|seed[ _-]?phrase|bearer|"
    r"(?:access|refresh|auth)[ _-]?token|client[ _-]?secret|one[ -]?time[ -]?(?:code|password))\b"
    r"|\b[\w-]+[_-](?:key|password|passcode|secret|token)\b"
    r"|\b(?:token|secret|pin|otp|authorization)\b[\"']?\s*(?:[:=]|\bis\b)"
    r"|\bWEBVTT\b|\d{2}:\d{2}[.,]\d{3}\s*-->|\bSpeaker\s+\d+\s*:"
    r"|\"(?:speaker_uuid|speaker_name|timestamp_ms|transcription)\"\s*:",
    re.I,
)


def safe_body(text):
    """Accept a complete, plain takeaway or omit it, never cut a qualification."""
    try:
        body = org_store.clean(text, MAX_CHARS)
    except ValueError:
        return ""
    return "" if _PRIVATE.search(body) else body


@dataclass(frozen=True, slots=True)
class Snapshot:
    _entries: tuple[tuple[int, str], ...] = field(repr=False)

    @property
    def ids(self):
        return tuple(key for key, _ in self._entries)

    @property
    def bodies(self):
        return tuple(body for _, body in self._entries)

    def current(self, db, now):
        """Recheck these exact revisions in the caller's send transaction."""
        if not self._entries:
            return True
        rows = db.execute(_APPROVED + " AND n.id IN (SELECT value FROM json_each(?))",
                          (SOURCE, org_store.compact(self.ids)))
        return dict(rows) == dict(self._entries)


def snapshot(db):
    """Freeze the newest whole eligible lessons that fit this meeting."""
    entries = []
    remaining = MAX_CHARS
    for key, text in db.execute(_APPROVED + " ORDER BY n.created_at DESC,n.id DESC", (SOURCE,)):
        body = safe_body(text)
        if not body or len(body) > remaining:
            continue
        entries.append((key, body))
        remaining -= len(body)
        if len(entries) == MAX_LESSONS or not remaining:
            break
    return Snapshot(tuple(entries))
