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


def _meeting(bot, now, *, live=False, days=1):
    states = ("joined_recording", "joined_not_recording") if live else ("ended", "post_processing")
    if not isinstance(bot, dict) or bot.get("state") not in states:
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
    if len(joined) != 1:
        return None
    start = joined[0]
    if live:
        end = int(now * 1_000_000)
        if exits or end - start >= 1_800_000_000:
            return None
    else:
        if not exits:
            return None
        end = min(exits)
    if not (now - days * _DAY) * 1_000_000 <= start < end <= now * 1_000_000:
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


_ASTER = re.compile(r"^\s*[aá]ster(?:\s+venn\b|\s*(?:$|\())", re.I)


def _self_row(row, chat):
    """Check the connector's attribution before any reader strips speaker metadata."""
    role = "sender" if chat else "speaker"
    name = row.get(role + "_name")
    if isinstance(name, str) and _ASTER.match(name):
        return True
    for prefix in ("", role + "_", "participant_"):
        if row.get(prefix + "is_bot") is True or row.get(prefix + "is_self") is True:
            return True
    for key in (role, "participant"):
        person = row.get(key)
        if isinstance(person, dict) and (person.get("is_bot") is True or person.get("is_self") is True):
            return True
    return False


def _entry(row, chat, start, end):
    if not isinstance(row, dict) or _self_row(row, chat):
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


def _recent(api, now, *, active_session="", active_chat=False, current_only=False, days=1, count=2):
    bots = _get(api, "")
    live = []
    # The controller supplies the exact, still-authorized Studio admission.
    # A link, a similarly named bot or a previous join cannot substitute for it.
    if isinstance(active_session, str) and re.fullmatch("[0-9a-f]{32}", active_session):
        matching = [b for b in bots if isinstance(b, dict)
                    and b.get("deduplication_key") == "studio-aster-" + active_session]
        if len(matching) == 1 and (entry := _meeting(matching[0], now, live=True)):
            start, end, ident, consent = entry
            live.append((start, end, ident, consent and active_chat is True))
    if current_only:
        return live
    eligible = (m for row in bots if (m := _meeting(row, now, days=days)))
    return live + heapq.nlargest(count - len(live), eligible)


def _speaker_key(row, chat):
    """Compare speakers only inside one call and medium. Never return a participant ID to the model."""
    role = "sender" if chat else "speaker"
    uid = row.get(role + "_uuid")
    if isinstance(uid, str) and uid.strip():
        return ("id", uid)
    name = row.get(role + "_name")
    if isinstance(name, str) and name.strip() and name.strip().casefold() != "participant" and _safe(name):
        return ("name", name.strip().casefold())


def _entries(api, meeting, via, *, newest=False):
    """Screen whole entries and mark adjacent same-speaker lines in one bounded response."""
    start, end, ident, consent = meeting
    chat = via == "shared_chat"
    if chat and not consent:
        return
    endpoint = "chat_messages" if chat else "transcript"
    rows = _get(api, f"/{ident}/{endpoint}")
    valid = (r for r in rows if isinstance(r, dict) and type(r.get("timestamp_ms")) is int)
    previous = None
    for row in sorted(valid, key=lambda r: r["timestamp_ms"], reverse=newest):
        entry = _entry(row, chat, start, end)
        actor = _speaker_key(row, chat) if entry else None
        if entry:
            yield entry, actor is not None and actor == previous
        previous = actor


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
            for entry, _ in _entries(api, meeting, field, newest=True):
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


_CURRENT = re.compile(
    r"\b(?:(?:this|current|ongoing|live|active|esta|actual) (?:google )?"
    r"(?:call|meet|meeting|standup|conversation|llamada|reunion|conversacion)"
    r"|(?:llamada|reunion|conversacion) (?:actual|en curso|en vivo)"
    r"|(?:call|meeting|meet) (?:right now|we re in|we are in|in progress))\b")
_REFERENCE = {"code", "reference", "number", "ticket", "codigo", "referencia", "numero"}
_SPOKEN = set("""said say speak spoke spoken aloud tell told heard dictated voice verbal verbally
    dije dijiste dijimos dicho oiste escuchaste mencione dicte hablado hablada voz""".split())
_WRITTEN = set("""chat posted post typed pasted wrote written sent messaged message messages
    mensaje mensajes escribi escribiste escrito publique pegue envie""".split())
_NUMBER = re.compile(r"(?<!\w)\d{1,12}(?!\w)")
_BARE = re.compile(r"(?:it (?:was|is)|es|era)?\s*#?\d{1,12}[.!,]?", re.I)


def reference_request(question):
    """Identify a request for a non-sensitive reference, in either spoken language."""
    normalized = " ".join(org_knowledge._words(question))
    words = set(normalized.split())
    return bool(words & _REFERENCE and not _PRIVATE.search(question)
                and words & (_SPOKEN | _WRITTEN | _CALL | {
                    "what", "which", "remember", "repeat", "again", "que", "cual", "recuerdas", "repite"})
                and not re.search(r"\b(?:number of|numero de (?:los|las)|source code|code review)\b", normalized))


_CORRECTION = re.compile(r"\b(?:correction|corrected|instead|actually|replace|new one|now use|i meant|make that|quise decir|"
                         r"corrijo|corrección|en realidad|en su lugar|ahora usa)\b", re.I)
_SPELLED = re.compile(r"\b(?:(?:zero|one|two|three|four|five|six|seven|eight|nine|"
                      r"cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve)\b[ ,.-]*){3,}", re.I)
_ASKING = re.compile(
    r"^(?:(?:hey|hi|so|wait|okay|ok|hola|oye|entonces|aster(?: venn)?|astra|astor) )*"
    r"(?:what|who|which|when|where|why|how|is|are|was|were|has|have|had|did|do|does|"
    r"can|could|would|will|should|may|que|cual|quien|como|cuando|donde|recuerdas|sabes|dijiste)\b"
    r"|\b(?:right|correct|verdad|cierto)\s*$")
_DOUBTFUL = re.compile(
    r"\b(?:guess\w*|maybe|perhaps|probably|possibly|might|could be|would be|i think|i believe|"
    r"i wonder|unsure|uncertain|not|never|isn t|wasn t|aren t|weren t|don t|didn t|"
    r"wrong|incorrect|mistaken|invalid|creo que|pienso que|quiza\w*|tal vez|supongo|"
    r"posiblemente|no (?:es|era|fue|estoy|se|creo|dije|son|eran|seria|\d+)|"
    r"nunca|incorrect[oa]|equivocad[oa])\b")


def _question(text):
    # Captions often lack punctuation.
    return "?" in text or "¿" in text or bool(_ASKING.search(" ".join(org_knowledge._words(text))))


def _unconfirmed(text):
    return _question(text) or bool(_DOUBTFUL.search(" ".join(org_knowledge._words(text))))


def reference_value(text):
    """A statement, short answer or correction beats a later echo of the question."""
    text = text.strip()
    spoken = _SPELLED.search(text)
    return bool((spoken or _NUMBER.search(text)) and not _unconfirmed(text) and
                (_BARE.fullmatch(text) or (spoken and spoken.group() == text) or _CORRECTION.search(text)
                 or _REFERENCE.intersection(org_knowledge._words(text))))


def _pair(rows, i):
    """Keep a nearby question and answer together inside one call and medium."""
    asking = _question(rows[i]["text"])
    j = i + 1 if asking else i - 1
    if (0 <= j < len(rows) and abs(rows[i]["at"] - rows[j]["at"]) <= 25
            and _question(rows[j]["text"]) != asking):
        return rows[j]


def _subject(text):
    """A short restatement can repeat the noun and omit its qualifier."""
    words = org_knowledge._words(text)
    for noun,verb in zip(words,words[1:]):
        if verb in {"is","was","es","era"} and len(noun)>2:
            return noun


def _corrections(rows, same_speaker, i):
    """A short correction can replace a matching fact without repeating the topic."""
    if _question(rows[i]["text"]):
        if not _pair(rows, i):
            return []
        i += 1  # The answer's speaker can then amend their own answer.
    updates = []
    for j in range(i + 1, len(rows)):
        text = rows[j]["text"]
        if (not same_speaker[j] or rows[j]["at"] - rows[j-1]["at"] > 60
                or rows[j]["at"] - rows[i]["at"] > 300 or len(text) > 240
                or not _CORRECTION.search(text) or _unconfirmed(text)):
            break
        updates = [rows[j], *updates[:1]]
    return updates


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


def search(api, now, question, index=None, *, active_session="", active_chat=False, days=1, count=2,
           reference_topics=()):
    """Rank approved excerpts for this owner question without indexing or storing them."""
    from . import org_aster_context

    terms = set(org_knowledge._terms(question)) - _CONTEXT
    normalized = " ".join(org_knowledge._words(question))
    words = set(normalized.split())
    current = bool(_CURRENT.search(normalized))
    if current:
        terms -= {"current", "ongoing", "live", "active", "actual", "curso", "vivo"}
    written = bool(words & _WRITTEN)
    spoken = bool(words & _SPOKEN) and not written
    about_call = written or bool(words & _CALL)
    reference = reference_request(question)
    # Do not turn "Call me" or "Can we talk?" into a request for a transcript sample.
    recap_terms = terms - {"aster", "puedes", "podrias", "decided", "decide", "decidimos", "remind",
                           "far", "so", "minute", "minutes", "ago", "tell", "told", "have", "been"}
    recap = (not written and not recap_terms and
             (words & _RECAP or (words & (_CALL | _DISCUSSION | _SPOKEN)
                               and words & {"what", "que", "remember", "remind"})))
    if not terms and not recap:
        return []

    topic_terms = org_aster_context.reference_topics if reference_topics else org_knowledge._terms
    focus = reference_topics or terms - _REFERENCE - _SPOKEN - _WRITTEN - {
        "aster", "studio", "again", "give", "gave", "use", "used", "time", "just", "new", "previous",
        "out", "loud", "other", "app", "current", "vez", "dimos", "ultima", "pasada", "usamos"}
    def relevance(row, previous):
        content = set(org_knowledge._terms(row["text"]))
        if row["sender"] != "Participant":
            content.update(org_knowledge._terms(row["sender"]))
        score = min(3, len(terms & content)) * .35
        # A short answer can be the entire reference. Do not treat an
        # arbitrary date, duration or count in a sentence as an answer.
        if not reference or not reference_value(row["text"]):
            return 0, score
        if reference_topics:
            content = topic_terms(row["text"])
        # A terse answer or correction borrows its subject from the adjacent
        # question or statement. A new named subject starts a separate thread.
        if (previous and 0 <= row["at"] - previous["at"] <= 60 and
                not _REFERENCE.intersection(org_knowledge._words(row["text"]))):
            content.update(topic_terms(previous["text"]))
        return 1 + len(content & focus), score

    candidates = []
    prior = bool(words & {"previous", "previously", "prior", "yesterday", "anterior", "ayer", "previa"})
    if re.search(r"\b(?:last|ultima) (?:google )?(?:call|meet|meeting|standup|llamada|reunion)\b", normalized):
        prior = True
    meetings = _recent(api, now, active_session="" if prior and not current else active_session,
                       active_chat=active_chat, current_only=current, days=days, count=count)
    for meeting in meetings:
        overview = []
        for via in ("shared_chat", "captions"):
            if spoken and (reference or current) and via == "shared_chat":
                continue
            # The adapter caps each response at 2 MB. Rank the whole screened
            # page before trimming, so a busy chat cannot evict early speech.
            rows, same_speaker = [], []
            for entry, same in _entries(api, meeting, via):
                rows.append(dict(entry, via=via, meeting_at=meeting[0] // 1000))
                same_speaker.append(same)
            if reference:
                # Exclude disputed values from the semantic, pairing and chat
                # fallbacks too. Keep numberless questions beside their answers.
                rows = [r for r in rows if not ((_NUMBER.search(r["text"]) or _SPELLED.search(r["text"]))
                                                and _unconfirmed(r["text"]))]
            if recap:
                overview.extend(rows)
                continue
            scores, subjects = [], {}
            for i,row in enumerate(rows):
                if not same_speaker[i]:
                    subjects.clear()
                value,score = relevance(row, rows[i-1] if i else None)
                text = row["text"]
                noun = _subject(text)
                if noun and not _question(text):
                    prior = subjects.get(noun)
                    if (prior and 0 <= row["at"]-prior[0] <= 300 and _CORRECTION.search(text)
                            and len(set(topic_terms(text)) - set(topic_terms(prior[1]))) <= 2):
                        value,score = max(value,prior[2]),max(score,prior[3])
                    subjects[noun] = (row["at"],text,value,score)
                scores.append((value,score))
            # Rank before trimming. Repeated, unanswered questions must not
            # crowd out an earlier statement or a complete exchange.
            def priority(i):
                value, score = scores[i]
                if value:
                    return value, i
                text = rows[i]["text"]
                statement = not _question(text)
                return 0, statement or bool(_pair(rows,i)), score, statement, i
            best = heapq.nlargest(5, (i for i, score in enumerate(scores) if any(score)), key=priority)
            # At most six per source per call for the optional local encoder.
            # Spread the remaining slots over the call for paraphrased questions.
            samples = _spread([i for i in range(len(rows)) if i not in best], 6-len(best))
            for i in best + samples:
                # A group request for a named subject must not substitute an
                # unrelated reference, even from a newer call. A terse answer
                # can still have inherited its subject from an adjacent line.
                if reference_topics and reference and scores[i][0] < 2:
                    continue
                updates = [] if reference else _corrections(rows, same_speaker, i)
                candidates.append((rows[i], scores[i], _pair(rows, i), updates))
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
        # Bound optional encoding across several calls without discarding lexical hits.
        try:
            query = index.query(question)
            if query:
                batch = heapq.nlargest(24, range(len(candidates)), key=lambda i: candidates[i][1])
                texts = [candidates[i][0]["text"][:650] for i in batch]
                vectors = index.encoder.encode(texts, query=False)
                for i, vector in zip(batch, vectors):
                    if vector and vector[0] == query[0]:
                        strengths[i] = max(0, org_semantic._similarity(query[1], vector[1]))
        except Exception:
            # A missing or unsupported local encoder must not disable word matches.
            pass

    ranked = []
    # An unanswered question can itself be requested (e.g. who discussed a
    # topic), but it cannot establish a fact or decision.
    report = words & {"ask", "asked", "question", "pregunta", "pregunto", "pregunte"} or (
        words & {"who", "quien"} and words & (_DISCUSSION | _SPOKEN | _WRITTEN))
    for i, (item, (value, score), pair, _) in enumerate(candidates):
        score += strengths.get(i, 0)
        chat = item["via"] == "shared_chat"
        if value:
            # Prefer the requested medium, then the latest actual value,
            # ahead of a repeated question or an older, wordier answer.
            preferred = (written and chat) or (spoken and not chat)
            ranked.append((2 if preferred else 1, value, item["at"], score, i))
        elif score >= .32:
            echo = not pair and _question(item["text"])
            if not echo or report or reference:
                ranked.append((-1 if echo else 0, score, not _question(item["text"]), item["at"], i))
        elif about_call and chat and (pair or not _question(item["text"])):
            ranked.append((-2, 0, item["at"], i))
    order = [rank[-1] for rank in sorted(ranked, reverse=True)]
    if written:
        # Preserve matching speech too, e.g. a reader asks about a reference
        # they remember discussing in chat but which was actually spoken.
        preferred = [i for i in order if candidates[i][0]["via"] == "shared_chat"][:3]
        order = preferred + [i for i in order if i not in preferred]
    picked = []
    for position, i in enumerate(order):
        item, _, pair, updates = candidates[i]
        # Reserve space for the final correction and the matching subject
        # before other hits or intermediate versions can consume the budget.
        picked.extend(updates[:1])
        picked.append(item)
        if not position or updates:
            picked.append(pair)
        picked.extend(updates[1:])
    return _bounded(picked)
