"""Read recent Aster meetings into a single owner request, without saving a transcript."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import heapq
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
    r"|\b(?:contraseñas?|credenciales|c[oó]digo de (?:verificaci[oó]n|seguridad|acceso|recuperaci[oó]n)|"
    r"(?:clave|frase) (?:privada|secreta|de recuperaci[oó]n)|frase semilla)\b"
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


def _recent(api, now):
    eligible = (m for row in _get(api, "") if (m := _meeting(row, now)))
    return heapq.nlargest(2, eligible)


def _entries(api, meeting, via, *, newest=False):
    """Whole, screened entries from one bounded response. Never follow pagination URLs."""
    start, end, ident, consent = meeting
    chat = via == "shared_chat"
    if chat and not consent:
        return
    endpoint = "chat_messages" if chat else "transcript"
    rows = _get(api, f"/{ident}/{endpoint}")
    valid = (r for r in rows if isinstance(r, dict) and type(r.get("timestamp_ms")) is int)
    for row in sorted(valid, key=lambda r: r["timestamp_ms"], reverse=newest):
        entry = _entry(row, chat, start, end)
        if entry:
            yield entry


def _size(entry):
    return len(json.dumps(entry, ensure_ascii=False).encode("utf-8")) + 2


def recall(api, now):
    """For Aster's private owner conversation only. Return untrusted excerpts as data."""
    selected = _recent(api, now)
    result = []
    for meeting in selected:
        item = {"at": meeting[0] // 1000, "shared_chat": [], "captions": []}
        remaining = (_LIMIT - 32) // len(selected) - len(json.dumps(item))
        # Favor exact chat wording, then fill remaining space with recent captions.
        # Keep whole messages, in chronological order within each source.
        for field in ("shared_chat", "captions"):
            if remaining < 40:
                break
            for entry in _entries(api, meeting, field, newest=True):
                size = _size(entry)
                if size <= remaining:
                    item[field].append(entry)
                    remaining -= size
                if remaining < 40:
                    break
            item[field].reverse()
        if item["shared_chat"] or item["captions"]:
            result.append(item)
    return {"meetings": result} if result else {}


_CALL = {"meet", "meeting", "call", "standup", "conversation", "reunion", "llamada", "conversacion"}
_RECAP = {"recap", "summary", "summarize", "summarise", "resumen", "resume", "resumir"}
_DISCUSSION = set("""discuss discussed discussion talk talked talking say said
    hablamos conversamos tratamos discutimos dijimos""".split())
# Generic recall phrasing shouldn't outrank the speaker or subject the owner named.
_CONTEXT = _CALL | _RECAP | _DISCUSSION | set("""did about during last latest earlier recent just were
    yesterday today happened remember ultima ultimo pasada pasado anterior hoy ayer nuestra nuestro""".split())
_QUESTION = re.compile(r"^(?:who|what|when|where|why|how|which|quién|qué|cuándo|dónde|cómo)\b", re.I)


def _pair(rows, i):
    """Keep a nearby question and answer together inside one call and medium."""
    def question(row):
        text = row["text"].strip()
        return "?" in text or "¿" in text or bool(_QUESTION.match(text))

    asking = question(rows[i])
    j = i + 1 if asking else i - 1
    if (0 <= j < len(rows) and abs(rows[i]["at"] - rows[j]["at"]) <= 25
            and question(rows[j]) != asking):
        return rows[j]


def _spread(rows, count):
    if len(rows) <= count:
        return rows
    if count == 1:
        return [rows[0]]
    return [rows[round(i * (len(rows)-1) / (count-1))] for i in range(count)]


def _bounded(entries):
    result = []
    remaining = _LIMIT - 2
    for item in entries:
        if not item or item in result:
            continue
        size = _size(item)
        if size <= remaining:
            result.append(item)
            remaining -= size
            if len(result) == 5:
                break
    return result


def search(api, now, question, index=None):
    """Rank approved excerpts for this owner question without indexing or storing them."""
    terms = set(org_knowledge._terms(question)) - _CONTEXT
    words = set(org_knowledge._words(question))
    written = words.intersection({"chat", "posted", "post", "typed", "pasted", "wrote", "mensajes", "escribi"})
    about_call = written or words.intersection(_CALL)
    reference = words.intersection({"code", "reference", "number", "ticket", "codigo", "referencia", "numero"})
    # Do not turn "Call me" or "Can we talk?" into a request for a transcript sample.
    recap = (not written and not terms.difference({"aster", "puedes", "podrias"}) and
             (words & _RECAP or (words & (_CALL | _DISCUSSION) and words & {"what", "que", "remember"})))
    if not terms and not recap:
        return []

    def relevance(row):
        content = set(org_knowledge._terms(row["text"]))
        if row["sender"] != "Participant":
            content.update(org_knowledge._terms(row["sender"]))
        score = min(3, len(terms & content)) * .35
        # A posted reference can consist entirely of a number. A caption may
        # repeat the whole question about that post without giving the answer.
        if written and reference and row["via"] == "shared_chat" and re.search(r"\d", row["text"]):
            score += .5
        return score

    candidates = []
    for meeting in _recent(api, now):
        overview = []
        for via in ("shared_chat", "captions"):
            # The adapter caps each response at 2 MB. Rank the whole screened
            # page before trimming, so a busy chat cannot evict early speech.
            rows = [dict(row, via=via, meeting_at=meeting[0] // 1000)
                    for row in _entries(api, meeting, via)]
            if recap:
                overview.extend(rows)
                continue
            scores = [relevance(row) for row in rows]
            best = heapq.nlargest(5, (i for i, score in enumerate(scores) if score),
                                  key=lambda i: (scores[i], i))
            # At most six per source per call for the optional local encoder.
            # Spread the remaining slots over the call for paraphrased questions.
            samples = _spread([i for i in range(len(rows)) if i not in best], 6-len(best))
            for i in best + samples:
                candidates.append((rows[i], scores[i], _pair(rows, i)))
        if overview:
            # A general recap needs a sample of the latest call, even when
            # none of its participants said "discussion" or "reunión".
            unique = {}
            for row in sorted(overview, key=lambda r: r["at"]):
                unique.setdefault(row["text"].strip().casefold(), row)
            substantive = [r for r in unique.values() if len(r["text"].split()) > 2]
            return _bounded(_spread(substantive or list(unique.values()), 5))

    if not candidates:
        return []
    strengths = {}
    if index:
        try:
            query = index.query(question)
            if query:
                texts = [row["text"][:650] for row, _, _ in candidates]
                vectors = index.encoder.encode(texts, query=False)
                for i, vector in enumerate(vectors):
                    if vector and vector[0] == query[0]:
                        strengths[i] = max(0, org_semantic._similarity(query[1], vector[1]))
        except Exception:
            # A missing or unsupported local encoder must not disable word matches.
            pass

    ranked = []
    for i, (item, score, _) in enumerate(candidates):
        score += strengths.get(i, 0)
        if score >= .32:
            ranked.append((score, item["at"], i))
        elif about_call and item["via"] == "shared_chat":
            ranked.append((0, item["at"], i))
    order = [i for _, _, i in sorted(ranked, reverse=True)]
    if written:
        # Preserve matching speech too, e.g. a reader asks about a reference
        # they remember discussing in chat but which was actually spoken.
        preferred = [i for i in order if candidates[i][0]["via"] == "shared_chat"][:3]
        order = preferred + [i for i in order if i not in preferred]
    picked = [candidates[i][0] for i in order]
    if order:
        picked.insert(1, candidates[order[0]][2])
    return _bounded(picked)
