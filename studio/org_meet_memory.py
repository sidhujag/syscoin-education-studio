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
# Only isolated source references can be mistaken for a bare domain. Require
# a repository path for ambiguous suffixes (.py, .rs, .cc), except for test
# modules whose underscore already distinguishes them from host names.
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


def recollect(session, context, now, *, prior=""):
    """Read first-hand statements, notes and earlier meetings for this same question."""
    from . import org_aster_context, org_episodes, org_knowledge, org_meet, org_meet_continuity, org_meet_history
    from . import org_perspective, org_recall, org_lineage, org_coordination
    question = _request(context)
    if not question.strip() or not org_meet_history._safe(question):
        return
    query = org_episodes.lookup(question, prior)
    scope = org_episodes.scope(query)
    if scope == "current":
        return
    words = set(org_knowledge._words(query))
    index = getattr(session.owner.swarm, "org_index", None)
    vector = index.query(query) if index else None
    with org_store.database(session.owner.path) as db:
        if not session.current(db, now):
            return
        hits = org_knowledge.search(db, query, sector="studio", member_id="coordinator",
                                    limit=12, vector=vector)
        if org_coordination.integrated(db):
            hidden = org_lineage.Inputs().filter(db,now,"note",[r["id"] for r in hits])
            hits = [h for h in hits if h["id"] not in hidden]
        views = org_perspective.describe(db,"coordinator",[r["id"] for r in hits])
        notes = [h["id"] for h in hits if h["source"]==_ORIGIN and h["score"]>=7]
        session.episode_rows = {}
        facts = org_episodes.statements(db, query, now, index, vector, notes=notes,
                                        evidence=session.episode_rows)
    pinned = [item["note"] for item in facts if "note" in item]
    seen = {i["text"].casefold() for i in facts}
    for item in hits:
        if item["source"] in (SOURCE,_ORIGIN) or scope=="previous":
            continue
        if item["member_id"] != "coordinator" and not item["shared"]:
            continue
        if scope=="studio" and facts:
            break
        if item["body"] in session.bodies or item["score"] < 7 or item["body"].casefold() in seen:
            continue
        view = views.get(item["id"])
        # Share a relevant idea, never private relationship impressions or their rationale.
        if view and view["kind"] in ("relationship","place"):
            continue
        wording = item["body"].split("\n",1)[0] if view else item["body"]
        if not org_aster_context.shareable(wording):
            continue
        if len(pinned)>=3:
            break
        pinned.append(item["id"])
        seen.add(item["body"].casefold())
        fact = {"at":item["created_at"], "via":"Studio memory", "text":wording}
        if view:
            fact.update(via="personal interpretation",confidence=view["confidence"],
                        salience=org_recall.salience(now-item["created_at"],view=view))
        facts.append(fact)
    session.memory_inputs = tuple(pinned)
    if facts:
        context["studio_context"] = [
            {"age": max(0, now-item["at"]), **{k:v for k,v in item.items() if k not in ("at","note")}}
            for item in sorted(facts, key=lambda item: (item.get("sender")=="you",-item["at"]))]
    # No database lock around connector I/O. A specific conversation is a
    # source request, not an invitation to substitute an older one.
    if scope=="studio":
        return
    if not (scope=="previous" or words & {"last","earlier","before","previous","prior","remember","recall","recap",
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
                                                 shared_chat=session.grant.shared_chat, include_time=True)
        if earlier:
            for item in earlier:
                item["age"] = max(0, now-item.pop("at"))
            context["earlier_calls"] = earlier


_ORIGIN = "Meet takeaway"


def takeaway(text, context):
    """The model selects a turn worth keeping. The speaker supplies the evidence."""
    from . import org_aster_context, org_knowledge, org_meet_history
    if not isinstance(text, str) or not text.strip() or len(text)>200:
        return ""
    if any(line.get("speaker") == "Aster" for line in context["discussion"][-context.get("request_parts", 1):]):
        return ""
    new = _request(context)
    if (not org_aster_context.shareable(new) or not org_aster_context.shareable(text)
            or org_meet_history._unconfirmed(new)):
        return ""
    # Preserve numbers faithfully. A remembered guess or correction from a
    # different discussion cannot silently become a new first-hand fact.
    if not set(re.findall(r"\d+", text)) <= set(re.findall(r"\d+", new)):
        return ""
    if not set(org_knowledge._terms(new)).intersection(org_knowledge._terms(text)):
        return ""
    # Screen the whole utterance before removing an explicit request to
    # remember something. Preserve qualifications, corrections and word order.
    marker = re.search(r"(?:^|[.!]\s+)(?:[aá]ster[, ]+)?(?:please |por favor )?"
                       r"(?:remember(?: that)?|recuerda(?: que)?)\s+", new, re.I)
    if marker:
        new = new[marker.end():]
        lead, dot, body = new.partition(". ")
        if (dot and re.fullmatch(r"(?:this|esto)(?: (?:for|para) .+)?", lead, re.I)
                and set(org_knowledge._terms(lead)) <= set(org_knowledge._terms(body))):
            new = body
        if new[:1].upper() + new[1:] == text.strip():
            new = text.strip()
    # An introductory correction marker does not change the assertion.
    # Keep qualifiers and every word of the actual statement intact.
    if re.sub(r"^(?:(?:final )?correction|corrección)\.\s+", "", new, flags=re.I)==text.strip():
        new = text.strip()
    return new if len(new) <= 200 and org_aster_context.shareable(new) else ""


def remember(db, now, fact):
    """Keep one personal note per fact, ordered by when it was last heard."""
    key = org_store.remember(db, now, "coordinator", "personal",
                             {"sector": "studio", "id": "coordinator"},
                             "note", "Meeting takeaway", fact, _ORIGIN)
    # A change back to an earlier decision reuses its existing fingerprint.
    # Never advance an owner's note, an older replay, or a retired revision.
    db.execute("""UPDATE org_notes SET created_at=?
                  WHERE id=? AND created_at<? AND withdrawn_at IS NULL AND superseded_by IS NULL
                    AND EXISTS (SELECT 1 FROM org_authors WHERE note_id=org_notes.id AND author='coordinator')""",
               (now, key, now))
    return key
