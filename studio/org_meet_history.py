"""Filters shared by private dialogue and call history."""
import re

from .client_dialogue import _HISTORY_PRIVATE as _PRIVATE, _safe

_CURRENT = re.compile(
    r"\b(?:(?:this|current|ongoing|live|active|esta|actual) (?:google )?"
    r"(?:call|meet|meeting|standup|conversation|llamada|reunion|conversacion)"
    r"|(?:llamada|reunion|conversacion) (?:actual|en curso|en vivo)"
    r"|(?:call|meeting|meet) (?:right now|we re in|we are in|in progress))\b")
