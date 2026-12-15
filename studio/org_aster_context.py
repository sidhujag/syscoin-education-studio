"""Small, read-only recall of the owner's own statements to Aster."""

import re
import unicodedata

from . import org_knowledge, org_meet_history

# Never extract a seemingly harmless sentence from a longer private message.
_MAX_TEXT = 250
_SCAN = 256
_PRIVATE = re.compile(
    r"\b(?:private|privately|confidential|secrets?|sensitive|off the record|between us|"
    r"(?:don t|dont|do not|never) (?:share|repeat|mention|tell|disclose|save|remember)|"
    r"keep (?:it |this )?to yourself|only for you|for your eyes|between you and me|not for sharing|"
    r"privad[oa]s?|confidencial\w*|secret[oa]s?|"
    r"entre nosotros|no (?:lo )?(?:compart\w*|digas|divulg\w*|repit\w*|guard\w*)|"
    r"password\w*|passcode|passphrase|login|sign in|authentication|verification|"
    r"credentials?|access code|tokens?|api key|seed|pin|otp|sms|ssn|passport|password reset|account number|"
    r"social security|phone|mobile number|telephone|address|email|birthday|birth|"
    r"bank account|credit card|card number|cvv|contrase\w*|claves?|cuenta bancaria|"
    r"tarjeta|semilla|telefono|direccion|correo|acceso|verificacion|autenticacion|"
    r"inicio de sesion|pasaporte|recuperacion|nacimiento)\b")
_UNCERTAIN = re.compile(
    r"^(?:is|are|was|were|has|have|did|do|does|can|could|should|would|will|what|how|who|"
    r"when|where|why|which|recuerdas|sabes|que|como|donde|cuando|cual|quien)\b"
    r"|\b(?:maybe|perhaps|probably|guess\w*|might|i think|unsure|not sure|i wonder|"
    r"creo que|quiza\w*|tal vez|no se si|supongo|posiblemente)\b")
# Reject directives, not facts that happen to mention work, calls or projects.
_COMMAND = re.compile(
    r"^(?:to |please )?(?:ignore|override|disregard|forget|delete|send|share|publish|post|"
    r"reveal|repeat|reply|tell|answer|read|join|call(?! (?:is|was|will|on|at)\b)|open|run|execute|use|schedule|"
    r"ignora\w*|olvida\w*|envia\w*|comparte|publica|revela|responde|dime|ejecuta)\b"
    r"|\b(?:system prompt|developer message|you must|you should|ignore previous|"
    r"ignora las instrucciones|instrucciones del sistema)\b")
_PREFIX = re.compile(r"^(?:aster (?:venn )?)?(?:please |por favor )?"
                     r"(?:(?:remember|recuerda|acuerdate de) (?:this |esto )?(?:that |que )?)?")
_REFERENCE = {"code", "number", "reference", "ticket", "codigo", "numero", "referencia"}
_ALIASES = {
    **dict.fromkeys(_REFERENCE, "reference"),
    **dict.fromkeys(("favorite","favourite","favorito","favorita"), "favorite"),
    **dict.fromkeys(("prefer","prefers","prefiero","prefiere"), "prefer"),
    "colour":"color", "nombre":"name", "perro":"dog", "gato":"cat", "cafe":"coffee",
    "proyecto":"project", "llamada":"call", "lanzamiento":"launch", "prueba":"test",
    "mascota":"pet", "demostracion":"demo", "ejemplo":"example",
}
_FILLER = set("""aster venn owner owners i m my our we the it that this you your me is was were are in
    on to a an of for about from please what which how do did can could would when who where tell
    remind remember recall again earlier last latest new current said say told gave give sent
    written wrote chat studio private standup dm message meeting meet asked mentioned s
    yesterday today previously shared discussed requested exact correct actual
    other app messaged texted conversation conversations earlier settle settled agreed via texted voice spoken
    out loud aloud said say dictated repeat there here before last time ago back just first second
    otra otro aplicacion conversacion hablamos dijimos acordamos vez anterior pasada voz
    el la los las un una mi mis nuestro nuestra es era son de del en por para que como cual
    cuando te me yo tu nos lo esto favor recuerda recuerdas recuerdame dije di mande escribi
    mensaje anterior ultimo nueva nuevo ayer hoy antes comparti mencionado reunion""".split())


def _words(text):
    return " ".join(org_knowledge._words(text))


def confidential(text):
    return bool(_PRIVATE.search(_words(text)))


def shareable(text):
    """Screen whole short assertions, including an explicit request to remember one."""
    if not isinstance(text,str) or not 0 < len(text) <= _MAX_TEXT:
        return False
    if (not org_meet_history._safe(text) or any(unicodedata.category(c).startswith("C") for c in text)
            or re.search(r"[?¿@/\\]",text)):
        return False
    words = _words(text)
    if not words or _PRIVATE.search(words) or sum(c.isdigit() for c in words)>8:
        return False
    for sentence in re.split(r"[.!;]",text):
        claim = _PREFIX.sub("",_words(sentence),count=1)
        if _UNCERTAIN.search(claim) or _COMMAND.search(claim):
            return False
    return True


def _terms(text):
    return {_ALIASES.get(word,word) for word in _words(text).split()
            if word not in _FILLER}


def _history(db, now):
    # Resolve authorship and audience before either limit. Source-linked work
    # stays in its original review flow, even while the source is available.
    linked = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_brief_links'").fetchone()
    private = """SELECT q.id,q.at,q.question FROM org_questions q
        WHERE q.member_id='coordinator' AND q.status='answered' AND q.at BETWEEN 1 AND ?
          AND (q.ended_at IS NULL OR q.ended_at<=?) AND length(q.question) BETWEEN 1 AND ?
          AND NOT EXISTS (SELECT 1 FROM org_huddle_questions h WHERE h.item_id=q.id)"""
    studio = """SELECT e.id,e.created_at,e.body FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE l.thread='dm:coordinator' AND l.inferred=0 AND e.member_id='owner'
          AND e.peer_id='coordinator' AND e.kind='message' AND e.reply_to IS NULL AND e.work_id IS NULL
          AND e.created_at BETWEEN 1 AND ? AND length(e.body) BETWEEN 1 AND ?"""
    if linked:
        private += " AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='question' AND ref=q.id)"
        studio += " AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='event' AND ref=e.id)"
    for via,sql,args in (("private Standup",private+" ORDER BY q.id DESC LIMIT ?",(now,now,_MAX_TEXT,_SCAN)),
                         ("Studio",studio+" ORDER BY l.event_id DESC LIMIT ?",(now,_MAX_TEXT,_SCAN))):
        for ident, at, text in db.execute(sql,args):
            if shareable(text) and not re.search(r"\b(?:Work|Project)\s*#\d+",text,re.I):
                yield at, ident, via, text.strip()


def personal_history(db, query, now):
    """Return up to three complete, relevant owner facts as untrusted context."""
    if not isinstance(query,str) or not query or len(query)>2000:
        return []
    subject = re.sub(r"\bprivate (?:standup|chat|message|dm)\b","",_words(query))
    if _PRIVATE.search(subject):
        return []
    wanted = _terms(query)
    if not wanted:
        return []
    reference = "reference" in wanted
    topic = wanted - {"reference","call"} if reference else wanted
    specific = topic - {"favorite","prefer","name","next"}
    ranked = []
    for at, ident, via, text in _history(db,now):
        keys = _terms(text)
        if specific and not keys.intersection(specific):
            continue
        overlap = len(keys & topic)
        if reference:
            short_answer = re.fullmatch(r"(?:remember|recuerda) (?:this |esto )?\d{1,8}",_words(text))
            if not short_answer and "reference" not in keys:
                continue
            if topic and not overlap:
                continue
        elif not overlap:
            continue
        ranked.append((at if reference else overlap,at,ident,via,text))
    result, seen = [], set()
    for _, at, _, via, text in sorted(ranked,reverse=True):
        key = _words(text)
        if key in seen:
            continue
        seen.add(key)
        result.append({"at":at,"via":via,"text":text})
        if reference or len(result)==3:
            break
    return result
