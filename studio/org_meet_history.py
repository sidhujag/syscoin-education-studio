"""Filters shared by private dialogue and call history."""
import re

from . import org_meet_memory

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

def _safe(text):
    if not isinstance(text, str) or len(text) > 1400 or _PRIVATE.search(text):
        return False
    # A direct mention in an everyone message is part of the original wording.
    check = re.sub(r"^\s*@(?=\w+\b)", "", text)
    return bool(org_meet_memory.safe_body(check))

_CURRENT = re.compile(
    r"\b(?:(?:this|current|ongoing|live|active|esta|actual) (?:google )?"
    r"(?:call|meet|meeting|standup|conversation|llamada|reunion|conversacion)"
    r"|(?:llamada|reunion|conversacion) (?:actual|en curso|en vivo)"
    r"|(?:call|meeting|meet) (?:right now|we re in|we are in|in progress))\b")
