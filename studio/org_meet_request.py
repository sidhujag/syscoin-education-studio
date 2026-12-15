"""A single short public clarification, tied to live Meet caption revisions.

Never send a clarification, profile, recollection or transcript to a tool.
Only the fixed-URL local weather reader can infer a place without an explicit
lookup decision. All actual questions still pass the public question gate.
"""
import re
from typing import NamedTuple

from . import org_aster_context, org_meet_history, org_meet_memory, org_public, org_weather


class _Pending(NamedTuple):
    at: float
    sources: tuple
    question: str
    region: bool = False


_PRIVATE = re.compile(
    r"\b(?:home|workplace|house|street|road|avenue|apartment|postcode|postal|zip|"
    r"client|customer|employee|colleague|name|account|email|phone|number|key|secret|contact|"
    r"casa|vivo|calle|avenida|direccion|cliente|cuenta|nombre|telefono|numero|clave|secreto|contacto)\b")
_OTHER = re.compile(
    r"\b(?:cancel|stop|never ?mind|forget|skip|thanks?|thank|sorry|yes|yeah|ok(?:ay)?|nope|unsure|"
    r"hello|hi|hey|wait|hold|me|he|she|they|him|her|please|also|instead|what|where|when|who|which|"
    r"why|how|check|look up|search|hola|oye|espera|cancelar?|olvida\w*|gracias|vale|bien|si|mejor|"
    r"tambien|que|donde|cuando|quien|cual|como|busca)\b")
_PLACE = re.compile(r"\b(?:where|city|town|location|place|area|time zone|donde|ciudad|lugar|ubicacion|zona)\b")
_REGION = re.compile(r"\b(?:province|state|country|region|provincia|estado|pais)\b")
_CONNECTORS = set("the a an what s is are it like of about for in on el la los las que es de sobre para en".split())


def _safe(text):
    return (0 < len(text) <= 180 and text.isprintable() and org_meet_history._safe(text)
            and not org_aster_context.confidential(text) and not re.search(r"[@/:\\;=]|[.!?]\s+\S", text))


def _request(text):
    """Only the current speaker's public request can open a slot."""
    words = org_public._POLITE.sub("", org_aster_context._words(text))
    if not _safe(text) or org_public._PERSONAL.search(words) or _PRIVATE.search(words):
        return False
    return (org_public._SEARCH.fullmatch(words + " subject") or
            (org_public._ASK.match(words) and (org_public._LOCAL_FACT.search(words + " in subject")
             or org_public._PRICE.search(words) or org_public._FRESH.search(words))))


def _subject(text, sources):
    """One whole, short phrase. Never extract a substring of a private reply."""
    if not _safe(text):
        return ""
    value = re.sub(r"^(?:in|for|of|about|en|para|de|sobre) ", "", text.rstrip(" ?!."), flags=re.I)
    value = re.sub(r",? (?:please|por favor)$", "", value, flags=re.I)
    value = re.sub(r"\b([a-z])\.([a-z])\b", r"\1\2", value, flags=re.I)
    words = org_aster_context._words(value)
    speakers = [org_aster_context._words(key[1][1]) for key in sources]
    if (not 2 <= len(value) <= 64 or not re.fullmatch(r"[^\W\d_]+(?:(?:,? |['’-])[^\W\d_]+){0,5}", value)
            or _PRIVATE.search(words) or _OTHER.search(words) or org_public._PERSONAL.search(words)
            or any(words == name or words in name.split() for name in speakers)):
        return ""
    return value


def _temperature(prior, value):
    """Ask only the local directory reader, including its own disambiguation."""
    if prior.region:
        language, place, fahrenheit = org_weather._request(prior.question)
        if not (org_aster_context._words(value) + " ").startswith(org_aster_context._words(place) + " "):
            value = place.title() + ", " + value
        query = ("¿Qué temperatura hace en " if language == "es-419" else "What is the temperature in ") + value
        if fahrenheit:
            query += " en Fahrenheit" if language == "es-419" else " in Fahrenheit"
        return org_public.question(query + "?") if org_weather.supports(query) else ""
    stem = prior.question.rstrip(" ?!.")
    units = re.search(r" (?:in|en)(?: grados)? (?:fahrenheit|celsius)$", stem, re.I)
    for connector in (" in ", " en "):
        query = (stem[:units.start()] if units else stem) + connector + value + (units[0] if units else "") + "?"
        request = org_weather._request(query)
        if request and request[1] == org_weather._normalize(value):
            return org_public.question(query)
    return ""


def _turn(context, identity, start, sources):
    """Bind all current fragments to exactly the speaker and edits being heard."""
    from . import org_meet
    parts = context["discussion"][-context.get("request_parts", 1):]
    tail = sources[-len(parts):]
    if len(tail) != len(parts) or not tail or tail[-1][0] != start:
        return ()
    for (_, speaker, _, revision), part in zip(tail, parts):
        text = part["text"]
        if (speaker != identity or part.get("via", identity[0]) != identity[0]
                or revision != (org_meet._revision(text) if identity[0] == "caption" else text)):
            return ()
    return tail


def _check(text, via):
    from . import org_meet
    return (org_meet._connection_check(text, via) or re.fullmatch(
        r"(?:hello|hi|hey|hola|still there|are you there|sigues ahi)(?: aster)?",
        org_aster_context._words(org_public._ADDRESS.sub("", text))))


def _paired_temperature(identity, now, sources, turn, query):
    """A speaker can supply the city either side of the question, even mid-reply."""
    from . import org_meet
    request = org_weather._request(query)
    if not request or identity[0] != "caption":
        return
    # Same checks whether Meet grouped both rows in one turn, or the city
    # arrived while the question was being answered. No older topic search.
    pair = []
    for index in range(len(sources) - 1, -1, -1):
        at, speaker, _, words = sources[index]
        if (speaker != identity or (index + 1 < len(sources) and at >= sources[index+1][0])
                or not 0 < now - at / 1000 <= org_meet._follow_window(identity)):
            return
        if _check(words, identity[0]):
            continue
        words = org_public._ADDRESS.sub("", words.strip())
        if not _safe(words) or (not pair and index < len(sources) - len(turn)):
            return
        pair.append(words)
        if len(pair) == 2:
            break
    if len(pair) != 2 or index > len(sources) - len(turn):
        return
    for question, words in (pair, pair[::-1]):
        question = re.sub(r" (?:in|for|en|para)$", "", question, flags=re.I)
        if not _request(question):
            continue
        place = re.sub(r"^(?:(?:i am|i['’]m|we are|we['’]re)(?: currently)? in |"
                       r"(?:(?:yo )?estoy|estamos)(?: ahora)? en )", "", words, flags=re.I)
        value = _subject(place, sources)
        if value and org_weather._normalize(value) == request[1]:
            candidate = _temperature(_Pending(now, turn, question), value)
            if org_weather._request(candidate) == request:
                return _Pending(now, sources[index:], candidate, True)


class Exchange:
    """Transient state for a single admission. The caller checks consent first."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._pending = None

    def _prior(self, identity, now, sources, turn):
        from . import org_meet
        prior = self._pending
        if not prior or not turn or identity != prior.sources[-1][1]:
            return
        if not (0 <= now - prior.at <= org_meet._follow_window(identity)
                and prior.at * 1000 <= turn[0][0] <= turn[-1][0] <= now * 1000):
            return
        # A mic check can be handled locally without passing through spoke().
        # It may not extend the deadline or hide an intervening participant.
        history = sources[:-len(turn)]
        while history and history[-1][0] > prior.sources[-1][0]:
            _, speaker, _, words = history[-1]
            if speaker != identity or not _check(words, identity[0]):
                return
            history = history[:-1]
        if history[-len(prior.sources):] == prior.sources:
            return prior._replace(sources=sources[len(history)-len(prior.sources):-len(turn)])

    def reply(self, context, identity, start, now, sources):
        """Only standalone requests or a local temperature reading bypass a decision."""
        turn = _turn(context, identity, start, sources)
        prior = self._prior(identity, now, sources, turn)
        if not prior:
            self.reset()
        if not turn:
            return ""
        text = org_public._ADDRESS.sub("", org_meet_memory._request(context).strip())
        request = org_weather._request(text)
        if request and request[1] in ("celsius", "fahrenheit"):
            return ""
        if direct := org_public.question(text):
            return direct
        if prior and (value := _subject(text, sources)):
            if query := _temperature(prior, value):
                # When the directory is cold, ambiguous multiword speech must
                # still get a conversation decision before a local lookup.
                place = org_weather._request(query)[1]
                cities = org_weather._CACHE.get("stations", (0, {}))[1]
                if (org_weather._matches(place, cities) if cities else
                        " " not in value or value.istitle() or value.isupper()):
                    return query
            context["pending_public_question"] = (
                "This person just answered a clarification. Use lookup only if the reply supplies "
                "the requested public subject. Otherwise respond normally or ask for a full question.")
        return ""

    def confirm(self, context, identity, start, now, sources, query):
        """Validate a model's lookup proposal against the original and current words."""
        turn = _turn(context, identity, start, sources)
        if not turn or not query or org_public.question(query) != query:
            return ""
        text = org_public._ADDRESS.sub("", org_meet_memory._request(context).strip())
        if query == org_public.question(text):
            return query
        prior = self._prior(identity, now, sources, turn)
        if not prior:
            local = _paired_temperature(identity, now, sources, turn, query)
            return local.question if local else ""
        value = _subject(text, sources)
        if not value:
            return ""
        if local := _temperature(prior, value):
            return local if org_weather._request(query) == org_weather._request(local) else ""
        # Require the exact complete reply and every content word of the
        # original question. Never allow new terms from other model context.
        words = org_aster_context._words(query)
        subject = org_aster_context._words(value)
        original = org_public._POLITE.sub("", org_aster_context._words(prior.question))
        def terms(phrase):
            return sorted(word for word in phrase.split() if word not in _CONNECTORS)
        if ((" " + subject + " ") not in (" " + words + " ")
                or terms(words) != terms(original + " " + subject)):
            return ""
        if org_public._LOCAL_FACT.search(words):
            # No I/O or cache fill here. An unconfirmed place needs the
            # speaker to ask a self-contained question before an external search.
            cities = org_weather._CACHE.get("stations", (0, {}))[1]
            if len(org_weather._matches(org_weather._normalize(value), cities)) != 1:
                return ""
        return query

    def spoke(self, context, identity, start, now, sources, action, line, public):
        """Only delivered clarifications open a slot, never an unplayed draft."""
        from . import org_meet
        turn = _turn(context, identity, start, sources)
        prior = self._prior(identity, now, sources, turn)
        self.reset()
        text = org_public._ADDRESS.sub("", org_meet_memory._request(context).strip())
        if prior and all(_check(key[-1], identity[0]) for key in turn):
            self._pending = prior._replace(sources=prior.sources + turn)
            return
        if (not turn or not org_meet._follow_window(identity)
                or not (action == "ask" or (action == "answer" and "?" in line))):
            return
        words = org_aster_context._words(line)
        if _PRIVATE.search(words):
            return
        if public:
            if not _REGION.search(words) or not org_weather.supports(public) or org_public.question(public) != public:
                return
            if public != org_public.question(text):
                if not prior:
                    self._pending = _paired_temperature(identity, now, sources, turn, public)
                    return
                value = _subject(text, sources)
                if not value or public != _temperature(prior, value):
                    return
                turn = prior.sources + turn
            self._pending = _Pending(now, turn, public, True)
        elif _request(text):
            request = org_aster_context._words(text)
            if org_public._LOCAL_FACT.search(request + " in subject") and not _PLACE.search(words):
                return
            self._pending = _Pending(now, turn, text)
