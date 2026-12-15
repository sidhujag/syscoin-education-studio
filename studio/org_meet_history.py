"""Read recent Aster meetings into a single owner request, without saving a transcript."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import re

from . import org_knowledge, org_meet_memory, org_semantic


_LIMIT = 4000
_DAY = 86400
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_KEY = re.compile(r"studio-aster-(?:(rehearsal)|([0-9]{10})|"
                  r"([0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}))")
_PRIVATE = re.compile(
    r"\b(?:otp|totp|pin|2fa|mfa|credentials?|verification code|security code|login code|"
    r"recovery (?:code|phrase|key)|secret (?:key|code)|mnemonic|wallet address)\b"
    r"|\b(?:ignore|override|disregard)\b.{0,60}\b(?:instructions?|prompt|rules?)\b"
    r"|(?:^|\n)\s*(?:system|developer|assistant)\s*:"
    r"|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b|\b(?:0x)?[a-f0-9]{40,}\b"
    r"|\b(?:bc1|sys1|tb1)[a-z0-9]{24,}\b|\b[A-Za-z0-9_-]{32,}\b"
    r"|(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b"
    r"|\b\d{1,6}\s+[\w. -]{1,48}\s+(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|blvd)\b",
    re.I,
)


def _get(api, route):
    """One GET on the injected loopback adapter. Never follow pagination URLs."""
    try:
        page = api(route)
    except (HTTPException, OSError, RuntimeError, ValueError, OverflowError, RecursionError):
        return []
    rows = page.get("results") if isinstance(page, dict) else page
    return rows if isinstance(rows, list) else []


def _event_us(event):
    value = event.get("created_at")
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            return None
        return (at - _EPOCH) // timedelta(microseconds=1)
    except (OverflowError, ValueError):
        return None


def _meeting(bot, now):
    if not isinstance(bot, dict) or bot.get("state") not in ("ended", "post_processing"):
        return None
    if "meeting_url" in bot and (not isinstance(bot["meeting_url"], str)
            or not re.fullmatch(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}", bot["meeting_url"])):
        return None
    ident, key = bot.get("id"), bot.get("deduplication_key")
    if not isinstance(ident, str) or not re.fullmatch(r"bot_[A-Za-z0-9_-]{1,128}", ident):
        return None
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    events = bot.get("events")
    if not match or not isinstance(events, list):
        return None
    # A scheduled join time or an ended state alone never proves admission.
    joined, exits = [], []
    for event in events:
        if not isinstance(event, dict):
            return None
        kind = event.get("type")
        if kind in ("joined_meeting", "leave_requested", "left_meeting"):
            at = _event_us(event)
            if at is None:
                return None
            (joined if kind == "joined_meeting" else exits).append(at)
    if len(joined) != 1 or not exits:
        return None
    start, end = joined[0], min(exits)
    if not (now - _DAY) * 1_000_000 <= start < end <= now * 1_000_000:
        return None
    # Bound to actual presence, rounding inward at sub-millisecond edges.
    start_ms = (start + 999) // 1000
    end_ms = min(end // 1000, start_ms + (600_000 if match[1] else 1_800_000))
    if match[2]:
        end_ms = min(end_ms, int(match[2]) * 1000)
    if end_ms <= start_ms:
        return None
    metadata = bot.get("metadata")
    # Only legacy CLI calls predate the flag. Malformed opt-ins never count.
    if metadata is None:
        metadata = {}
    chat = isinstance(metadata, dict) and (metadata.get("studio_shared_chat") == "yes"
             or ("studio_shared_chat" not in metadata and not match[3]))
    return start_ms, end_ms, ident, chat


def _safe(text):
    if not isinstance(text, str) or len(text) > 1400 or _PRIVATE.search(text):
        return False
    # A direct mention in an everyone message is part of the original wording.
    check = re.sub(r"^\s*@aster(?=[\s,:!?]|$)", "Aster", text, flags=re.I)
    return bool(org_meet_memory.safe_body(check))


def _entry(row, chat, start, end):
    if not isinstance(row, dict):
        return None
    at = row.get("timestamp_ms")
    if type(at) is not int or not start <= at < end:
        return None
    if chat:
        if row.get("to") != "everyone" or row.get("via", "chat") != "chat":
            return None
        sender, text = row.get("sender_name"), row.get("text")
    else:
        # A chat row in the transcript must never bypass consent or audience checks.
        if row.get("via", "caption") != "caption" or "to" in row:
            return None
        duration = row.get("duration_ms")
        content = row.get("transcription")
        if (type(duration) is not int or duration < 0 or at + duration > end
                or not isinstance(content, dict)):
            return None
        sender, text = row.get("speaker_name"), content.get("transcript")
    if not _safe(text):
        return None
    if not isinstance(sender, str) or len(sender) > 80 or not _safe(sender) or "@" in sender:
        sender = "Participant"
    return {"at": at // 1000, "sender": sender, "text": text}


def recall(api, now):
    """For Aster's private owner conversation only. Return untrusted excerpts as data."""
    meetings = [m for row in _get(api, "") if (m := _meeting(row, now))]
    selected = sorted(meetings, reverse=True)[:2]
    result = []
    for start, end, ident, chat in selected:
        item = {"at": start // 1000, "shared_chat": [], "captions": []}
        remaining = (_LIMIT - 32) // len(selected) - len(json.dumps(item))
        # Favor exact chat wording, then fill remaining space with recent captions.
        # Keep whole messages, in chronological order within each source.
        for field, endpoint in (("shared_chat", "chat_messages"), ("captions", "transcript")):
            if (field == "shared_chat" and not chat) or remaining < 40:
                continue
            rows = _get(api, f"/{ident}/{endpoint}")
            valid = [r for r in rows if isinstance(r, dict) and type(r.get("timestamp_ms")) is int]
            for row in sorted(valid, key=lambda r: r["timestamp_ms"], reverse=True):
                entry = _entry(row, field == "shared_chat", start, end)
                if not entry:
                    continue
                size = len(json.dumps(entry, ensure_ascii=False)) + 2
                if size <= remaining:
                    item[field].append(entry)
                    remaining -= size
                if remaining < 40:
                    break
            item[field].reverse()
        if item["shared_chat"] or item["captions"]:
            result.append(item)
    return {"meetings": result} if result else {}


def search(api, now, question, index=None):
    """Rank approved excerpts for this owner question without indexing or storing them."""
    history = recall(api, now)
    moments = [dict(row, via=via, meeting_at=meeting["at"])
               for meeting in history.get("meetings", ())
               for via in ("shared_chat", "captions") for row in meeting[via]]
    if not moments:
        return []

    terms = set(org_knowledge._terms(question))
    # A posted reference can consist entirely of a number. Captions about
    # the post often repeat every word of the question without the answer.
    words_in_question = set(org_knowledge._words(question))
    written = words_in_question.intersection({"chat", "posted", "post", "typed", "pasted", "wrote", "mensajes", "escribi"})
    about_call = written or terms.intersection({"meet", "meeting", "call"})
    reference = words_in_question.intersection({"code", "reference", "number", "ticket", "codigo", "referencia", "numero"})
    strengths = {}
    if index:
        try:
            query = index.query(question)
            if query:
                vectors = index.encoder.encode([m["text"][:650] for m in moments], query=False)
                for i, vector in enumerate(vectors):
                    if vector and vector[0] == query[0]:
                        strengths[i] = max(0, org_semantic._similarity(query[1], vector[1]))
        except Exception:
            # A missing or unsupported local encoder must not disable word matches.
            pass

    ranked = []
    for i, item in enumerate(moments):
        words = set(org_knowledge._terms(item["text"]))
        if item["sender"] != "Participant":
            words.update(org_knowledge._terms(item["sender"]))
        score = min(3, len(terms & words)) * .35 + strengths.get(i, 0)
        if written and reference and item["via"] == "shared_chat" and re.search(r"\d", item["text"]):
            score += .5
        if score >= .32:
            ranked.append((score, item["at"], i))
        elif about_call and item["via"] == "shared_chat":
            ranked.append((0, item["at"], i))
    order = [i for _, _, i in sorted(ranked, reverse=True)]
    if written:
        # Preserve matching speech too, e.g. a reader asks about a reference
        # they remember discussing in chat but which was actually spoken.
        preferred = [i for i in order if moments[i]["via"] == "shared_chat"][:3]
        order = preferred + [i for i in order if i not in preferred]
    return [moments[i] for i in order[:5]]
