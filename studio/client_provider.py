"""One direct OpenAI Responses request. No Studio process, account selection or automatic retries."""
from contextlib import closing, nullcontext
from http.client import HTTPSConnection, HTTPException
import json
import math
import re

from . import model as contract
from .client_dialogue import clean
from .model import MAX_RESPONSE_BYTES, StepError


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
_CAPACITY = "Unable to save the provider cooldown. Check worker status before continuing."
QUOTA_CODES = frozenset(("insufficient_quota","billing_hard_limit_reached","credit_balance_exhausted",
                         "project_spend_limit_exceeded","organization_spend_limit_exceeded",
                         "api_key_spend_limit_exceeded","organization_usage_limit_exceeded"))


class Usage(tuple):
    """Keep the two-token-count interface shared with the desktop runner."""
    def __new__(cls, counts, details, *, cost_micros=None):
        value = super().__new__(cls, counts)
        def read(key):
            number = details.get(key)
            return number if type(number) is int and 0<=number<=counts[0] else None
        # An adapter can report a final USD amount. Tokens alone are
        # insufficient to infer pricing, including on a local route.
        value.cost_micros = cost_micros if type(cost_micros) is int and 0<=cost_micros<=2**53-1 else None
        value.cached = read("cached_tokens")
        value.written = read("cache_write_tokens")
        return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _delay(headers):
    """Parse only published request/token windows with no capacity left."""
    values = {str(k).lower():str(v).strip() for k,v in (headers or {}).items()}
    delay = contract.retry_after(values) or 0
    for name in ("requests","tokens","project-tokens","project-requests"):
        if values.get("x-ratelimit-remaining-"+name) != "0":
            continue
        reset = values.get("x-ratelimit-reset-"+name,"")[:64]
        if re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?(?:ms|[hmsd]))+", reset):
            scale = {"d":86400,"h":3600,"m":60,"s":1,"ms":0.001}
            seconds = sum(float(n)*scale[unit] for n,unit in
                          re.findall(r"([0-9]+(?:\.[0-9]+)?)(ms|[hmsd])",reset))
            delay = max(delay,seconds,1)
        elif not delay:
            delay = 60
    return min(86400,math.ceil(delay))


def matches_reply(result, schema):
    """The optional future preference has its own validator at commit."""
    if (type(result) is dict and "next_inference" in result
            and "next_inference" in schema.get("properties", {})
            and "next_inference" not in schema.get("required", ())):
        # Keep the original proposal intact. Replacing it with null in the
        # actual reply would consume a pending one-turn preference on rejection.
        result = dict(result, next_inference=None)
    return contract._matches(result, schema)


def commentary(item):
    """Only a complete text update may precede an answer or a tool."""
    return (item["type"]=="message" and item.get("phase")=="commentary"
            and item.get("role")=="assistant" and item.get("status")=="completed"
            and isinstance(item.get("content"),list) and bool(item["content"])
            and all(isinstance(piece,dict) and piece.get("type")=="output_text"
                    and isinstance(piece.get("text"),str) for piece in item["content"]))


def _message(output):
    message, = [item for item in output if item["type"] != "reasoning" and not commentary(item)]
    if message is not output[-1]:
        raise ValueError
    return message


def _reply(status, headers, body, schema, limit, *, accounts=False, plain=False, parse=None, normalize=None,
           max_bytes=MAX_RESPONSE_BYTES):
    if len(body) > max_bytes:
        raise StepError(_LARGE, uncertain=True)
    try:
        response = json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        response = None
    if not isinstance(response, dict):
        response = {}
    if accounts and status in (429, 503):
        from .agent_model_pool import check_openai
        check_openai(status, headers, response)
    usage = contract._usage(response.get("usage"))
    if usage:
        details=response["usage"].get("input_tokens_details")
        usage = Usage(usage,details if isinstance(details,dict) else {},
                      cost_micros=response["usage"].get("cost_micros"))
    error = response.get("error")
    if status != 200 or error is not None or response.get("status") == "failed":
        code = error.get("code") if isinstance(error, dict) else None
        if status in (401, 403):
            raise StepError(_AUTH, usage=usage, fatal=True)
        if isinstance(code, str) and code in QUOTA_CODES:
            raise StepError(_QUOTA, usage=usage, fatal=True)
        if status == 429 or code == "rate_limit_exceeded":
            raise StepError(_RATE, usage=usage, wait=_delay(headers) or 60, retryable=True)
        # An intermediary may time out after the upstream request succeeded.
        raise StepError(_INVALID if 400 <= status < 500 else _SERVICE, usage=usage,
                        uncertain=status in (202,408) or status>=500)

    details = response.get("incomplete_details")
    if usage and usage[1] > limit:
        raise StepError(_LIMIT, usage=usage)
    if isinstance(details, dict) and details.get("reason") == "max_output_tokens":
        if usage and response.get("status") == "incomplete":
            raise StepError(contract.OUTPUT_LIMIT_REACHED, usage=usage, output_limited=True)
        raise StepError(_LIMIT, usage=usage)
    if response.get("status") != "completed" or details is not None:
        raise StepError(_REPLY, usage=usage, uncertain=response.get("status")!="incomplete")
    try:
        output = response["output"]
        if not isinstance(output, list) or not output or not all(isinstance(item,dict) for item in output):
            raise ValueError
        message,action = parse(output,usage) if parse else (_message(output),None)
        if action is not None:
            if usage is None:
                raise StepError(_USAGE, uncertain=True)
            return action,usage
        if (message["type"] != "message" or message.get("role", "assistant") != "assistant"
                or message.get("phase") not in (None, "final_answer")
                or message.get("status", "completed") != "completed"):
            raise ValueError
        piece, = message["content"]
        if piece["type"] == "refusal":
            raise StepError(_DECLINED, usage=usage, fatal=True)
        if piece["type"] != "output_text" or not isinstance(piece["text"], str):
            raise ValueError
        if plain:
            result=clean(piece["text"],8192)
        else:
            result = json.loads(piece["text"], object_pairs_hook=_unique)
            _json(result).encode("utf-8")  # Reject non-finite numbers and unpaired surrogates.
            if normalize:
                normalize(result)
            if not matches_reply(result, schema):
                raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise StepError(_REPLY, usage=usage, uncertain=usage is None) from None
    if usage is None:
        raise StepError(_USAGE, uncertain=True)
    return result, usage


class Provider:
    """Shared stateless wire client. Extensions can adapt a payload only after authorization."""

    def __init__(self, load_key, *, observe=None, block=None):
        self._load_key = load_key
        self._observe = observe
        self._block = block

    def _credential(self):
        return self._load_key()

    def credential(self):
        try:
            key = self._credential()
        except Exception:
            raise StepError(_KEY, fatal=True, unspent=True) from None
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1000}", key):
            raise StepError(_KEY, fatal=True, unspent=True)
        return key

    def _cooldown(self, delay, usage):
        if self._observe and delay:
            try:
                self._observe(delay)
            except Exception:
                raise StepError(_CAPACITY, usage=usage, wait=delay, fatal=True, uncertain=True) from None

    def _count_input(self,payload,*,before_post):
        """Count the exact authorized generation input; never create a Response."""
        if not callable(before_post):
            raise StepError(_STOP,unspent=True)
        # These fields affect only the generated output/response persistence,
        # and are not accepted by the input_tokens endpoint.
        counted={k:v for k,v in payload.items() if k not in ("store","max_output_tokens")}
        def decode(status,headers,body):
            try:
                value=json.loads(body.decode("utf-8"),object_pairs_hook=_unique)
                n=value["input_tokens"]
                if (status!=200 or value.get("object")!="response.input_tokens"
                        or value.get("error") is not None or type(n) is not int or not 0<n<2**63):
                    raise ValueError
            except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
                raise StepError(_REPLY,unspent=True) from None
            return n,None
        try:
            count,_=self._send(counted,_json(counted).encode(),None,0,90,lambda:True,
                               decode=decode,before_post=before_post,_count_only=True)
        except StepError as exc:
            # Counting itself is free and no paid generation has begun.
            if exc.unspent:
                raise
            raise StepError(str(exc),unspent=True,fatal=exc.fatal,wait=exc.wait) from None
        return count

    def _send(self,payload,body,schema,output_tokens,timeout,before_send,*,plain=False,
              accounts=False,on_throttle=None,prepare=None,decode=None,recording=None,
              transport=None,max_bytes=MAX_RESPONSE_BYTES,before_post=None,_count_only=False):
        if transport is None:
            transport = HTTPSConnection
        key = self.credential()
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        # A fresh direct connection never forwards the key to a redirect or
        # environment proxy. Keep the lease check outside transport error handling.
        try:
            connection = transport("api.openai.com", timeout=timeout)
            connection.set_debuglevel(0)  # Never dump the Authorization header.
        except (HTTPException, OSError, ValueError):
            raise StepError(_NETWORK, unspent=True) from None
        with closing(connection):
            decision=before_send()
            if decision is False:
                raise StepError(_STOP, unspent=True)
            if prepare:
                body=prepare(decision)
            response_headers=None
            incoming=(recording.attach(transport,headers["Authorization"],payload)
                      if recording else nullcontext(body))
            try:
                with incoming as wire:
                    # Explicitly finish the connection before handing over POST
                    # bytes, even for an ordinary single-account grant.
                    from .agent_model_pool import connect
                    connect(connection)
                    if before_post is not None:
                        before_post()
                    try:
                        connection.request("POST", "/v1/responses/input_tokens" if _count_only else "/v1/responses", body=wire, headers=headers)
                        with connection.getresponse() as reply:
                            if accounts:
                                from .agent_model_pool import throttle
                                throttle(reply.status, reply.headers, on_throttle)
                            raw = reply.read(max_bytes + 1)
                            status, response_headers = reply.status, reply.headers
                    except TimeoutError:
                        raise StepError(_TIMEOUT, uncertain=True) from None
                    except (HTTPException, OSError, ValueError):
                        raise StepError(_NETWORK, uncertain=True) from None
                    if decode:
                        result = decode(status,response_headers,raw)
                    else:
                        result = _reply(status,response_headers,raw,schema,output_tokens,
                                        plain=plain,accounts=accounts,max_bytes=max_bytes)
            except StepError as exc:
                if response_headers is None:
                    raise
                if self._block and str(exc) in (_AUTH,_QUOTA):
                    self._block(str(exc))
                delay = exc.wait if str(exc)==_RATE else _delay(response_headers)
                self._cooldown(delay,exc.usage)
                raise
            self._cooldown(_delay(response_headers),result[1])
            return result
