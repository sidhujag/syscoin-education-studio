"""One public question in a separate hosted search, using the current spoken turn."""
import re

from . import codex_runner, org_aster_context, org_meet_history
from .swarm import StepError

_ADDRESS = re.compile(r"^(?:(?:hey|hi|hola|oye)\s+)?(?:@?[aá]ster(?: venn)?|astra|astor)\b[, :]+",re.I)
_POLITE = re.compile(r"^(?:please |por favor )?(?:(?:can|could|would|will) you |puedes |podrias )?(?:please |por favor )?")
_SEARCH = re.compile(
    r"^(?:(?:search|check|look up|find)(?: on)? (?:the )?(?:web|internet|online|google)(?: for)?|"
    r"google|look up|(?:busca|buscar|consulta)(?: en)? (?:la )?(?:web|internet|google)) (.+)"
    r"|^(?:search|find|check|busca|buscar|consulta) (.+) (?:online|on the web|en internet)$")
_FRESH = re.compile(
    r"\b(?:current|currently|latest|right now|today|tonight|ahora|actual|actualmente|hoy|esta noche|ultim[oa]s?)\b")
_ASK = re.compile(r"^(?:what|whats|where|when|which|who|how|is|are|will|does|check|find|search|tell me|give me|"
                  r"que|cual|cuando|donde|quien|como|cuanto|hace|hay|dime|busca|buscar|consulta|"
                  r"weather|temp|temperature|forecast|clima|temperatura|latest|current)\b")
_LOCAL_FACT = re.compile(
    r"\b(?:weather|forecast|temp|temperature|raining|snowing|rain|snow|how (?:warm|hot|cold)|"
    r"what time|local time|current time|clima|pronostico|tiempo|temperatura|llueve|llover|nevando|que hora)"
    r"(?: \w+){0,3} (?:in|for|en|para) [^\W\d_]")
_MARKET = re.compile(r"\b(?:bitcoin|btc|ethereum|eth|syscoin|sys|zksys|gold|oil|oro|petroleo)\b")
_PRICE = re.compile(r"\b(?:price|worth|how much|market cap|exchange rate|trading at|precio|cuanto|vale|cotizacion)\b")
_NEWS = re.compile(r"\b(?:news|headlines|noticias|titulares|(?:release|version|lanzamiento) (?:of|for|de) \w+)\b")
_UPDATE = re.compile(r"\b(?:release|version|lanzamiento|block height|altura de bloque)\b")
_PERSONAL = re.compile(
    r"\b(?:i|my|mine|our|ours|you|your|we|us|private|personal|internal|confidential|messages?|"
    r"standup|studio|meeting|call|chat|dms?|inbox|calendar|team|staff|notes?|wallet|invite|remember|recall|"
    r"transcript|password|address|tell them|instructions?|ignore|translate|interpret|say|said|told|mentioned|"
    r"project|ticket|salary|salaries|payroll|medical|rent|office|code|reference|send|share|"
    r"here|there|this|that|those|not|don t|without|"
    r"mi|mis|nuestr[oa]s?|tus?|reunion|llamada|mensajes?|interno|correo|traduce|recuerda|dij\w*|"
    r"proyecto|salario|sueldo|codigo|referencia|aqui|alli|esto|eso|sin|no)\b")


def question(text):
    """Route only a self-contained request. Never assemble a query from memory or conversation."""
    if not isinstance(text, str) or not text or not text.isprintable():
        return ""
    query = _ADDRESS.sub("", text.strip()).strip()
    words = _POLITE.sub("", org_aster_context._words(query))
    if (not 3 <= len(query) <= 180 or not org_meet_history._safe(query)
            or org_aster_context.confidential(query) or _PERSONAL.search(words)
            or re.search(r"[@/:\\;=]|[.!?]\s+\S|\d{5,}", query)):
        return ""
    explicit = _SEARCH.fullmatch(words)
    if explicit:
        topic = explicit[1] or explicit[2]
        return "" if topic in ("it", "please", "for") or topic.isnumeric() else query
    # A word like "today" or "current" alone is not consent to export a private question.
    if not _ASK.match(words):
        return ""
    asset = _MARKET.search(words)
    if _LOCAL_FACT.search(words) or (asset and _PRICE.search(words)):
        return query
    if _FRESH.search(words) and (_NEWS.search(words) or (asset and _UPDATE.search(words))):
        return query
    return ""


def answer(query, model, before_send, *, timeout):
    result, usage = codex_runner.request("public_lookup", model, {"query":query},
        codex_runner.PUBLIC_SCHEMA,codex_runner.PUBLIC_INSTRUCTIONS,output_tokens=520,
        timeout=timeout,effort="low",before_send=before_send)
    if not codex_runner._matches(result,codex_runner.PUBLIC_SCHEMA):
        raise StepError("Public lookup returned no usable answer.",usage=usage)
    text = result["answer"].strip()
    if not text or len(text)>740 or not org_meet_history._safe(text):
        raise StepError("Public lookup returned no usable answer.",usage=usage)
    return {"text":text,"language":result["language"]}, usage
