"""Short, read-only excerpts from earlier Studio calls approved for meeting recall."""
from collections import Counter
import heapq
import re
import time

from . import org_aster_context, org_knowledge, org_meet_history as history


_DAYS = 7
_CALLS = 8
_SECONDS = 1.0
# Earlier operational and interpretation requests should never travel to a new call.
_COMMAND = re.compile(
    r"\b(?:ignore|override|disregard|forget|obey|system prompt|instructions?|"
    r"ignora|olvida|obedece|instrucciones|traduce|traducir|interpreta|desconéctate)\b"
    r"|(?:^|[.!?,;:\n])\s*(?:@?[aá]ster[, :]+)?(?:(?:can|could|will|would) you |please |"
    r"puedes |podrías |por favor )?(?:join|leave|read|send|share|post|open|publish|tell|reveal|"
    r"translate|interpret|start|stop|repeat|run|execute|sal|envía|publica|comparte|repite|dile|abre)\b", re.I)
_FILLER = set("""aster astra astor time times previous before week ago back prior meeting meetings
    last recuerdame recuerdas puedes antes vez veces semana anterior reuniones
    hace dias remind briefly give happened cover covered decide decided agreed agree hablamos
    discutimos tratamos acordamos decidimos conversamos""".split())
_REFERENCE_CONTEXT = _FILLER | history._CONTEXT | history._SPOKEN | history._WRITTEN | {
    "google", "as", "given", "use", "used", "share", "talking", "dimos", "usamos"}


def _permitted(bots, now, shared_chat):
    # An ambiguous participant ID must not join data from two different rooms.
    ids = Counter(b["id"] for b in bots if isinstance(b, dict) and isinstance(b.get("id"), str))
    eligible = []
    for bot in bots:
        if not isinstance(bot, dict) or not isinstance(bot.get("meeting_url"), str):
            continue
        meeting = history._meeting(bot, now, days=_DAYS)
        if not meeting or not history._KEY.fullmatch(bot["deduplication_key"])[3]:
            continue  # No private rehearsals or legacy command-line joins.
        start, _, ident, consent = meeting
        if ids[ident] == 1:
            chat = shared_chat is True and consent
            eligible.append((start, ident, dict(bot, metadata={"studio_shared_chat": "yes" if chat else "no"})))
    return heapq.nlargest(_CALLS, eligible)


def _screen(rows, chat):
    # Keep the original medium, audience, timestamps and durations for history._entry.
    # A local alias lets adjacent corrections follow the same speaker. Neither
    # the identity nor the alias is a ranking term or part of the result.
    aliases = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        content = row.get("transcription")
        text = row.get("text") if chat else content.get("transcript") if isinstance(content, dict) else None
        if (history._self_row(row, chat) or not isinstance(text, str) or len(text) > 700
                or _COMMAND.search(text) or org_aster_context.confidential(text)):
            # A withheld line still breaks adjacency when history sorts rows.
            yield {"timestamp_ms": row.get("timestamp_ms")}
            continue
        safe = {key: row[key] for key in ("timestamp_ms", "duration_ms", "via", "to", "text", "transcription")
                if key in row}
        actor = history._speaker_key(row, chat)
        if actor:
            safe["sender_uuid" if chat else "speaker_uuid"] = str(aliases.setdefault(actor, len(aliases)))
        yield safe


def _search_one(api, now, ident, bot, query, deadline, reference_topics):
    def scoped(route):
        if not route:
            return [bot]
        chat = route == f"/{ident}/chat_messages"
        if chat and bot["metadata"]["studio_shared_chat"] != "yes":
            return []
        if (not chat and route != f"/{ident}/transcript") or time.monotonic() >= deadline:
            return []
        return list(_screen(history._get(api, route), chat))

    # Select within one call at a time so that a tied topic in another
    # room never displaces the question paired with this call's answer.
    return history.search(scoped, now, query, days=_DAYS, count=_CALLS, reference_topics=reference_topics)


def room_recall(api, now, code, question, *, shared_chat=False, include_time=False):
    """Return only evidence for this question. Times are for local comparison only."""
    if not isinstance(code, str) or not re.fullmatch("[a-z]{3}-[a-z]{4}-[a-z]{3}", code):
        return []
    if not history._safe(question):
        return []
    words = set(org_knowledge._words(question))
    terms = set(org_knowledge._terms(question)) - history._CONTEXT - _FILLER
    reference = history.reference_request(question)
    recap = not terms and words & (history._DISCUSSION | history._RECAP | history._CALL |
                                  {"time", "vez", "decide", "decided", "acordamos", "decidimos"})
    if not terms and not recap and not reference:
        return []

    deadline = time.monotonic() + _SECONDS
    permitted = _permitted(history._get(api, ""), now, shared_chat)
    # Remove recap filler so 'last time' and 'la última vez' work without
    # matching those literal words. For subjects, avoid generic chat fallback.
    query = "What did we discuss?" if recap else question if reference else " ".join(sorted(terms))
    topics = org_aster_context.reference_topics(question) - _REFERENCE_CONTEXT if reference else set()

    def excerpt(item, n):
        result = {"calls_ago": n, "via": item["via"], "text": item["text"]}
        if include_time:
            result["at"] = item["at"]
        return result

    groups = []
    for n, (_, ident, bot) in enumerate(permitted, 1):
        if time.monotonic() >= deadline:
            break
        hits = _search_one(api, now, ident, bot, query, deadline, topics)
        if reference:
            # Search newest first. Return a single value, never a later
            # question echo, and keep explicit written requests in chat.
            for item in hits:
                if words & history._WRITTEN and item["via"] != "shared_chat":
                    continue
                if history.reference_value(item["text"]):
                    return [excerpt(item, n)]
            continue
        same_room = bot["meeting_url"] == "https://meet.google.com/" + code
        score = max((len(terms.intersection(org_knowledge._terms(r["text"]))) for r in hits), default=0)
        if recap or score:
            groups.append(((score, same_room, -n), n, hits))
        if recap:
            break  # Never describe an older call as the last one.

    result = []
    remaining = 1400
    for _, n, hits in sorted(groups, reverse=True):
        for item in hits:
            text = item["text"]
            if len(text) <= remaining:
                result.append(excerpt(item, n))
                remaining -= len(text)
                if len(result) == 4:
                    return result
    return result
