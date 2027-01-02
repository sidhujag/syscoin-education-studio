"""Shared request limits, response validation and provider errors."""
from datetime import timezone
from email.utils import parsedate_to_datetime
import math
import re
import time


MAX_RESPONSE_BYTES = 1_000_000

MAX_REQUEST_BYTES = 320_000

# Stateless adapters need to identify these routes before loading file search.
EMBEDDING_ROUTES = {"openai:text-embedding-3-small": 1536, "openai:text-embedding-3-large": 3072}

OUTPUT_LIMIT_REACHED = "The model reached its output limit before finishing."
FULL_OUTPUT_LIMIT_REACHED = "The model reached its full output limit before finishing."


class StepError(Exception):
    def __init__(self, message, *, retryable=False, fatal=False, usage=None, wait=None, unspent=False,
                 uncertain=False, output_limited: bool = False):
        super().__init__(message)
        self.output_limited = output_limited
        self.uncertain = uncertain
        self.wait = wait
        self.unspent = unspent
        self.retryable = retryable
        self.fatal = fatal
        self.usage = usage


_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")

def _usage(report):
    if isinstance(report, dict):
        values = (report.get("input_tokens"), report.get("output_tokens"))
        if all(type(n) is int and 0 <= n < 2**63 for n in values):
            return values

def _matches(value, schema):
    # The studio's strict schemas only use JSON types, enum, anyOf, properties
    # and items. Later stage validators also enforce reference IDs and bounds.
    if "anyOf" in schema:
        return any(_matches(value, part) for part in schema["anyOf"])
    expected = {"object": dict, "array": list, "string": str, "integer": int,
                "boolean": bool, "null": type(None), "number": (int, float)}.get(schema.get("type"))
    if expected is None or type(value) not in (expected if isinstance(expected, tuple) else (expected,)):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if type(value) is dict:
        props = schema.get("properties", {})
        if not set(schema.get("required", ())).issubset(value):
            return False
        if schema.get("additionalProperties") is False and set(value).difference(props):
            return False
        return all(_matches(value[k], v) for k, v in props.items() if k in value)
    if type(value) is list and "items" in schema:
        return all(_matches(item, schema["items"]) for item in value)
    return True


def retry_after(headers):
    """Read an HTTP Retry-After delta in seconds or an HTTP-date."""
    if not headers:
        return None
    text = headers.get("Retry-After")
    if text is None and hasattr(headers, "items"):
        text = next((value for key, value in headers.items() if str(key).lower() == "retry-after"), None)
    if text is None:
        return None
    try:
        seconds = float(str(text).strip())
    except (ValueError, TypeError):
        try:
            date = parsedate_to_datetime(str(text).strip())
            # HTTP-date permits the obsolete asctime form, whose implicit zone is UTC.
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(0.0, date.timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, AttributeError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None
