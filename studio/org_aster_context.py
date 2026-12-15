"""Small, read-only recall of the owner's own statements to Aster."""

import re
import unicodedata

from . import org_knowledge, org_meet_history

# Never extract a seemingly harmless sentence from a longer private message.
_MAX_TEXT = 250
_SCAN = 256
_PRIVATE = re.compile(
    r"\b(?:private|privately|confidential|in confidence|secrets?|sensitive|off the record|between us|"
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
_PREFIX = re.compile(r"^(?:(?:hi|hey|hello|hola|oye) )?(?:(?:aster|astra|astor|esther) (?:venn )?)?(?:please |por favor )?"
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

# Discard words describing the exchange, independently of its subject.
_EXCHANGE = set("""chats messages direct dms stand up hear heard know send type typed write paste pasted
    post posted read ask mention reminded repeating speak spoke verbally over through during across into
    with see access and still now recently most recent hey hi hello ok okay so well then exactly really prior
    previous thing also want need look have had has been its astra astor esther why does if yes
    ultima reciente ahora mismo sobre directamente directo directos mensajes donde sabes recuerdo dime
    repite repiteme recordar puedes podrias quien fue dijiste diste dio envie escribiste hablado hablada
    oiste escuchaste mencione dicte hola oye entonces ver ves y si privado privados solo ese esa""".split())
_REFERENCE_FILLER = set("""reference call calls get got getting come came learn learned find found knew
    right few moment moments minute minutes seconds think try actually source origin original only one
    check going go down hace unos minutos momento viene vino sacaste saber""".split())
_RECENT = re.compile(
    r"\b(?:i (?:tell|told|say|said|mention|mentioned|send|sent|wrote|write|share|shared)|"
    r"my (?:last|latest|previous|most recent) (?:studio )?(?:direct )?(?:dm|message)|"
    r"te (?:dije|conte|mencione|mande|envie|escribi)|mi ultimo mensaje)\b")
_OTHER_TASK = re.compile(
    r"\b(?:number of|numero de (?:los|las)|how many|how much|count of|random number|prime number|"
    r"block number|version number|line number|source code|code review|codigo fuente|revision de codigo|"
    r"generate|calculate|multiply|divide|subtract|plus|minus|times|calcula\w*|genera\w*)\b")
_PROGRAMMING = re.compile(
    r"\b(?:review\w*|compil\w*|you (?:write|wrote)|implement\w*|execut\w*|run|ran|debug\w*|"
    r"patch\w*|merg\w*|audit\w*|fix\w*|diff|commit|revis\w*|ejecut\w*)\b")
_ASK = re.compile(
    r"\b(?:what|which|who|where|when|why|how|remember|remind|recall|repeat|tell|give|read|"
    r"did|do|does|can|could|would|again|source|origin|que|cual|cuando|quien|donde|"
    r"dime|recuerd\w*|recordar|repite\w*|sabes|puedes|podrias)\b")
_REMEMBER_VALUE = re.compile(
    r"(?:(?:aster|astra|astor|esther) (?:venn )?)?(?:please |por favor )?(?:i want you to |quiero que )?"
    r"(?:remember|recuerda|recuerdes|acuerdate de) (?:this |that |esto |que )?\d{1,8}"
    r"(?: for (?:me|later|next time)| para (?:luego|despues))?")
_SHORT_UPDATE = re.compile(
    r"(?:(?:correction|actually|make that|i meant|corrijo|correccion|quise decir|en realidad) )?"
    r"(?:(?:use|it is|it s|it was|es|era|usa) )?\d{1,8}(?: instead| en su lugar)?")


def _words(text):
    return " ".join(org_knowledge._words(text))


def confidential(text):
    return bool(_PRIVATE.search(_words(text)))


def _private_request(words):
    # Describing the channel doesn't make the question itself confidential.
    # The statements still pass the original whole-message privacy checks.
    return _PRIVATE.search(re.sub(
        r"\b(?:private (?:stand ?up|chat|(?:direct )?messages?|dms?)|"
        r"(?:standup|chat|mensaje) privado|mensajes privados)\b", "", words))


def reference_source(query):
    """Only an explicit DM or private Standup names a single personal channel."""
    words = _words(query)
    direct = re.search(r"\b(?:dms?|direct messages?|mensajes? directos?)\b", words)
    room = re.search(r"\b(?:private stand ?up|stand ?up privado)\b", words)
    if bool(direct) == bool(room):
        return ""
    return "Studio" if direct else "private Standup"


def fact_topics(query):
    """Open vocabulary for personal facts in either private channel."""
    return _terms(query) - _EXCHANGE


def reference_topics(query):
    """Normalized subjects and explicit values, without the recall phrasing."""
    return fact_topics(query) - _REFERENCE_FILLER


def reference_request(query):
    """Is the owner asking for a particular reference, or where it came from?"""
    if not isinstance(query,str) or not query or len(query)>2000:
        return False
    words = _words(query)
    keys = _REFERENCE.intersection(words.split())
    if not keys or _private_request(words) or _OTHER_TASK.search(words):
        return False
    if keys <= {"code","codigo"} and _PROGRAMMING.search(words):
        return False
    if re.search(r"\b(?:remember|store|save|recall) (?:a|any) (?:number|code|reference)\b",words):
        return False
    return bool(_ASK.search(words) or "?" in query)


def shareable(text, *, short_update=False):
    """Screen whole short assertions, including an explicit request to remember one."""
    if not isinstance(text,str) or not 0 < len(text) <= _MAX_TEXT:
        return False
    if (not org_meet_history._safe(text) or any(unicodedata.category(c).startswith("C") for c in text)
            or re.search(r"[?¿@/\\]",text)):
        return False
    words = _words(text)
    # A long identifier can be sensitive. Separate quantities, dates and
    # decimal places in an ordinary statement aren't a single identifier.
    if not words or _PRIVATE.search(words) or re.search(r"\d{9,}", text):
        return False
    for sentence in re.split(r"[.!;]",text):
        claim = _PREFIX.sub("",_words(sentence),count=1)
        if _UNCERTAIN.search(claim) or (_COMMAND.search(claim) and not (
                short_update and _SHORT_UPDATE.fullmatch(words))):
            return False
    return True


def _terms(text):
    return {_ALIASES.get(word,word) for word in _words(text).split()
            if word not in _FILLER}


def _history(db, now, source=""):
    # Resolve authorship and audience before either limit. Source-linked work
    # stays in its original review flow, even while the source is available.
    linked = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_brief_links'").fetchone()
    # A skipped owner entry is still a boundary. Do not pair a short answer
    # with the wrong subject across a confidential, held or oversized entry.
    private = """SELECT q.id,q.at,CASE WHEN q.status='answered' AND length(q.question) BETWEEN 1 AND :size
        AND (q.ended_at IS NULL OR q.ended_at<=:now) {} THEN q.question END FROM org_questions q
        WHERE q.member_id='coordinator' AND q.at BETWEEN 1 AND :now
        AND NOT EXISTS (SELECT 1 FROM org_huddle_questions h WHERE h.item_id=q.id)
        ORDER BY q.id DESC LIMIT :cap""".format(
            "AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='question' AND ref=q.id)" if linked else "")
    studio = """SELECT e.id,e.created_at,CASE WHEN e.reply_to IS NULL AND e.work_id IS NULL
        AND length(e.body) BETWEEN 1 AND :size {} THEN e.body END
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE l.thread='dm:coordinator' AND l.inferred=0 AND e.member_id='owner'
        AND e.peer_id='coordinator' AND e.kind='message' AND e.created_at BETWEEN 1 AND :now
        ORDER BY l.event_id DESC LIMIT :cap""".format(
            "AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='event' AND ref=e.id)" if linked else "")
    for via,sql in (("private Standup",private),("Studio",studio)):
        if source and via!=source:
            continue
        rows = db.execute(sql,dict(now=now, size=_MAX_TEXT, cap=_SCAN)).fetchall()
        previous = None
        for ident, at, text in reversed(rows):
            prior, previous = previous, None
            if not text or re.search(r"\b(?:Work|Project)\s*#\d+",text,re.I):
                continue
            update = bool(prior and 0<=at-prior[0]<=300 and _SHORT_UPDATE.fullmatch(_words(text)))
            if not shareable(text, short_update=update):
                continue
            keys = _terms(text)
            if update:
                keys.update(prior[1])
            elif _REMEMBER_VALUE.fullmatch(_words(text)):
                keys.add("reference")
            if "reference" in keys:
                previous = (at, {k for k in keys if not k.isdigit()})
            yield at, ident, via, text.strip(), keys, update


def personal_history(db, query, now):
    """Return up to three complete, relevant owner facts as untrusted context."""
    if not isinstance(query,str) or not query or len(query)>2000:
        return []
    words = _words(query)
    if _private_request(words):
        return []
    wanted = fact_topics(query)
    reference = "reference" in wanted
    if reference and not reference_request(query):
        return []
    # A request for the last thing the owner said may have no topic. A
    # capability question alone never opens a general history window.
    latest = not wanted and _RECENT.search(words) and _ASK.search(words) and "first" not in words.split()
    if not (wanted or latest):
        return []
    topic = wanted - _REFERENCE_FILLER if reference else wanted
    numbers = {k for k in topic if k.isdigit()}
    specific = topic - {"favorite","prefer","name","next"}
    ranked = []
    for at, ident, via, text, keys, update in _history(db,now,reference_source(query)):
        if specific and not keys.intersection(specific):
            continue
        if (reference or latest) and "reference" in keys and not (
                update or _REMEMBER_VALUE.fullmatch(_words(text)) or org_meet_history.reference_value(text)):
            continue
        overlap = len(keys & topic)
        if latest:
            # Skip acknowledgments, unsupported numbers and question echoes.
            content = keys - _EXCHANGE - {"thanks","thank","great","gracias","bien","vale"}
            if not any(k.isalpha() for k in content):
                continue
        elif reference:
            if "reference" not in keys or not numbers.issubset(keys):
                continue
            if topic and not overlap:
                continue
        elif not overlap:
            continue
        ranked.append((at if reference else overlap,at,ident,via,text))
    result, seen = [], set()
    for _, at, _, via, text in sorted(ranked,reverse=True):
        # IDs are monotone within one table only. Two different sources with
        # the same second cannot establish which owner correction came last.
        if (reference or latest) and result:
            if at!=result[0]["at"]:
                break
            if any(item["via"]==via for item in result):
                continue
        key = _words(text)
        if key in seen:
            continue
        seen.add(key)
        result.append({"at":at,"via":via,"text":text})
        if len(result)==3:
            break
    return result
