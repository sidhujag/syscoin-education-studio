"""Resolve explicit call invitations against the active roster. Never seat or contact anyone."""
from collections import defaultdict
import re

from .org_roster import _name_key


_ADDRESS = re.compile(r"^(?:(?:hey|hi|hello|okay|ok|hola|oye)[ ,]+)?@?aster(?: venn)?(?:[ ,:!.–—-]+)")
_POLITE = re.compile(r"^(?:please|por favor)[ ,]+")
_ASK = re.compile(r"^(?:(?:can|could|will|would) you|puedes|puede|podrias|podria)[ ,]+")
_TAIL = re.compile(r"(?:[ ,]+(?:please|por favor|now|ahora|thanks|gracias))+$")
_EN = ("invite", "add", "bring", "get", "pull", "ask", "have")
_ES = ("invita", "invitar", "agrega", "agregar", "anade", "anadir", "trae", "traer",
       "incluye", "incluir", "suma", "sumar", "incorpora", "incorporar", "pidele", "pedirle")
# A request for a report, calendar invitation or another meeting is not a
# request to change the audience of this conversation.
_ROOM = re.compile(
    r" (?:(?:(to join|join)|to|in|into|on|onto|for) (?:(?:this|the|our|my|the current|our current) )?"
    r"(?:call|meeting|room|team room|huddle|standup|meet|google meet|video call)"
    r"|(?:a (?:esta|la|nuestra|este|el)|en (?:esta|la|nuestra|este|el)|al) "
    r"(?:llamada|reunion|videollamada|sala|meet))$")
_JOIN = re.compile(r" (?:to join(?: us)?|join(?: us)?|que se unan?|para que se unan?)$")
_HOLD = re.compile(
    r"\b(?:not|no|never|don'?t|can'?t|won'?t|wouldn'?t|shouldn'?t|unless|if|when|after|before|until|"
    r"except|without|instead|maybe|later|tomorrow|whether|si|cuando|antes|despues|hasta|sin|"
    r"excepto|nunca|manana|luego|quizas)\b")
_SPLIT = re.compile(r" *, *(?:(?:and|y|e) )?| *& *| (?:and|plus|y|e) ")
_SECTORS = {
    "marketing":"marketing", "mercadotecnia":"marketing", "mercadeo":"marketing",
    "engineering":"engineering", "ingenieria":"engineering",
    "community":"community", "comunidad":"community",
    "developers":"developers", "developer":"developers", "development":"developers",
    "product development":"developers", "product":"developers", "desarrollo":"developers",
    "desarrolladores":"developers", "desarrollo de producto":"developers",
    "desarrollo de productos":"developers",
}
_TITLE = r"(?:head|lead|leader|manager|director|lider|jefe|jefa|directora|responsable)"
_PLURAL = r"(?:heads|leads|leaders|managers|directors|lideres|jefes|jefas|directores|directoras|responsables)"


def _parse(text):
    if not isinstance(text, str) or not 0 < len(text) <= 800:
        return None
    phrase = _name_key(text).lstrip("¿¡")
    phrase = _ADDRESS.sub("", phrase).lstrip("¿¡")
    asked = phrase.endswith("?")
    phrase = _TAIL.sub("", phrase.rstrip(".!?")).strip()
    phrase = _POLITE.sub("", phrase)
    question = _ASK.match(phrase)
    if question:
        phrase = _POLITE.sub("", phrase[question.end():])
    elif asked:
        return None
    verb, _, targets = phrase.partition(" ")
    if (verb not in _EN + _ES or not targets or _HOLD.search(targets)
            or re.search(r'[?!;:"@/“”]|\. ', targets)):
        return None
    spanish = verb in _ES
    room = _ROOM.search(targets)
    if room:
        targets = targets[:room.start()]
    join = _JOIN.search(targets)
    if join:
        targets = targets[:join.start()]
    inside = verb in ("bring", "get", "pull") and (targets.startswith("in ") or targets.endswith(" in"))
    if inside:
        targets = targets.removeprefix("in ").removesuffix(" in")
    if verb in ("get", "pull") and not (inside or room or join):
        return None
    join = bool(join or (room and room[1]))
    if verb in ("ask", "have", "pidele", "pedirle") and not join:
        return None
    if (not targets or re.search(r"\b(?:to|for|into|on|onto|about|para|sobre)\b", targets)
            or not spanish and re.search(r"\b(?:a|an) ", targets)):
        return None
    explicit = room or join or inside or verb in ("invite", "invita", "invitar")
    return targets, spanish, bool(explicit)


def _role(text):
    text = re.sub(r"^(?:the|our|el|la|los|las|el equipo de|la persona) ", "", text)
    return re.sub(r"^(?:the|la|el|equipo de) ", "", text).removesuffix(" team")


def _sector(text, shared):
    text = _role(text)
    if not shared:
        match = re.fullmatch(rf"{_TITLE} (?:of|de|del) (.+)|(.+) {_TITLE}", text)
        if not match:
            return None
        text = _role(match[1] or match[2])
    return _SECTORS.get(text)


def _clarify(spanish, ambiguous):
    if spanish:
        reason = "Hay más de una coincidencia." if ambiguous else "No identifiqué a todo el grupo."
        help_text = "Dime el nombre completo de cada persona o el cargo de quien dirige el equipo."
    else:
        reason = "More than one person matches." if ambiguous else "I couldn’t match everyone on the active team."
        help_text = "Please give each person’s full name or specify the team lead."
    return {"members":[], "message":reason + " " + help_text}


def resolve(db, text):
    """Return None for ordinary conversation. Resolve a whole invitation or none of it."""
    parsed = _parse(text)
    if parsed is None:
        return None
    targets, spanish, explicit = parsed
    if spanish:
        targets = re.sub(r"^(?:a|al) ", "", targets)
    shared = re.fullmatch(rf"{_PLURAL} (?:of|de) (.+)|(.+) {_PLURAL}", _role(targets))
    parts = _SPLIT.split((shared[1] or shared[2]) if shared else targets)
    names, heads = defaultdict(dict), defaultdict(dict)
    for key, name, parent, sector, rank in db.execute(
            "SELECT id,name,parent_id,sector,rank FROM org_members WHERE active=1"):
        canonical = _name_key(name)
        names[canonical][key] = name
        names[canonical.partition(" ")[0]][key] = name
        if parent == "coordinator" and rank == "manager":
            heads[sector][key] = name
    selected = {}
    for part in parts:
        if spanish:
            part = re.sub(r"^(?:a|al) ", "", part)
        sector = _sector(part, shared)
        matches = dict(heads.get(sector, {}))
        if not shared:
            matches.update(names.get(part, {}))
        if len(matches) != 1:
            if not explicit and not matches and not (sector or shared):
                return None
            return _clarify(spanish, bool(matches))
        selected.update(matches)
    members = [{"id":key, "name":name} for key, name in selected.items()]
    labels = list(selected.values())
    if len(labels) > 1:
        labels = [", ".join(labels[:-1]) + (" y " if spanish else " and ") + labels[-1]]
    message = f"Encontré a {labels[0]} para esta llamada." if spanish else f"I found {labels[0]} for this call."
    return {"members":members, "message":message}
