"""One hosted organization turn. No CLI, shared key pool, redirects or retries."""

from contextlib import closing
from copy import deepcopy
from http.client import HTTPSConnection, HTTPException
import json
import math
import re

from . import codex_runner, keypool
from .swarm import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, StepError


_CONFIG = "Hosted API request settings are invalid."
_SIZE = "Hosted API request exceeded the local size limit."
_KEY = "Hosted API credential is unavailable."
_STOP = "Hosted API turn was cancelled before sending."
_AUTH = "Hosted API rejected the credential."
_QUOTA = "Hosted API quota is exhausted."
_RATE = "Hosted API reported a temporary rate limit."
_INVALID = "Hosted API rejected the model or request settings."
_SERVICE = "Hosted API reported a service error."
_NETWORK = "Hosted API connection or read failed."
_TIMEOUT = "Hosted API timed out before the reply arrived."
_LARGE = "Hosted API response exceeded the local size limit."
_DECLINED = "Hosted API declined this request."
_LIMIT = "Hosted API reached the turn's output limit."
_REPLY = "Hosted API returned an incomplete or invalid structured reply."
_USAGE = "Hosted API did not provide valid token usage."

# The runtime may show these fixed strings. Never include transport exceptions,
# API error bodies, credentials, or model-generated diagnostics.
SAFE_ERRORS = frozenset({_CONFIG, _SIZE, _KEY, _STOP, _AUTH, _QUOTA, _RATE, _INVALID,
                         _SERVICE, _NETWORK, _TIMEOUT, _LARGE, _DECLINED, _LIMIT, _REPLY, _USAGE})


def _strict(spec):
    """Check Studio's schema subset and order message variants on the wire only."""
    if "anyOf" in spec:
        if set(spec) != {"anyOf"} or not spec["anyOf"]:
            raise ValueError
        first = set()
        for branch in spec["anyOf"]:
            _strict(branch)
            # Manager actions can all start with "action". Give each object a
            # distinct leading property without changing its allowed fields.
            props = branch.get("properties")
            if props:
                key = next((k for k in props if k not in first), None)
                if key is None:
                    raise ValueError
                first.add(key)
                branch["properties"] = {key: props[key], **props}
                branch["required"] = list(branch["properties"])
    elif spec["type"] == "object":
        if (spec.get("additionalProperties") is not False
                or set(spec["required"]) != set(spec["properties"])):
            raise ValueError
        for child in spec["properties"].values():
            _strict(child)
    elif spec["type"] == "array":
        _strict(spec["items"])
    elif spec["type"] not in ("string", "integer", "number", "boolean", "null"):
        raise ValueError


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _reply(status, headers, body, schema, limit):
    if len(body) > MAX_RESPONSE_BYTES:
        raise StepError(_LARGE)
    try:
        response = json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        response = None
    if not isinstance(response, dict):
        response = {}
    usage = codex_runner._usage(response.get("usage"))
    error = response.get("error")
    if status != 200 or error is not None or response.get("status") == "failed":
        code = error.get("code") if isinstance(error, dict) else None
        if status in (401, 403):
            raise StepError(_AUTH, usage=usage, fatal=True)
        if code in ("insufficient_quota", "billing_hard_limit_reached"):
            raise StepError(_QUOTA, usage=usage, fatal=True)
        if status == 429 or code == "rate_limit_exceeded":
            delay = keypool.retry_after(headers)
            raise StepError(_RATE, usage=usage, wait=min(86400, math.ceil(delay or 60)), retryable=True)
        raise StepError(_INVALID if 400 <= status < 500 else _SERVICE, usage=usage)

    details = response.get("incomplete_details")
    if (isinstance(details, dict) and details.get("reason") == "max_output_tokens"
            or usage and usage[1] > limit):
        raise StepError(_LIMIT, usage=usage)
    if response.get("status") != "completed" or details is not None:
        raise StepError(_REPLY, usage=usage)
    try:
        output = response["output"]
        if not isinstance(output, list):
            raise ValueError
        message, = [item for item in output if item["type"] != "reasoning"]
        if (message["type"] != "message" or message.get("role", "assistant") != "assistant"
                or message.get("phase") not in (None, "final_answer")
                or message.get("status", "completed") != "completed"):
            raise ValueError
        piece, = message["content"]
        if piece["type"] == "refusal":
            raise StepError(_DECLINED, usage=usage, fatal=True)
        if piece["type"] != "output_text" or not isinstance(piece["text"], str):
            raise ValueError
        result = json.loads(piece["text"], object_pairs_hook=_unique)
        _json(result).encode("utf-8")  # Reject non-finite numbers and unpaired surrogates.
        if not codex_runner._matches(result, schema):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise StepError(_REPLY, usage=usage) from None
    if usage is None:
        raise StepError(_USAGE)
    return result, usage


class Provider:
    def __init__(self, load_key):
        self._load_key = load_key

    def __call__(self, name, model, context, schema, instructions, *, output_tokens, timeout,
                 effort=None, images=(), before_send=None):
        if (name != "organization_turn" or images or not callable(before_send)
                or not isinstance(model, str) or not codex_runner._MODEL_NAME.fullmatch(model)
                or type(output_tokens) is not int or not 16 <= output_tokens <= 32000
                or type(timeout) not in (int, float) or not 1 <= timeout <= 600
                or effort not in (None, "low", "medium", "high", "xhigh")
                or not isinstance(context, dict) or not isinstance(instructions, str)
                or not isinstance(schema, dict) or schema.get("type") != "object" or "anyOf" in schema):
            raise StepError(_CONFIG, unspent=True)
        try:
            spec = deepcopy(schema)
            _strict(spec)
            payload = {"model": model, "store": False, "max_output_tokens": output_tokens,
                       "instructions": instructions, "input": _json(context),
                       "text": {"format": {"type": "json_schema", "strict": True,
                                           "name": name, "schema": spec}}}
            if effort:
                payload["reasoning"] = {"effort": effort}
            body = _json(payload).encode("utf-8")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise StepError(_CONFIG, unspent=True) from None
        if len(body) > MAX_REQUEST_BYTES:
            raise StepError(_SIZE, unspent=True)
        try:
            key = self._load_key()
        except Exception:
            raise StepError(_KEY, fatal=True, unspent=True) from None
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1000}", key):
            raise StepError(_KEY, fatal=True, unspent=True)
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        # A fresh direct connection never forwards the key to a redirect or
        # environment proxy. Keep the lease check outside transport error handling.
        try:
            connection = HTTPSConnection("api.openai.com", timeout=timeout)
            connection.set_debuglevel(0)  # Never dump the Authorization header.
        except (HTTPException, OSError, ValueError):
            raise StepError(_NETWORK, unspent=True) from None
        with closing(connection):
            if before_send() is False:
                raise StepError(_STOP, unspent=True)
            try:
                connection.request("POST", "/v1/responses", body=body, headers=headers)
                with connection.getresponse() as reply:
                    raw = reply.read(MAX_RESPONSE_BYTES + 1)
                    status, response_headers = reply.status, reply.headers
            except TimeoutError:
                raise StepError(_TIMEOUT) from None
            except (HTTPException, OSError, ValueError):
                raise StepError(_NETWORK) from None
        return _reply(status, response_headers, raw, spec, output_tokens)
