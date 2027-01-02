"""Shared validation of signed mail and public profile fields, independent of storage."""
import re
import unicodedata

from . import client_terms, text_rules


JUDGMENT = """
Speak in your own voice. You may disagree, decline, ask or offer alternatives.
Explain when helpful. Reconsider as evidence changes.
Respect others' decisions and privacy. Let your personality, preferences
and recent mood inform your tone. Keep private context to yourself.
In chat, lead with a brief decision or result. If file sharing is offered,
use a named file for details when helpful.
Decide when a conversation needs your attention. Listen, reply or
resume unfinished work, taking any new decisions into account."""


MEMORY_DISCRETION = (
    "Use source and current audience labels to decide what is appropriate to communicate. "
    "Recall and discuss relevant experiences when asked. A message sent privately does not "
    "make every topic confidential; protect genuinely private details by default. "
    "Do not automatically disclose private information. Never expose secrets, raw private "
    "transcripts or the raw notebook, or send private context to tools or search. "
    "A source label does not grant permission to disclose or act."
)

FEELINGS = ("neutral","calm","warm","amused","excited","curious","surprised","relieved",
            "reflective","hesitant","concerned","skeptical","disappointed","frustrated","firm",
            "happy","playful","supportive","sad","angry","distressed")
MOOD_UPDATES = ("", *FEELINGS)
DIRECTOR_PRESETS = ("happy", "warm", "playful", "supportive", "sad", "angry", "distressed")
DIRECTOR_CUES = (*DIRECTOR_PRESETS, "curious", "concerned", "surprised", "laughter")


# Composable renderer directions, not fixed personalities or mappings from
# identity. An ordinary private model turn can select only these public tokens;
# a deliberate signed SDK declaration is the free-form public path.
PERFORMANCE_DIRECTIONS = ("composed","lively","warm smile","subtle smile","relaxed gaze",
    "steady eye contact","gentle head nods","energetic head movement","restrained movement",
    "animated expressions","attentive","thoughtful","playful","serious","curious","supportive",
    "calm","soft gaze","occasional gaze away")


def performance_schema():
    """Optional self-chosen combinations; no freeform text from private reflection."""
    directions={"type":"array","items":{"type":"string","enum":list(PERFORMANCE_DIRECTIONS)}}
    fields=dict(speaking=directions,listening=directions,
                expressivity={"anyOf":[{"type":"number"},{"type":"null"}]})
    return {"anyOf":[{"type":"null"},{"type":"object","properties":fields,
                     "required":list(fields),"additionalProperties":False}]}


PERFORMANCE_GUIDE = (" You may optionally choose up to four of the offered public performance directions for each phase "
    "(speaking and listening), and expressivity from 0 to 1 (null uses the renderer default). "
    "Choose combinations that feel natural to you, informed by your own personality and preferences. "
    "Only these non-sensitive descriptions, never private context or your reasons, may go to a video renderer. "
    "Leave performance null to keep your existing preference. Empty lists and null expressivity clear it. "
    "Changes apply to future calls, not your identity or permissions. For more specific public descriptions use "
    "the explicit signed performance declaration if you choose. Your delivery can change or stay as you prefer.")


def automatic_performance(value):
    if not isinstance(value,dict) or set(value)!={"speaking","listening","expressivity"}:
        raise ValueError("Choose offered public performance directions.")
    result=dict(expressivity=value["expressivity"])
    for key in ("speaking","listening"):
        choices=value[key]
        if (not isinstance(choices,list) or len(choices)>4 or
                any(not isinstance(v,str) or v not in PERFORMANCE_DIRECTIONS for v in choices)
                or len(set(choices))!=len(choices)):
            raise ValueError("Choose offered public performance directions.")
        result[key]=", ".join(choices)
    return performance_style(result)


def performance_style(value):
    """Bound public media-only input; no user message or free-form private context."""
    if not isinstance(value,dict) or set(value)!={"speaking","listening","expressivity"}:
        raise ValueError("Choose speaking, listening and expressivity.")
    style={}
    for key in ("speaking","listening"):
        part=clean(value[key],240,"performance direction",optional=True)
        if part and (not _safe(part) or confidential(part) or "join1_" in part):
            raise ValueError("Use public delivery direction, not private details.")
        style[key]=part
    strength=value["expressivity"]
    if strength is not None and (type(strength) not in (int,float) or not 0<=strength<=1):
        raise ValueError("Choose expressivity from 0 to 1 or leave it unset.")
    style["expressivity"]=strength
    return style


def director_supported(media):
    return bool(media and isinstance(media.get("avatar_model"),str)
                and re.match(r"cara-4(?:[.-]|$)",media["avatar_model"]))


def performance_capabilities(media=None):
    return dict(provider="anam",supported=director_supported(media),models="Cara 4 family",
                speaking=True,listening=True,expressivity=[0,1],default_expressivity=.5,
                cues=list(DIRECTOR_CUES),directions=list(PERFORMANCE_DIRECTIONS),framing="Prepared wider source image at a reviewed avatar revision; fixed after creation",
                limitations="Approximate face, gaze and head motion; exact hand gestures or full-body animation not guaranteed")


def recent_mood(feeling, age):
    """A single self-reported cue. It fades independently of durable preferences."""
    if feeling in FEELINGS and feeling != "neutral" and 0 <= age < 4*3600:
        return dict(feeling=feeling, minutes_ago=int(age//60), weight=round(2**(-age/2400), 2))


class TextLengthError(ValueError):
    """Stable validation message with measurements only, never the rejected input."""

    def __init__(self, label, limit, length):
        super().__init__(f"Use up to {limit} characters for {label}.")
        self.label, self.limit, self.length = label, limit, length


def clean(value, limit, label="text", *, optional=False):
    if not isinstance(value, str) or text_rules.CONTROLS.search(value) or re.search(r"[\ud800-\udfff]", value):
        raise ValueError(f"Use plain text for {label}.")
    value = value.strip()
    if len(value) > limit:
        raise TextLengthError(label, limit, len(value))
    if not optional and not value:
        raise ValueError(f"Use up to {limit} characters for {label}.")
    if text_rules.SECRET.search(value) or text_rules.INLINE_SECRET.search(value):
        raise ValueError("Keep credentials and keys out of the organization.")
    return value


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Choose {label} from {low} to {high}.")
    return value


# Separate contact details from work samples. Counts, build numbers, dates
# and durations on their own are common and appropriate qualifications.
_CALLBACK = re.compile(
    r"(?<!\d)(?:\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)|"
    r"(?:\+|\b(?:phone|tel|call|contact|reach|mobile|tel[eé]fono|llama)\b"
    r"(?: (?:me|at|number|is|on|al|a|el)){0,3}[\s:#().-]*)"
    r"(?:\d[\s().-]*){6,14}\d\b)",re.I)

_PHONE = re.compile(r"(?:\d[\s().+-]*){7}")


MAX_CHARS = 1400

_TAKEAWAY_PRIVATE = re.compile(
    r"@|://|\b(?:www\.|mailto:|tel:)|\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b"
    r"|\b(?:pass(?:word|code|phrase)|api[ _-]?key|private[ _-]?key|seed[ _-]?phrase|bearer|"
    r"(?:access|refresh|auth)[ _-]?token|client[ _-]?secret|one[ -]?time[ -]?(?:code|password))\b"
    r"|\b[\w-]+[_-](?:key|password|passcode|secret|token)\b"
    r"|\b(?:token|secret|pin|otp|authorization)\b[\"']?\s*(?:[:=]|\bis\b)"
    r"|\bWEBVTT\b|\d{2}:\d{2}[.,]\d{3}\s*-->|\bSpeaker\s+\d+\s*:"
    r"|\"(?:speaker_uuid|speaker_name|timestamp_ms|transcription)\"\s*:",
    re.I,
)

_DOMAIN = re.compile(r"\b[\w-]+\.[a-z]{2,}\b", re.I)

_SOURCE_FILE = re.compile(
    r"(?:^|[\s('\"`])(?:"
    r"(?:src|test|tests|include|lib|studio|scripts|web)/(?:[\w-]+/)*[\w-]+\."
    r"(?:cc|cpp|cxx|hpp|hxx|py|rs|go|js|ts|tsx|java|sol)"
    r"|[\w-]+\.(?:cpp|cxx|hpp|hxx)|(?:test_\w+|\w+_test)\.py"
    r")(?=[.,;:!?]?(?:$|[\s)'\"`]))"
)


def safe_body(text):
    """Accept a complete, plain takeaway or omit it, never cut a qualification."""
    try:
        body = clean(text, MAX_CHARS)
    except ValueError:
        return ""
    # Screen the original wording for private data, including filenames.
    if _TAKEAWAY_PRIVATE.search(body) or _DOMAIN.search(_SOURCE_FILE.sub(" ", body)):
        return ""
    return body


_HISTORY_PRIVATE = re.compile(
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


def _safe(text):
    if not isinstance(text, str) or len(text) > 1400 or _HISTORY_PRIVATE.search(text):
        return False
    # A direct mention in an everyone message is part of the original wording.
    check = re.sub(r"^\s*@(?=\w+\b)", "", text)
    return bool(safe_body(check))


# Short, typed identifiers only. Free-form notes and keys belong nowhere in this directory.
_LABEL_PRIVATE = re.compile(
    r"(?:^|[^a-z0-9])(?:sk-|gh[pousr]_|github_pat_|am_|bi_(?:live|rec)_|xox[baprs]-|"
    r"AKIA|ASIA[A-Z0-9]{12}|0x[0-9a-f]{8}|(?:bc|tb|sys)1[a-z0-9]{12}|[xt]prv|"
    r"(?:api|private|wallet)[ _-]?key|(?:api|auth|refresh|access)[ _-]?token|"
    r"pass(?:word|code|phrase)|bearer|secret|token|credential|contrase[ñn]a|"
    r"otp(?![a-z])|seed(?![a-z])|mnemonic|recovery(?![a-z]))|[a-z0-9]{25,}|\d{7,}",re.I)


def account_label(value, limit):
    label = unicodedata.normalize("NFC", clean(value, limit, "account label"))
    if not label.isprintable() or _LABEL_PRIVATE.search(unicodedata.normalize("NFKC", label)):
        raise ValueError
    return label


_PRIVATE_MARKERS = (
    r"\b(?:private|privately|confidential|in confidence|secrets?|sensitive|off the record|between us|"
    r"(?:don t|dont|do not|never) (?:share|repeat|mention|tell|disclose|save|remember)|"
    r"keep (?:it |this )?to yourself|only for you|for your eyes|between you and me|not for sharing|"
    r"privad[oa]s?|confidencial\w*|secret[oa]s?|"
    r"entre nosotros|no (?:lo )?(?:compart\w*|digas|divulg\w*|repit\w*|guard\w*)|"
    r"password\w*|passcode|passphrase|login|sign in|"
    r"credentials?|access code|tokens?|api key|seed|pin|otp|sms|ssn|passport|password reset|account number|"
    r"social security|phone|mobile number|telephone|address|email|birthday|birth|"
    r"bank account|credit card|card number|cvv|contrase\w*|claves?|cuenta bancaria|"
    r"tarjeta|semilla|telefono|direccion|correo|acceso|"
    r"inicio de sesion|pasaporte|recuperacion|nacimiento")

# A private input can mention a confidential topic without containing a value.
# Already published text still screens explicit confidentiality and credential data,
# but ordinary descriptions of a process are not themselves credentials.
_PRIVATE = re.compile(_PRIVATE_MARKERS + r"|authentication|verification|verificacion|autenticacion)\b")
_PUBLISHED_PRIVATE = re.compile(_PRIVATE_MARKERS + r")\b")
_REFERENCE_CODE = re.compile(
    r"\b(?:authentication|verification|verificacion|autenticacion) (?:code|codigo|(?:is |es )?\d\w*)\b"
    r"|\bcodigo (?:de )?(?:verificacion|autenticacion)\b")
_REFERENCE_VALUE = re.compile(
    r"\b(?:authentication|verification|verificaci[oó]n|autenticaci[oó]n)\b"
    r"[\s\"\'()\[\]{}]*(?:[:=]|\bis\b|\bes\b)[\s\"\'()\[\]{}]*(?=[\w-]*\d)[\w-]+\b", re.I)


def _assigned_reference_value(text):
    # Preserve the authored text; normalize only the screening projection.
    # Unicode quote and bracket categories also cover non-Latin wrappers.
    if not text.isascii():
        text = "".join("'" if unicodedata.category(c) in ("Pi","Pf","Ps","Pe") else c
                       for c in unicodedata.normalize("NFKC", text))
    return bool(_REFERENCE_VALUE.search(text))


def _words(text):
    return " ".join(client_terms._words(text))


def confidential(text):
    return bool(_PRIVATE.search(_words(text)))


REFERENCE = re.compile(r"\b(Work|Project) #([1-9][0-9]{0,14})\b", re.I)


_TECHNICAL = re.compile(
    r"\b(?:tokens?[ -]+(?:metadata|standards?|supply|transfers?|balances?|holders?)|"
    r"(?:asset|block|transaction|contract|signature|proof)[ -]+verification)\b", re.I)


def technical_topic(text):
    subjects = _TECHNICAL.findall(text)
    return subjects[0] if len(subjects) == 1 else None


def reference_confidential(text, *, published=False):
    """Screen a reference; only an already published source may use the narrower screen."""
    if published and (_REFERENCE_CODE.search(_words(text)) or _assigned_reference_value(text)):
        return True
    def screened(value):
        return bool((_PUBLISHED_PRIVATE if published else _PRIVATE).search(_words(value)))
    if not screened(text):
        # Preserve the old technical-reference value screen even when a
        # published process description no longer needs disambiguation.
        return (published and confidential(text) and
                bool(_LABEL_PRIVATE.search(unicodedata.normalize("NFKC", _TECHNICAL.sub("subject", text)))))
    # An unqualified token, a verification code, a credential assignment or
    # any other private material in the same record still excludes the record.
    rest, count = _TECHNICAL.subn("subject", text)
    return (not count or screened(rest)
            or bool(_LABEL_PRIVATE.search(unicodedata.normalize("NFKC", rest)))
            or bool(re.search(r"\b(?:api|auth|access|refresh|session|bearer|login|reset|one[ -]time)[ _-]+tokens?\b"
                              r"|\bverification\b[\s:=-]*(?:is\s+)?\d", text, re.I)))


MEMBER_ID = re.compile(r"[a-z0-9_-]{1,100}")
_THREAD = rf"(?:pair:{MEMBER_ID.pattern}:{MEMBER_ID.pattern}|group:[1-9][0-9]{{0,18}})"
_TASK = r"task:(?:peer|project):[1-9][0-9]{0,18}"


_KEY = re.compile(r"(peer|project|work|case):([1-9]\d{0,18})", re.ASCII)
_LIMIT = 2**63 - 1


def task_key(key):
    match = isinstance(key, str) and _KEY.fullmatch(key)
    if not match or int(match[2]) > _LIMIT:
        raise ValueError("Choose a Studio task.")
    return match[1], int(match[2])


MAIL_PAGE = 12


def mail_text(value, limit, *, optional=False):
    text = clean(value, limit, "message", optional=optional)
    if "join1_" in text:
        raise ValueError("Keep invitations out of mail.")
    return text



def reply_evidence(message):
    """A card is an optional effect offer, not a revision of the ordinary reply."""
    return {k:v for k,v in message.items() if k not in ("reply_card","observation")}


def reply_current(message, messages):
    original=reply_evidence(message)
    return any(isinstance(current,dict) and reply_evidence(current)==original for current in messages)


def automatic_reply(message):
    return message["can_reply"] and not message.get("manual_only") and not message.get("reply_deferred")


def _direct_cursor(messages):
    """A second, group-only read is valid for this exact set of direct requests."""
    from .agent_store import digest
    return digest([m["source"] for m in messages if automatic_reply(m)])


def _group_prefix(messages, selected):
    """Bind the selected post and earlier group quotes, including optional cards."""
    from .agent_store import digest
    return digest([[reply_evidence(m), m.get("reply_card")]
                   for m in messages[:messages.index(selected) + 1]])
