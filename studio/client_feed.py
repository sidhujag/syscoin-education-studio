"""Shared input checks for a personal or organization feed."""
from datetime import datetime
import re

from .client_dialogue import _PHONE
from .client_terms import _words


_STOP = re.compile(
    r"\b(?:unsubscribe|opt[ -]?out|stop|baja|deja de|"
    r"(?:do not|don['’]?t|never|no need to) (?:contact|answer|reply|respond|message|"
    r"send (?:me )?(?:an? |any )?(?:reply|response|answer|message))|"
    r"no (?:more |further )?(?:repl(?:y|ies)|responses?|answers?|messages?)|"
    r"no (?:(?:quiero|queremos|deseo|deseamos) que )?(?:me |nos )?"
    r"(?:respond(?:a[ns]?|[aá]is)|(?:contest|contact)[eé](?:[ns]|is)?|escrib(?:a[ns]?|[aá]is))|"
    r"sin respuestas?|no (?:m[aá]s|(?:quiero|queremos|deseo|deseamos)"
    r"(?: recibir| seguir recibiendo)?(?: m[aá]s)?) "
    r"(?:(?:una|ninguna|sus|tus) )?(?:respuestas?|contestaci[oó]n(?:es)?|mensajes?))\b"
    # An infinitive can also describe a node failing to respond. Match a request.
    r"|(?:^|[.!?:;,¡¿(\[{«“\"‘'…—–]\s*|\b(?:por )?favor(?: de)? )no (?:volver a )?"
    r"(?:responder|contestar|contactar|escribir)(?:me|nos)?\b",re.I)
_PERSONAL = re.compile(r"@|://|\b(?:www\.|[ur]/|[\w.-]+\.[a-z]{2,}\b|0x[0-9a-f]{6,}|[a-z0-9]{24,}|"
                       r"seed|private|recovery|passphrase|password|address|refund|lost|missing|stolen|"
                       r"dm|contact|email|phone|funds|saldo|clave|dirección|dinero|semilla|contraseña|"
                       r"recuper\w*|mnem[oó]nic\w*)\b",re.I)
_SENSITIVE = {"recovery","recover","restore","restauracion","recuperacion","recuperar",
              "mnemonic","seed","semilla"}


def sensitive(body):
    """Keep the explicit recovery/privacy gate independent of search vocabulary."""
    return not _SENSITIVE.isdisjoint(_words(body))


def _sensitive(text,allowed=()):
    if _PERSONAL.search(text) or sensitive(text):
        return True
    # Only a complete quantity already in the chosen reference can look like
    # a long phone number. Do not exempt split numbers or incoming text.
    screened=re.sub(r"(?<![\w+])\d{7,}(?!\w)",lambda m:"#" if m[0] in allowed else m[0],text)
    return bool(_PHONE.search(screened))


def _epoch(value):
    if not isinstance(value, str) or len(value) > 40:
        return 0
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(stamp.timestamp()) if stamp.tzinfo is not None else 0
    except (ValueError, OverflowError, OSError):
        return 0
