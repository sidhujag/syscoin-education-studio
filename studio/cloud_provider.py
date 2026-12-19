"""One hosted organization turn. No CLI, shared key pool, redirects or retries."""

from copy import deepcopy
from enum import Enum
from http.client import HTTPSConnection, HTTPException
import re

from . import client_provider, cloud_sponsor, cloud_understand, model as contract
from .client_provider import (
    QUOTA_CODES, _AUTH, _CAPACITY, _CONFIG, _DECLINED, _INVALID, _KEY, _LARGE, _LIMIT,
    _NETWORK, _QUOTA, _RATE, _REPLY, _SERVICE, _SIZE, _STOP, _TIMEOUT, _USAGE,
    _delay, _json, _unique, matches_reply,
)
from .model import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, StepError


WITHOUT_LOOKUP = object()
WITHOUT_INFER = object()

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


def _reply(status, headers, body, schema, limit, *, lookup=False, skills=(), continuation=None, more=False, recording=None, infer=False, plain=False, routes=(), wire=None, accounts=False):
    def parse_output(output,usage):
        if recording:
            output=recording.receive(output)
        original = output
        if skills:
            from .cloud_skill_tools import SkillCalls, parse
            output = parse(output,skills,_unique,continuation=continuation,allow=lookup or more)
            if isinstance(output,SkillCalls):
                return None,output
        message=client_provider._message(output)
        if lookup and message["type"] == "function_call":
            from .cloud_tools import Search
            if usage is None:
                raise StepError(_USAGE, uncertain=True)
            if infer and message.get("name")=="infer":
                from .cloud_infer import Inference
                return None,Inference.parse(message,output,_unique,original,routes)
            search = Search.parse(message,output,_unique)
            return None,Search(search.query,search.call_id,original)
        return message,None

    def normalize(result):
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

    return client_provider._reply(status,headers,body,schema,limit,accounts=accounts,plain=plain,
            max_bytes=cloud_understand.LIMIT if recording else MAX_RESPONSE_BYTES,
            parse=parse_output,normalize=normalize)


class Provider(client_provider.Provider):
    def __init__(self, load_key, *, for_sector=None, observe=None, block=None, compact_history=True):
        super().__init__(load_key,observe=observe,block=block)
        self._for_sector = for_sector
        self._member = None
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

    def _credential(self):
        if self._member is not None and self._for_sector is not None:
            return cloud_sponsor.credential(self._member,self._for_sector)
        return super()._credential()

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
        def prepare(decision):
            nonlocal body,lookup,infer,skills,more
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
            return body

        def decode(status,headers,raw):
            return _reply(status,headers,raw,schema,output_tokens,
                    wire=payload.get("text",{}).get("format",{}).get("schema"),
                    lookup=lookup,recording=recording,skills=skills,continuation=continuation,more=more,
                    infer=infer,plain=plain,routes=routes,accounts=accounts)

        return super()._send(payload,body,schema,output_tokens,timeout,before_send,accounts=accounts,
                on_throttle=on_throttle,prepare=prepare,decode=decode,recording=recording,
                transport=HTTPSConnection,max_bytes=cloud_understand.LIMIT if recording else MAX_RESPONSE_BYTES)
