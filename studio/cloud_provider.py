"""One hosted organization turn. No CLI, shared key pool, redirects or retries."""

from contextlib import closing, nullcontext
from copy import deepcopy
from enum import Enum
from http.client import HTTPSConnection, HTTPException
import json
import math
import re

from . import cloud_sponsor, cloud_understand, model as contract
from .model import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, StepError


WITHOUT_LOOKUP = object()
WITHOUT_INFER = object()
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

class PrivateIssue(Enum):
    """A withheld adapter result. Never use the primary provider's retry signal."""
    RATE = "Private check was rate limited."
    LATE = "Private check arrived after the deadline."
    DECLINED = "Private check was declined."
    LIMIT = "Private check reached the output token limit."
    TIMEOUT = "Private check timed out."
    INVALID = "Private check returned an unusable reply."
    SERVICE = "Private check provider reported a service error."


# The runtime may show these fixed strings. Never include transport exceptions,
# API error bodies, credentials, or model-generated diagnostics.
SAFE_ERRORS = frozenset({cloud_understand.ERROR,_CONFIG, _SIZE, _KEY, _STOP, _AUTH, _QUOTA, _RATE, _INVALID,
                         _SERVICE, _NETWORK, _TIMEOUT, _LARGE, _DECLINED, _LIMIT, _REPLY, _USAGE, _CAPACITY,
                         *(issue.value for issue in PrivateIssue)})


def _strict(spec):
    """Check Studio's schema subset and order message variants on the wire only."""
    if "anyOf" in spec:
        if set(spec) != {"anyOf"} or not spec["anyOf"]:
            raise ValueError
        first = set()
        for branch in spec["anyOf"]:
            _strict(branch)
            # Manager actions can all start with "action". Give each object a
            # distinct leading property. With multiple group decisions both
            # "action" and "group_id" can already be taken by earlier choices.
            props = branch.get("properties")
            if props:
                key = next((k for k in props if k not in first), None)
                if (key is None and set(props)=={"action","group_id"}
                        and props["action"].get("enum")==["leave_group"] and "leave_group_id" not in first):
                    key="leave_group_id"
                    props[key]=props.pop("group_id")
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


def _chat_history(context):
    """Point only repeated older DM text at a complete, visible copy in this same request."""
    messages = context.get("messages")
    actor = context.get("you", {}).get("id") if isinstance(context.get("you"), dict) else None
    if (not actor or not messages
            or any(m.get("sender") != "owner" or m.get("kind") != "message" or m.get("simulated") for m in messages)
            or any(k in context for k in ("group_request", "decision_request", "team_result", "voice_request",
                                          "voice_followup", "huddle", "simulation", "reading_project"))
            or any(room.get("posts") for room in context.get("group_chats", ()))):
        return context

    result = dict(context)

    def point(section, i, field, source):
        if source:
            if result[section] is context[section]:
                result[section] = list(context[section])
            result[section][i] = {**context[section][i], field: {"same_text_as": source}}

    # DM IDs bind dialogue rows. For views without IDs require matching time,
    # direction and literal text, skipping ties. Never build reference chains.
    dialogue = {r["ref"]: r["text"] for r in context.get("private_dialogue", ())
                if r.get("speaker") == "owner" and not r.get("excerpt")}
    sources = {}
    for section, speaker in (("earlier_owner_messages", "owner"), ("direct_history", "you")):
        for i, row in enumerate(context.get(section, ())):
            body = row.get("body")
            # Short text is often cheaper to read than a reference.
            if (not isinstance(body, str) or len(body.encode()) < 96 or not row.get("id") or not row.get("created_at")
                    or (speaker == "owner" and row.get("kind") != "message")
                    or (speaker == "you" and (row.get("sender"), row.get("recipient")) != (actor, "owner"))):
                continue
            source = f"{section}[id={row['id']}].body"
            ref = f"dm:{row['id']}"
            if speaker == "owner" and dialogue.get(ref) == body:
                source = f"private_dialogue[ref={ref}].text"
                point(section, i, "body", source)
            key = speaker, row["created_at"], body
            sources[key] = source if key not in sources else None
    for i, row in enumerate(context.get("earlier_studio", ())):
        if row.get("via") == "Studio":
            point("earlier_studio", i, "text", sources.get((row["sender"], row["at"], row["text"])))
    for i, row in enumerate(context.get("last_moves", ())):
        if (row.get("kind") in ("progress", "blocked", "waiting", "owner", "owner_update")
                and row.get("peer_id") in (None, "owner")):
            point("last_moves", i, "body", sources.get(("you", row["created_at"], row["body"])))
    return result


def _cache_guidance(payload):
    """Mark the reusable guidance only, before the changing conversation and any media."""
    if (payload["text"]["format"]["name"]!="organization_turn" or len(payload["instructions"])<5000
            or not re.fullmatch(r"gpt-6\.[23]-(?:astra|sol)(?:-\d{4}-\d{2}-\d{2})?",payload["model"])):
        return
    items=payload["input"]
    if isinstance(items,str):
        items=[dict(role="user",content=items)]
    marker=dict(type="input_text",text=payload.pop("instructions"),prompt_cache_breakpoint={"mode":"explicit"})
    payload["prompt_cache_options"]={"mode":"explicit"}
    payload["input"]=[dict(role="developer",content=[marker]),*items]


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


def _reply(status, headers, body, schema, limit, *, lookup=False, skills=(), continuation=None, more=False, recording=None, infer=False, plain=False, routes=(), wire=None, accounts=False):
    if len(body) > (cloud_understand.LIMIT if recording else MAX_RESPONSE_BYTES):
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
        from .cloud_usage import Usage
        details=response["usage"].get("input_tokens_details")
        usage = Usage(usage,details if isinstance(details,dict) else {},
                      cost_micros=response["usage"].get("cost_micros"))
    error = response.get("error")
    if status != 200 or error is not None or response.get("status") == "failed":
        code = error.get("code") if isinstance(error, dict) else None
        if status in (401, 403):
            raise StepError(_AUTH, usage=usage, fatal=True)
        if code in QUOTA_CODES:
            raise StepError(_QUOTA, usage=usage, fatal=True)
        if status == 429 or code == "rate_limit_exceeded":
            raise StepError(_RATE, usage=usage, wait=_delay(headers) or 60, retryable=True)
        # An intermediary may time out after the upstream request succeeded.
        raise StepError(_INVALID if 400 <= status < 500 else _SERVICE, usage=usage,
                        uncertain=status in (202,408) or status>=500)

    details = response.get("incomplete_details")
    if (isinstance(details, dict) and details.get("reason") == "max_output_tokens"
            or usage and usage[1] > limit):
        raise StepError(_LIMIT, usage=usage)
    if response.get("status") != "completed" or details is not None:
        raise StepError(_REPLY, usage=usage, uncertain=response.get("status")!="incomplete")
    try:
        output = response["output"]
        if not isinstance(output, list) or not output or not all(isinstance(item,dict) for item in output):
            raise ValueError
        if recording:
            output=recording.receive(output)
        original = output
        if skills:
            from .cloud_skill_tools import SkillCalls, parse
            output = parse(output,skills,_unique,continuation=continuation,allow=lookup or more)
            if isinstance(output,SkillCalls):
                if usage is None:
                    raise StepError(_USAGE, uncertain=True)
                return output,usage
        # Interim assistant updates can precede either a final or a tool.
        # Preserve them in order for the stateless continuation.
        message, = [item for item in output if item["type"] != "reasoning" and not (
            item["type"]=="message" and item.get("phase")=="commentary" and
            item.get("role")=="assistant" and item.get("status")=="completed" and
            isinstance(item.get("content"),list) and item["content"] and
            all(isinstance(piece,dict) and piece.get("type")=="output_text" and
                isinstance(piece.get("text"),str) for piece in item["content"]))]
        if message is not output[-1]:
            raise ValueError
        if lookup and message["type"] == "function_call":
            from .cloud_tools import Search
            if usage is None:
                raise StepError(_USAGE, uncertain=True)
            if infer and message.get("name")=="infer":
                from .cloud_infer import Inference
                return Inference.parse(message,output,_unique,original,routes),usage
            search = Search.parse(message,output,_unique)
            return Search(search.query,search.call_id,original),usage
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
            from .org_store import clean
            result=clean(piece["text"],8192)
        else:
            result = json.loads(piece["text"], object_pairs_hook=_unique)
            _json(result).encode("utf-8")  # Reject non-finite numbers and unpaired surrogates.
            if recording and recording.file_id and recording.file_id in _json(result):
                raise ValueError
            if wire and isinstance(result,dict) and isinstance(result.get("messages"),list):
                # Only undo the wire spelling on the exact offered branch.
                # The original schema and the live membership check still apply.
                options=wire.get("properties",{}).get("messages",{}).get("items",{}).get("anyOf",())
                for message in result["messages"]:
                    if isinstance(message,dict) and "leave_group_id" in message:
                        if (message.get("action")!="leave_group" or "group_id" in message
                                or not any("leave_group_id" in c.get("properties",{})
                                           and contract._matches(message,c) for c in options)):
                            raise ValueError
                        message["group_id"]=message.pop("leave_group_id")
            if not matches_reply(result, schema):
                raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise StepError(_REPLY, usage=usage, uncertain=usage is None) from None
    if usage is None:
        raise StepError(_USAGE, uncertain=True)
    return result, usage


class Provider:
    def __init__(self, load_key, *, for_sector=None, observe=None, block=None, compact_history=True):
        self._load_key = load_key
        self._for_sector = for_sector
        self._member = None
        self._observe = observe
        self._block = block
        self._compact_history = compact_history

    def routed(self, identity, observe, block=None):
        # Never mutate the shared provider. Concurrent members may use one sponsor.
        scoped = Provider(self._load_key, for_sector=self._for_sector, observe=observe, block=block,
                          compact_history=self._compact_history)
        if type(identity) is cloud_sponsor.Member:
            scoped._member = identity
        elif self._for_sector is not None:
            raise StepError(_CONFIG, unspent=True)
        return scoped

    def credential(self):
        try:
            if self._member is not None and self._for_sector is not None:
                key=cloud_sponsor.credential(self._member,self._for_sector)
            else:
                key=self._load_key()  # Standalone adapters may supply their own loader.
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

    def __call__(self, name, model, context, schema, instructions, *, output_tokens, timeout,
                 effort=None, images=(), before_send=None, lookup=False, continuation=None, recording=None, infer=False, routes=()):
        from . import cloud_media
        if (name not in ("organization_turn","engineering_issue") or not callable(before_send)
                or not isinstance(images,(tuple,list)) or len(images)>cloud_media.MAX_PREVIEWS
                or images and (name!="organization_turn" or any(not isinstance(p,cloud_media.Preview)
                      or len(p.jpeg)>cloud_media.MAX_PREVIEW for p in images))
                or not isinstance(model, str) or not contract._MODEL_NAME.fullmatch(model)
                or type(output_tokens) is not int or not 16 <= output_tokens <= 32000
                or type(timeout) not in (int, float) or not 1 <= timeout <= 600
                or effort not in (None, "low", "medium", "high", "xhigh")
                or not isinstance(context, dict) or not isinstance(instructions, str)
                or (infer and (not lookup or context.get("simulation") or context.get("decision_request")))
                or not isinstance(schema, dict) or schema.get("type") != "object" or "anyOf" in schema):
            raise StepError(_CONFIG, unspent=True)
        if recording is not None:
            if (not isinstance(recording,cloud_understand.Recording) or lookup or continuation is not None
                    or name!="organization_turn" or not cloud_understand.supported(model) or model!=recording.model
                    or not any(i.event==recording.event and i.mime==recording.mime and not i.slot for i in images)):
                raise StepError(_CONFIG, unspent=True)
            instructions+=cloud_understand.GUIDANCE
        try:
            spec = deepcopy(schema)
            for field in ("meet_status","meet_request","other_answer","inbox_question"):
                if field in spec["properties"] and field not in spec["required"]:
                    spec["required"].append(field)
            # Strict output requires all keys on the wire. An absent optional
            # choice in a saved reply must not invalidate the completed work.
            if name=="organization_turn":
                # A new optional action still needs a choice in every fresh
                # strict response. Let the offered schema define the list.
                for field in spec["properties"]:
                    if field not in spec["required"]:
                        spec["required"].append(field)
                # Older compute choices omit the optional trial parameters.
                if compute:=spec.get("properties",{}).get("compute"):
                    compute["required"]=list(compute["properties"])
                if task:=spec.get("properties",{}).get("task"):
                    task["required"]=list(task["properties"])
                for option in spec["properties"].get("study",{}).get("anyOf",()):
                    if "collaborators" in option.get("properties",{}):
                        option["required"]=list(option["properties"])
                project=spec.get("properties",{}).get("project",{})
                if "attach_work" in project.get("properties",{}) and "attach_work" not in project["required"]:
                    project["required"].append("attach_work")
                management=spec["properties"].get("management",{})
                if "for_owner" in management.get("properties",{}) and "for_owner" not in management["required"]:
                    management["required"].append("for_owner")
            if name=="organization_turn" and "messages" in spec.get("properties",{}):
                messages=spec["properties"]["messages"]["items"]
                for item in messages.get("anyOf",[messages]):
                    for field in ("needs_reply","check_in","attach_work"):
                        if field in item["properties"] and field not in item["required"]:
                            item["required"].append(field)
            _strict(spec)
            compact = self._compact_history and name == "organization_turn" and recording is None
            user_input = _json(_chat_history(context) if compact else context)
            payload = {"model": model, "store": False, "max_output_tokens": output_tokens,
                       "instructions": instructions, "input": user_input,
                       "text": {"format": {"type": "json_schema", "strict": True,
                                           "name": name, "schema": spec}}}
            if effort:
                payload["reasoning"] = {"effort": effort}
            skills,more = [],False
            if lookup or continuation is not None:
                from . import cloud_toolkit, cloud_skill_tools, cloud_infer
                if name != "organization_turn" or (lookup and continuation is not None):
                    raise ValueError()
                skills = cloud_skill_tools.offered(context,model)
                tools=[cloud_toolkit.schema(),*cloud_skill_tools.tools(skills)]
                if infer or (continuation and isinstance(continuation[0],cloud_infer.Inference)):
                    tools.append(cloud_infer.schema(routes))
                payload.update(tools=tools,parallel_tool_calls=False)
                if skills:
                    payload["instructions"] += ("\nUse studio_skills for checked local calculations. Load tools "
                        "before using them. In a hosted program batch at most four calls together, return JSON "
                        "with values, units and evidence digests, and report failed checks as unknown.")
                if lookup:
                    payload["include"]=["reasoning.encrypted_content"]
                else:
                    call,matches=continuation
                    more = isinstance(call,cloud_skill_tools.SkillCalls) and call.another_batch
                    if more:
                        payload["include"]=["reasoning.encrypted_content"]
                    else:
                        payload["tool_choice"]="none"
                    payload["input"]=call.follow_up(payload["input"],matches)
            _cache_guidance(payload)
            body = _json(payload).encode("utf-8")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise StepError(_CONFIG, unspent=True) from None
        if len(body) > MAX_REQUEST_BYTES:
            raise StepError(_SIZE, unspent=True)
        if images:
            # Enforce the existing text envelope limit separately. A search
            # continuation must preserve the original multimodal user item.
            parts = [{"type":"input_text","text":user_input}]
            for image in images:
                parts.extend(image.content())
            if isinstance(payload["input"],str):
                payload["input"] = [{"role":"user","content":parts}]
            else:
                user=next(item for item in payload["input"] if item.get("role")=="user")
                user["content"]=parts
            body = _json(payload).encode("utf-8")
        return self._send(payload,body,schema,output_tokens,timeout,before_send,lookup=lookup,
                          skills=skills,continuation=continuation,more=more,infer=infer,recording=recording,routes=routes)

    def infer(self, call, *, model, effort, notes, before_send, adapter=None, sector=None):
        """Keep the member's chosen prompt apart from Studio's structured turn."""
        from . import cloud_infer
        if (not isinstance(call,cloud_infer.Inference) or not callable(before_send)
                or not isinstance(model,str) or not contract._MODEL_NAME.fullmatch(model)):
            raise StepError(_CONFIG,unspent=True)
        try:
            payload=call.payload(model,effort,notes)
            body=_json(payload).encode("utf-8")
        except (ValueError,TypeError,RecursionError):
            raise StepError(_CONFIG,unspent=True) from None
        if len(body)>MAX_REQUEST_BYTES:
            raise StepError(_SIZE,unspent=True)
        if call.route and call.route!="openai:"+model:
            from .org_routes import Adapter
            if (not isinstance(adapter,Adapter) or not sector or call.route.startswith("openai:")
                    or self._member is not None and sector!=self._member.sector
                    or call.route.partition(":")[2]!=model):
                raise StepError(_CONFIG,unspent=True)
            return cloud_infer.adapted(adapter,sector,call,model,effort,notes,before_send)
        if adapter is not None:
            raise StepError(_CONFIG,unspent=True)
        return self._send(payload,body,None,cloud_infer.LIMIT,90,before_send,plain=True)

    def _send(self,payload,body,schema,output_tokens,timeout,before_send,*,lookup=False,
              skills=(),continuation=None,more=False,infer=False,plain=False,recording=None, routes=(),accounts=False,
              on_throttle=None):
        key = self.credential()
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        # A fresh direct connection never forwards the key to a redirect or
        # environment proxy. Keep the lease check outside transport error handling.
        try:
            connection = HTTPSConnection("api.openai.com", timeout=timeout)
            connection.set_debuglevel(0)  # Never dump the Authorization header.
        except (HTTPException, OSError, ValueError):
            raise StepError(_NETWORK, unspent=True) from None
        with closing(connection):
            decision=before_send()
            if decision is False:
                raise StepError(_STOP, unspent=True)
            if lookup and decision is WITHOUT_LOOKUP:
                # A sibling took the last spare call while we prepared. The
                # same validated request can still answer in one round trip.
                lookup=False
                infer=False
                skills=[]
                for field in ("tools","parallel_tool_calls","include"):
                    payload.pop(field,None)
                body=_json(payload).encode("utf-8")
            elif infer and decision is WITHOUT_INFER:
                infer=False
                payload["tools"]=[t for t in payload["tools"] if t.get("name")!="infer"]
                body=_json(payload).encode("utf-8")
            elif more and decision is WITHOUT_LOOKUP:
                more=False
                payload.pop("include",None)
                payload["tool_choice"]="none"
                body=_json(payload).encode("utf-8")
            response_headers=None
            incoming=(recording.attach(HTTPSConnection,headers["Authorization"],payload)
                      if recording else nullcontext(body))
            try:
                with incoming as wire:
                    if accounts:
                        from .agent_model_pool import connect
                        connect(connection)
                    try:
                        connection.request("POST", "/v1/responses", body=wire, headers=headers)
                        with connection.getresponse() as reply:
                            if accounts:
                                from .agent_model_pool import throttle
                                throttle(reply.status, reply.headers, on_throttle)
                            cap=cloud_understand.LIMIT if recording else MAX_RESPONSE_BYTES
                            raw = reply.read(cap + 1)
                            status, response_headers = reply.status, reply.headers
                    except TimeoutError:
                        raise StepError(_TIMEOUT, uncertain=True) from None
                    except (HTTPException, OSError, ValueError):
                        raise StepError(_NETWORK, uncertain=True) from None
                    result = _reply(status,response_headers,raw,schema,output_tokens,
                                    wire=payload.get("text",{}).get("format",{}).get("schema"),
                                    lookup=lookup,recording=recording,skills=skills,continuation=continuation,more=more,infer=infer,plain=plain,routes=routes,accounts=accounts)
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
