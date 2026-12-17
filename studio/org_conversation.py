"""Recall subjects and private dialogue boundaries."""
import re
import unicodedata
from . import org_knowledge, org_meet_history

_MAX_TEXT = 250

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

_COMMAND = re.compile(
    r"^(?:to |please )?(?:ignore|override|disregard|forget|delete|send|share|publish|post|"
    r"reveal|repeat|reply|tell|answer|read|join|call(?! (?:is|was|will|on|at)\b)|open|run|execute|use|schedule|"
    r"ignora\w*|olvida\w*|envia\w*|comparte|publica|revela|responde|dime|ejecuta)\b"
    r"|\b(?:system prompt|developer message|you must|you should|ignore previous|"
    r"ignora las instrucciones|instrucciones del sistema)\b")

_PREFIX = re.compile(r"^(?:(?:hi|hey|hello|hola|oye) )?(?:please |por favor )?"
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

_FILLER = set("""owner owners i m my our we the it that this you your me is was were are in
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

_ASK = re.compile(
    r"\b(?:what|which|who|where|when|why|how|remember|remind|recall|repeat|tell|give|read|"
    r"did|do|does|can|could|would|again|source|origin|que|cual|cuando|quien|donde|"
    r"dime|recuerd\w*|recordar|repite\w*|sabes|puedes|podrias)\b")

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
    return "Studio" if direct else "Studio call"


def fact_topics(query):
    """Open vocabulary for personal facts in either private channel."""
    return _terms(query) - _EXCHANGE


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
