"""Aster’s personal Studio recall and owner-approved standup lessons."""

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


def _request(context):
    lines = context["discussion"]
    return " ".join(line["text"] for line in lines[-context.get("request_parts", 1):])


def recollect(session, context, now):
    """Query Aster's existing personal memory, then look up earlier calls if relevant."""
    from . import org_aster_context, org_knowledge, org_meet, org_meet_continuity, org_meet_history
    query = _request(context)
    if not query.strip() or not org_meet_history._safe(query):
        return
    normalized = " ".join(org_knowledge._words(query))
    if org_meet_history._CURRENT.search(normalized):
        return
    index = getattr(session.owner.swarm, "org_index", None)
    vector = index.query(query) if index else None
    pinned = []
    with org_store.database(session.owner.path) as db:
        if not session.current(db, now):
            return
        facts = org_aster_context.personal_history(db, query, now)
        hits = org_knowledge.search(db, query, sector="studio", member_id="coordinator",
                                    limit=12, vector=vector)
        for item in hits:
            if item["source"] == SOURCE or not org_aster_context.shareable(item["body"]):
                continue
            if item["member_id"] != "coordinator" and not item["shared"]:
                continue
            if item["body"] in session.bodies or item["score"] < 7:
                continue
            pinned.append(item["id"])
            facts.append({"at": item["created_at"], "via": "Meet" if item["source"] == _ORIGIN
                          else "Studio memory", "text": item["body"]})
            if len(pinned) == 3:
                break
    session.memory_inputs = tuple(pinned)
    if facts:
        context["studio_context"] = sorted(facts, key=lambda item: item["at"], reverse=True)
    # No database lock around connector I/O. Current-room questions should
    # never pick up a value from an earlier call as a substitute.
    words = set(normalized.split())
    if (words & {"dm","messaged","studio","inbox"} and not words & {"meet","call","meeting","voice"}):
        return
    if not (words & {"last","earlier","before","previous","prior","remember","recall","recap",
                          "yesterday","discussed","remembered","reunion","antes","recuerdas","anterior",
                          "ultima","ayer","dije","dijimos","hablamos","acordamos","otra","vez"} or
                 org_meet_history.reference_request(query) or org_meet._question_start(query) or "?" in query):
        return
    with session._lock:
        participant = session._participant
    if participant:
        api, _ = participant
        def read(route):
            if session.cancel.is_set():
                return []
            if isinstance(api, org_meet.Attendee):
                return api(route, timeout=.22)
            return api(route)
        earlier = org_meet_continuity.room_recall(read, now, session.grant.code, query,
                                                 shared_chat=session.grant.shared_chat)
        if earlier:
            context["earlier_calls"] = earlier


_ORIGIN = "Meet takeaway"


def takeaway(text, context):
    """Only a new observation can supply a fact. Old memories are never re-saved."""
    from . import org_aster_context, org_knowledge, org_meet_history
    if not isinstance(text, str) or not text.strip() or len(text)>200:
        return ""
    new = _request(context)
    if (not org_aster_context.shareable(new) or not org_aster_context.shareable(text)
            or re.search(r"\b(?:not|isn.t|wasn.t|never|no es|no era)\s+(?:the |el |la )?\d",new,re.I)):
        return ""
    # Preserve numbers faithfully. A remembered guess or correction from a
    # different discussion cannot silently become a new first-hand fact.
    if not set(re.findall(r"\d+", text)) <= set(re.findall(r"\d+", new)):
        return ""
    if not set(org_knowledge._terms(new)).intersection(org_knowledge._terms(text)):
        return ""
    return text.strip()


def remember(db, now, fact):
    """Use the same searchable, revisable personal notes as normal Studio turns."""
    return org_store.remember(db, now, "coordinator", "personal",
                              {"sector": "studio", "id": "coordinator"},
                              "note", "Meeting takeaway", fact, _ORIGIN)
