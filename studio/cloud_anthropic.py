"""One-shot Anthropic Messages transport with distinct grants for checks and primary turns."""
from contextlib import closing
from http.client import HTTPSConnection
import hmac
import json
import re
from time import monotonic

from . import cloud_infer, cloud_provider, model as limits, org_growth, org_roster, org_routes, org_store as store


PROVIDER = "anthropic"
_HOST = "api.anthropic.com"
_PATH = "/v1/messages"
_VERSION = "2026-10-21"
_MODELS = {
    "claude-haiku-5-5": org_growth.LEVELS,
    "claude-sonnet-5-5": org_growth.LEVELS,
    "claude-opus-5-5": org_growth.LEVELS,
    "claude-sonnet-4-6": ("low", "medium", "high"),
}
_TIMEOUT = 90


def contract():
    """Public recipe metadata only. No environment reads or information about grants."""
    return dict(provider=PROVIDER, version=_VERSION, method="POST", endpoint=f"https://{_HOST}{_PATH}",
                models={name:list(levels) for name,levels in _MODELS.items()},
                operation="infer", fields=["route","system","input","effort","query"],
                authorization="Deployment credential and a matching per-Start route grant required.",
                tools=False, stream=False, attempts=1,
                limits=dict(system=1000,input=3000,query=300,notes=6,max_tokens=cloud_infer.LIMIT,
                            reply_characters=8192,seconds=_TIMEOUT,
                            request_bytes=limits.MAX_REQUEST_BYTES,response_bytes=limits.MAX_RESPONSE_BYTES),
                request="Select the approved anthropic:<model> route. Supply system, input, effort and query. "
                        "Only an explicit query adds visible note titles and bodies to the user text.",
                wire="Optional system, one user message with text blocks, model, output_config.effort and max_tokens.",
                response="A completed assistant message for the selected model with end_turn. Only text returns.",
                usage="Input includes input_tokens, cache_creation_input_tokens and cache_read_input_tokens. "
                      "Output uses output_tokens. Missing usage holds the turn.",
                docs="https://platform.claude.com/docs/en/api/messages/create")


def _credential(env):
    key=env.get("CLOUD_ANTHROPIC_API_KEY")
    if isinstance(key,str) and re.fullmatch(r"sk-ant-api[0-9]{2}-[A-Za-z0-9_-]{20,1024}",key):
        return key


def _revision(key):
    # A rotation changes the aggregate catalog signature even on a cold worker.
    # Neither a key nor this internal revision is exposed to members.
    return hmac.digest(key.encode("ascii"),("studio-messages-v1/"+_VERSION).encode(),"sha256").hex()


def adapter(routes,env):
    """Resolve only a named deployment key and a supported, explicitly scoped route."""
    allowed={r.model:r for r in routes if r.provider==PROVIDER and r.model in _MODELS
             and not r.member and set(r.efforts)<=set(_MODELS[r.model])}
    if not allowed or not (initial:=_credential(env)):
        return None
    revision=_revision(initial)

    def credential(model,sector):
        route=allowed.get(model)
        if route and sector in (route.sectors or (*org_roster.SECTORS,"studio")):
            key=_credential(env)
            if key and hmac.compare_digest(_revision(key),revision):
                return key

    def infer(*,sector,model,system,input,notes,effort,max_output_tokens,timeout):
        key=credential(model,sector)
        if (not key or effort not in allowed[model].efforts
                or type(max_output_tokens) is not int or not 1<=max_output_tokens<=cloud_infer.LIMIT
                or type(timeout) is not int or not 1<=timeout<=_TIMEOUT):
            raise ValueError("Unavailable private inference route.")
        body=_body(model,system,input,notes,effort,max_output_tokens)
        if len(body)>limits.MAX_REQUEST_BYTES or key.encode() in body:
            raise ValueError("Invalid private inference request.")
        headers={"Content-Type":"application/json","anthropic-version":_VERSION,"Authorization":"Bearer "+key}
        deadline=monotonic()+timeout
        with closing(HTTPSConnection(_HOST,timeout=timeout)) as client:
            client.set_debuglevel(0)
            client.request("POST",_PATH,body=body,headers=headers)
            with client.getresponse() as reply:
                status=reply.status
                raw=reply.read(limits.MAX_RESPONSE_BYTES+1)
        issue=cloud_provider.PrivateIssue
        try:
            doc=(json.loads(raw.decode("utf-8"),object_pairs_hook=cloud_provider._unique)
                 if len(raw)<=limits.MAX_RESPONSE_BYTES else None)
        except (ValueError,RecursionError):
            doc=None
        counts=_usage(doc.get("usage")) if isinstance(doc,dict) else None
        # Keep valid token receipts even for a refusal, truncation or unexpected tool.
        if status==429:
            return issue.RATE,counts
        if status!=200:
            return issue.SERVICE,counts
        if not isinstance(doc,dict):
            return issue.INVALID,counts
        if monotonic()>deadline:
            return issue.LATE,counts
        if (doc.get("model")==model and doc.get("role")=="assistant" and doc.get("type")=="message"):
            if doc.get("stop_reason")=="refusal":
                return issue.DECLINED,counts
            if doc.get("stop_reason")=="max_tokens":
                return issue.LIMIT,counts
        if not counts:
            return None,None
        if counts["output_tokens"]>max_output_tokens:
            return issue.LIMIT,counts
        try:
            text=store.clean(_answer(doc,model),8192)
        except ValueError:
            return issue.INVALID,counts
        return (text if key not in text else issue.INVALID),counts

    def primary(*,sector,model,**packet):
        from .agent_models import generated
        key=credential(model,sector)
        if not key or not allowed[model].primary or packet["effort"] not in allowed[model].efforts:
            raise limits.StepError(cloud_provider._CONFIG,unspent=True)
        return generated(provider=PROVIDER,name=model,key=key,port=0,**packet)

    return org_routes.Adapter(revision,lambda model,sector:bool(credential(model,sector)),infer,primary)


def _body(model,system,prompt,notes,effort,max_tokens):
    parts=[]
    if not isinstance(notes,list) or len(notes)>6:
        raise ValueError("Invalid private context.")
    if notes:
        for note in notes:
            if not isinstance(note,dict) or set(note)!={"title","body"}:
                raise ValueError("Invalid private context.")
            for value in note.values():
                store.clean(value,limits.MAX_REQUEST_BYTES,optional=True)
        parts.append(dict(type="text",text=store.compact(dict(notes=notes))))
    parts.append(dict(type="text",text=store.clean(prompt,3000)))
    data=dict(model=model,max_tokens=max_tokens,stream=False,output_config=dict(effort=effort),
              messages=[dict(role="user",content=parts)])
    if system:=store.clean(system,1000,optional=True):
        data["system"]=system
    return store.compact(data).encode("utf-8")


def _usage(raw):
    if not limits._usage(raw):
        return None
    total=raw["input_tokens"]
    details={}
    for field,local in (("cache_read_input_tokens","cached_tokens"),("cache_creation_input_tokens","cache_write_tokens")):
        if field in raw:
            value=raw[field]
            if type(value) is not int or value<0:
                return None
            total+=value
            details[local]=value
    counts=dict(input_tokens=total,output_tokens=raw["output_tokens"],input_tokens_details=details)
    return counts if limits._usage(counts) else None


def _answer(doc,model):
    if (doc.get("type")!="message" or doc.get("role")!="assistant" or doc.get("model")!=model
            or doc.get("error") is not None or doc.get("stop_details") is not None
            or doc.get("stop_reason")!="end_turn" or not isinstance(doc.get("content"),list)):
        return None
    texts=[]
    for block in doc["content"]:
        if not isinstance(block,dict):
            return None
        if block.get("type") in ("thinking","redacted_thinking"):
            continue
        if block.get("type")!="text" or not isinstance(block.get("text"),str):
            return None
        texts.append(block["text"])
    return "".join(texts)
