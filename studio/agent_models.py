"""Stateless model adapters. No discovery requests, session handles, tools with side effects or retries."""

from base64 import b64encode
from collections import Counter
from hashlib import sha256
from typing import NamedTuple
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
import json
import math
import re
from time import monotonic
from unicodedata import category

from . import model, text_rules


LOCAL = ("local:extractive", "bm25:passages")
EFFORTS = ("low", "medium", "high", "xhigh")
_WORD = re.compile(r"[\w]+(?:[.-]\w+)*", re.UNICODE)
_MARK_CANDIDATE = re.compile(r"[^\w\s\x00-\x7f]")


def _words(line):
    line = text_rules.canonical_casefold(line)
    if line.isascii():
        return _WORD.findall(line)
    # Python's \w excludes combining marks, even when NFC cannot compose
    # them. Keep attached marks in their words without altering punctuation
    # or the exact source spans selected by the existing word pattern.
    masked = None
    for hit in _MARK_CANDIDATE.finditer(line):
        i = hit.start()
        if i and category(hit[0]).startswith("M"):
            previous = masked[i-1] if masked is not None else line[i-1]
            if previous.isalnum() or previous == "_":
                if masked is None:
                    masked = list(line)
                masked[i] = "_"
    if masked is not None:
        return [line[m.start():m.end()] for m in _WORD.finditer("".join(masked))]
    return _WORD.findall(line)


def _rank(route, prompt, effort):
    """A query on line one, material to rank on subsequent lines. Keep evidence verbatim."""
    query, *rest = prompt.strip().splitlines(keepends=True)
    material = "".join(rest).strip() or query
    # A tool's serialized list is one observation. Ranking sentences inside
    # its strings can produce incomplete JSON even when the tool succeeded.
    if material.startswith("[") and material.endswith("]") and "\n" not in material:
        try:
            items = json.loads(material)
        except (ValueError, RecursionError):
            pass
        else:
            if isinstance(items, list) and all(isinstance(item, str) for item in items):
                return material, (len(_words(prompt)), len(_words(material)))
    paragraphs = route == "bm25:passages"
    # Match source_ref's logical lines without rewriting any selected text.
    lines = material.splitlines()
    if not paragraphs:
        lines = [s for line in lines for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)]
    lines = [s.strip() for s in lines if s.strip()]
    vectors = [Counter(_words(s)) for s in lines]
    df = Counter(word for vector in vectors for word in vector)
    n = len(vectors)
    mean = max(1, sum(map(Counter.total, vectors)) / n)
    question = Counter(_words(query))
    if paragraphs:
        # Okapi BM25, k1=1.2, b=0.75. Longer passages get a smaller term-frequency bonus.
        idf = {w: math.log1p((n - df[w] + 0.5)/(df[w] + 0.5)) for w in question if w in df}
        def score(v):
            length = 1.2 * (0.25 + 0.75 * v.total() / mean)
            return sum(idf[w] * 2.2*v[w]/(v[w]+length)
                       for w in v.keys() & question.keys())
    else:
        weights = {w: (1 + math.log((n+1)/(count+1)))**2 for w, count in df.items()}
        # Cosine similarity to the query. The query's norm is constant across sentences.
        def score(v):
            return (sum(count * question[w] * weights[w] for w, count in v.items()) /
                    math.sqrt(sum(count**2 * weights[w] for w, count in v.items()) or 1))
    scores = [score(v) for v in vectors]
    ranked = sorted(range(n), key=scores.__getitem__, reverse=True)
    keep = [i for i in ranked if scores[i]] or ranked
    # Offer an actual breadth choice without inventing chain-of-thought tokens.
    selected = sorted(keep[:{"low": 1, "medium": 2, "high": 4}[effort]])
    text = "\n".join(lines[i] for i in selected)
    return text, (len(_words(prompt)), len(_words(text)))


def capabilities(route):
    """Capabilities implemented here, narrowed further by the owner's explicit grant."""
    if not isinstance(route, str):
        raise ValueError("Specify provider:model.")
    provider, _, name = route.partition(":")
    if not model._MODEL_NAME.fullmatch(name):
        raise ValueError("Specify provider:model.")
    from .agent_semantic import ROUTES as embedding_routes
    if route in embedding_routes:
        return dict(route=route,provider=provider,model=name,efforts=["low"],
                    modalities=["embedding"],external=True,structured=False,tools=[],delegate=False)
    if route in LOCAL:
        efforts = EFFORTS[:3]
    elif provider == "llama":
        efforts = ("low",)
    elif provider == "openai":
        efforts = EFFORTS
    elif provider == "anthropic":
        from .client_anthropic import _MODELS
        efforts = _MODELS.get(name)
    else:
        efforts = None
    if not efforts:
        raise ValueError("No compatible model adapter.")
    return dict(route=route, provider=provider, model=name, efforts=list(efforts),
                modalities=["text"], external=route not in LOCAL, structured=route not in LOCAL,
                tools=[] if route in LOCAL else ["propose_tool"], delegate=route not in LOCAL)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _issue(reason, counts=None):
    raise model.StepError(reason, usage=model._usage(counts), uncertain=not model._usage(counts))



class _Validation(tuple):
    """Rejected names with the input call order for a second validation."""
    def __new__(cls,names,attempts):
        result=super().__new__(cls,names)
        result.attempts=attempts
        return result


class NativeTurn(NamedTuple):
    text: str
    call: dict | tuple | None = None
    rejected: tuple[str, ...] = ()  # Never expose rejected arguments.

    @property
    def attempts(self):
        return self.rejected.attempts if isinstance(self.rejected,_Validation) else ()


# These actual actor-local functions are independently optional. They never
# authorize a second external/tool effect, and must be offered for this turn.
REPEATABLE=frozenset(("schedule_reminder","cancel_reminder"))
_LOCAL_RESULT_FUNCTIONS=REPEATABLE.union(("write_notepad","local_file"))
_OPTIONAL_LOCAL_FUNCTIONS=_LOCAL_RESULT_FUNCTIONS.union(("remember_reflection","manage_observations"))


def _parallel_functions(functions):
    return any(t["name"] in _OPTIONAL_LOCAL_FUNCTIONS for t in functions)


def native_turn(text, call, functions, *, rejected=()):
    """Normalize completed native calls; never execute or infer an operation from prose."""
    from .client_provider import _unique
    if not isinstance(text,str) or (not text.strip() and not call and not rejected) or len(text.encode())>64000:
        raise ValueError("Empty or oversized model turn.")
    calls=[] if call is None else list(call) if isinstance(call,(list,tuple)) else [call]
    offered={tool["name"]:tool["parameters"] for tool in functions}
    from .agent_store import digest
    if not isinstance(rejected,tuple) or any(not isinstance(name,str) or name not in offered
            or name not in _OPTIONAL_LOCAL_FUNCTIONS for name in rejected):
        raise ValueError("Invalid rejected function.")
    names=list(rejected);ids=[]
    for call in calls:
        if not isinstance(call,dict) or set(call)!={"id","name","arguments"}:
            raise ValueError("Invalid function call.")
        if not isinstance(call["id"],str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",call["id"]):
            raise ValueError("Invalid function call identity.")
        if not isinstance(call["name"],str) or call["name"] not in offered:
            raise ValueError("Function not offered.")
        ids.append(call["id"]);names.append(call["name"])
    if (len(set(ids))!=len(ids) or any(n>1 and name not in REPEATABLE for name,n in Counter(names).items())
            or sum(name not in _OPTIONAL_LOCAL_FUNCTIONS for name in names)>1):
        raise ValueError("Only offered repeatable calls may share a name. Use distinct call IDs.")
    if isinstance(rejected,_Validation):
        attempts=rejected.attempts
        if Counter(n for n,_ in attempts)!=Counter(n for n in names if n in _LOCAL_RESULT_FUNCTIONS):
            raise ValueError("Changed local request list.")
    else:
        if len(set(rejected))!=len(rejected):
            raise ValueError("Invalid rejected function.")
        attempts=tuple((c["name"],digest(c["id"])) for c in calls if c["name"] in _LOCAL_RESULT_FUNCTIONS)
    valid=[];rejected=list(rejected)
    for call in calls:
        args=call["arguments"]
        try:
            if isinstance(args,str):
                args=json.loads(args,object_pairs_hook=_unique)
            if not model._matches(args,offered[call["name"]]):
                raise ValueError("Invalid function arguments.")
            json.dumps(args,ensure_ascii=False,allow_nan=False).encode("utf-8")
        except (KeyError,TypeError,ValueError,RecursionError):
            if call["name"] in _OPTIONAL_LOCAL_FUNCTIONS:
                rejected.append(call["name"])
                continue  # Preserve independent calls and prose.
            raise
        valid.append(dict(call,arguments=args))
    if not valid and not text.strip() and _LOCAL_RESULT_FUNCTIONS.isdisjoint(rejected):
        raise ValueError("No usable model turn.")
    result=valid[0] if len(valid)==1 else tuple(valid) if valid else None
    # Adapters exclude provider-typed reasoning before normalizing this
    # authored text and these explicit calls. Literal markup is just data.
    _json([text,result]).encode("utf-8")
    return NativeTurn(text,result,_Validation(rejected,attempts))


def _wire_schema(schema):
    """Strict Responses objects name every field. Keep local validation sparse."""
    if "anyOf" in schema:
        return dict(schema,anyOf=[_wire_schema(branch) for branch in schema["anyOf"]])
    if schema.get("type")=="array" and "items" in schema:
        return dict(schema,items=_wire_schema(schema["items"]))
    if schema.get("type")!="object":
        return schema
    fields={k:_wire_schema(v) for k,v in schema.get("properties",{}).items()}
    return dict(schema,properties=fields,required=list(fields),additionalProperties=False)


def strict_functions(functions):
    return [dict(f,parameters=_wire_schema(f["parameters"])) if f.get("strict") else f
            for f in functions]


def _openai_native(output, functions):
    from .client_provider import commentary
    text=[];calls=[]
    for item in output:
        kind=item["type"]
        if kind=="reasoning" or commentary(item):
            continue
        if kind=="function_call":
            if item.get("status","completed")!="completed" or item.get("caller") not in (None,{"type":"direct"}) or item.get("namespace"):
                raise ValueError
            calls.append(dict(id=item["call_id"],name=item["name"],arguments=item["arguments"]))
        elif (kind=="message" and item.get("role")=="assistant" and item.get("status","completed")=="completed"
              and item.get("phase") in (None,"final_answer") and not text):
            for part in item["content"]:
                if part["type"]!="output_text" or not isinstance(part["text"],str):
                    raise ValueError
                text.append(part["text"])
        else:
            raise ValueError
    return native_turn("".join(text),calls or None,functions)


def _generated_native(doc, provider, functions):
    if provider=="anthropic":
        if doc.get("type")!="message" or doc.get("role")!="assistant" or doc.get("stop_details") is not None:
            raise ValueError
        calls=[];parts=[]
        for block in doc["content"]:
            if block["type"] in ("thinking","redacted_thinking"):
                continue
            if block["type"]=="tool_use":
                calls.append(dict(id=block["id"],name=block["name"],arguments=block["input"]))
            elif block["type"]=="text" and isinstance(block["text"],str):
                parts.append(block["text"])
            else:
                raise ValueError
        if doc.get("stop_reason")!=("tool_use" if calls else "end_turn"):
            raise ValueError
        return native_turn("".join(parts),calls or None,functions)
    choice,=doc["choices"]
    msg=choice["message"]
    calls=msg.get("tool_calls") or []
    if msg["role"]!="assistant" or msg.get("refusal") or choice["finish_reason"]!=("tool_calls" if calls else "stop"):
        raise ValueError
    parsed=[]
    for item in calls:
        if item["type"]!="function":
            raise ValueError
        parsed.append(dict(id=item["id"],name=item["function"]["name"],arguments=item["function"]["arguments"]))
    return native_turn(msg.get("content") or "",parsed or None,functions)


def generated(*, provider, name, key, port, instructions, prompt, effort, limit, timeout, schema=None, grammar=None,
              accounts=False, on_throttle=None, before_post=None, functions=()):
    """One Messages or llama.cpp request. Both accept the same portable JSON contract."""
    from . import client_provider as errors
    # Studio's full work schema can exceed a provider's compiled grammar limits.
    # Ask for one object, then validate it locally against exactly the offered schema.
    if schema:
        instructions += ("\nReturn only one JSON object matching this schema. Omit no required fields, "
                         "include no markdown or reasoning.\n" + _json(schema))
    headers = {"Content-Type": "application/json"}
    messages = [dict(role="user", content=prompt)]
    data = dict(model=name, messages=messages, max_tokens=limit, stream=False)
    if provider == "anthropic":
        from . import client_anthropic as claude
        if (not key or effort not in claude._MODELS.get(name, ())):
            raise model.StepError(errors._CONFIG, unspent=True)
        headers.update({"anthropic-version": claude._VERSION, "Authorization": "Bearer "+key})
        data.update(output_config=dict(effort=effort))
        if instructions:
            data.update(system=instructions)
        if functions:
            data["tools"]=[dict(name=t["name"],description=t["description"],input_schema=t["parameters"]) for t in functions]
            data["tool_choice"]=dict(type="auto",disable_parallel_tool_use=not _parallel_functions(functions))
        path = claude._PATH
    elif provider == "llama" and effort == "low" and not key and type(port) is int and 1 <= port <= 65535:
        # Request llama.cpp's separate reasoning_content output. This
        # changes presentation only, not the operator model's reasoning effort.
        data["reasoning_format"] = "deepseek"
        if instructions:
            messages.insert(0, dict(role="system", content=instructions))
        if schema:
            data["response_format"] = {"type": "json_object"}
            # Constrain compact decisions, including an optional authored
            # implementation. Keep the large hosted schema in JSON mode.
            properties = schema.get("properties", {})
            authoring = "author" in properties.get("action", {}).get("enum", ())
            if grammar and len(_json(data).encode()) + len(_json(grammar).encode()) + 16 <= model.MAX_REQUEST_BYTES:
                data["response_format"]["schema"] = grammar
            elif (schema.get("type") == "object" and 0 < len(properties) <= 8
                    and (authoring or "reflection" in properties
                         or all(field.get("type") in ("string", "integer", "boolean")
                                         for field in properties.values()))
                    and len(_json(schema).encode()) <= 4096):
                data["response_format"]["schema"] = schema
        if functions:
            data["tools"]=[dict(type="function",function={k:v for k,v in t.items() if k not in ("type","strict")}) for t in functions]
            data["tool_choice"]="auto"
            data["parallel_tool_calls"]=_parallel_functions(functions)
        path = "/v1/chat/completions"
    else:
        raise model.StepError(errors._CONFIG, unspent=True)
    raw = _json(data).encode()
    if len(raw) > model.MAX_REQUEST_BYTES or key and key.encode() in raw:
        raise model.StepError(errors._SIZE, unspent=True)
    deadline = monotonic() + timeout
    # Fixed endpoints. Never follow redirects, environment proxies or model-provided URLs.
    client = (HTTPSConnection(claude._HOST, timeout=timeout) if provider == "anthropic"
              else HTTPConnection("127.0.0.1", port, timeout=timeout))
    with closing(client):
        client.set_debuglevel(0)
        # A connection failure cannot have sent the generation request.
        # Keep errors from request() or the response conservatively unknown.
        from .agent_model_pool import connect
        connect(client)
        if before_post is not None:
            before_post()
        client.request("POST", path, body=raw, headers=headers)
        with client.getresponse() as response:
            status = response.status
            if accounts:
                from .agent_model_pool import throttle
                wait = throttle(status, response.headers, on_throttle)
            raw = response.read(model.MAX_RESPONSE_BYTES+1)
    if len(raw) > model.MAX_RESPONSE_BYTES:
        _issue(errors._LARGE)
    try:
        doc = json.loads(raw.decode(), object_pairs_hook=errors._unique)
        if not isinstance(doc, dict):
            raise ValueError
    except (ValueError, RecursionError):
        _issue(errors._REPLY)
    usage = doc.get("usage")
    if provider == "anthropic":
        counts = claude._usage(usage)
        if accounts and status == 429:
            error = doc.get("error")
            if (isinstance(error, dict) and error.get("type") == "rate_limit_error"
                    and set(doc) <= {"type","error","request_id"} and doc.get("type") == "error"):
                from .agent_model_pool import Refused
                raise Refused("Provider rate limit. Wait before retrying.", delay=wait)
            raise model.StepError(errors._RATE, usage=model._usage(counts), wait=wait,
                                  uncertain=not model._usage(counts))
    else:
        counts = (dict(input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"))
                  if isinstance(usage, dict) else None)
    if status != 200 or doc.get("error") is not None:
        _issue(errors._SERVICE, counts)
    if monotonic() > deadline:
        _issue(errors._TIMEOUT, counts)
    if not model._usage(counts):
        _issue(errors._USAGE)
    if counts["output_tokens"] > limit:
        _issue(errors._LIMIT, counts)
    try:
        if doc.get("model") != name:
            raise ValueError
        # A cutoff ends the whole turn, even if one tool call looks complete.
        if provider == "anthropic":
            limited = (doc.get("type") == "message" and doc.get("role") == "assistant"
                       and doc.get("stop_details") is None and doc.get("stop_reason") == "max_tokens"
                       and isinstance(doc.get("content"), list))
        else:
            choice, = doc["choices"]
            msg = choice["message"]
            limited = (isinstance(msg, dict) and msg.get("role") == "assistant"
                       and not msg.get("refusal") and choice.get("finish_reason") == "length")
        if limited:
            raise model.StepError(model.OUTPUT_LIMIT_REACHED, usage=model._usage(counts), output_limited=True)
        if functions:
            turn=_generated_native(doc,provider,functions)
            if key and key in _json(turn):
                raise ValueError
            return turn,counts
        if provider == "anthropic":
            text = claude._answer(doc, name)
        else:
            choice, = doc["choices"]
            msg = choice["message"]
            if (choice["finish_reason"] != "stop" or msg["role"] != "assistant"
                    or msg.get("tool_calls") or msg.get("refusal")):
                raise ValueError
            text = msg["content"]
        if not isinstance(text, str) or not text.strip() or key and key in text:
            raise ValueError
        text.encode()
    except (KeyError, TypeError, ValueError, RecursionError):
        _issue(errors._REPLY, counts)
    return text, counts


def preview_signature(previews):
    """Bind the current message and exact thumbnails without retaining image bytes."""
    from hashlib import sha256
    from . import client_media
    if (not isinstance(previews, tuple) or not 1 <= len(previews) <= client_media.MAX_FILES
            or any(type(p) is not client_media.Preview or p.withheld
                   or type(p.event) is not int or p.event < 1 or type(p.slot) is not int
                   or not 0 <= p.slot < client_media.MAX_FILES
                   or not isinstance(p.mime,str) or not p.mime.startswith(("image/", "video/"))
                   or not isinstance(p.jpeg,bytes) or not 0 < len(p.jpeg) <= client_media.MAX_PREVIEW
                   for p in previews)
            or len({p.event for p in previews}) != 1 or len({p.slot for p in previews}) != len(previews)):
        raise ValueError("Use the current message's available image and video previews.")
    return [(p.event,p.slot,p.mime,sha256(p.jpeg).hexdigest()) for p in previews]


def visual_signature(visuals):
    from hashlib import sha256
    from . import client_media
    if (not isinstance(visuals,tuple) or not 1<=len(visuals)<=client_media.MAX_FILES
            or any(type(v) is not client_media.PublicVisual
                   or not isinstance(v.source,str) or not re.fullmatch("[a-f0-9]{64}",v.source)
                   or not isinstance(v.jpeg,bytes) or not 0<len(v.jpeg)<=client_media.MAX_PREVIEW
                   or not client_media._valid("image/jpeg",v.jpeg) or not v.jpeg.endswith(b"\xff\xd9") for v in visuals)
            or len({v.source for v in visuals})!=len(visuals)):
        raise ValueError("Review bounded shared visual evidence.")
    return [(v.source,sha256(v.jpeg).hexdigest()) for v in visuals]


class _FileInput(NamedTuple):
    """Exact actor-owned file revision, prepared by an authorized caller."""
    source: str
    digest: str
    content: bytes
    mime: str = "text/plain"


def _file_part(file, key):
    # This is a wire primitive, not a file store, grant or model action.
    # A caller must reserve input and verify the current source before POST.
    if (type(file) is not _FileInput or not isinstance(file.source, str)
            or not re.fullmatch(r"file:[a-f0-9]{64}", file.source)
            or not isinstance(file.digest, str) or not re.fullmatch(r"[a-f0-9]{64}", file.digest)
            or not isinstance(file.mime,str) or type(file.content) is not bytes or not 0 < len(file.content) <= model.MAX_REQUEST_BYTES
            or sha256(file.content).hexdigest() != file.digest
            or key and key.encode() in file.content):
        raise model.StepError("Use one exact permitted text file revision.", unspent=True)
    suffix = {"text/plain":".txt","application/pdf":".pdf"}.get(file.mime)
    if suffix is None:
        raise model.StepError("Use a supported exact file revision.", unspent=True)
    if file.mime == "text/plain":
        try:
            file.content.decode("utf-8")
        except UnicodeError:
            raise model.StepError("Use one exact permitted text file revision.", unspent=True) from None
    return dict(type="input_file", filename="source-"+file.source[5:]+suffix,
                file_data="data:"+file.mime+";base64,"+b64encode(file.content).decode("ascii"))


def _openai_payload(name, prompt, *, effort, key, limit, instructions, schema,
                    functions, previews=(), public_visuals=(), file_input=None):
    payload = dict(model=name, store=False, input=prompt, max_output_tokens=limit,
                   reasoning=dict(effort=effort))
    if file_input is not None:
        payload["input"] = [dict(role="user", content=[
            dict(type="input_text", text=prompt), _file_part(file_input, key)])]
    if previews or public_visuals:
        parts = [dict(type="input_text",text=prompt)]
        for p in previews or public_visuals:
            caption, image = p.content()
            parts.extend((caption,dict(image,detail="low")))
        payload["input"] = [dict(role="user",content=parts)]
    if instructions:
        payload["instructions"] = instructions
    if schema:
        payload["text"] = {"format": dict(type="json_schema", name="next_step", schema=schema, strict=True)}
    if functions:
        payload.update(tools=strict_functions(functions),tool_choice="auto",parallel_tool_calls=_parallel_functions(functions))
    raw = _json(payload).encode()
    if not key or key.encode() in raw or len(raw) > model.MAX_REQUEST_BYTES + 65536 * len(previews):
        raise model.StepError("Check the approved model settings.", unspent=True)
    return payload,raw


class _FileCount(NamedTuple):
    digest: str
    tokens: int


def _count_digest(payload):
    return sha256(_json({k:v for k,v in payload.items()
                        if k not in ("store","max_output_tokens")}).encode()).hexdigest()


def _count_file(route, prompt, *, effort, key, limit, instructions="", schema=None,
                functions=(), file_input, before_post):
    """Free exact input forecast for an explicitly selected, current file."""
    if (not route.startswith("openai:") or not callable(before_post)
            or type(file_input) is not _FileInput or functions and schema is not None):
        raise model.StepError("Use a currently authorized OpenAI file request.",unspent=True)
    from .client_provider import Provider
    payload,_=_openai_payload(route.partition(":")[2],prompt,effort=effort,key=key,limit=limit,
        instructions=instructions,schema=schema,functions=functions,file_input=file_input)
    return _FileCount(_count_digest(payload),
                      Provider(lambda:key)._count_input(payload,before_post=before_post))


def complete(route, prompt, *, effort, key="", port=0, limit=1024, instructions="", schema=None, grammar=None,
             accounts=False, on_throttle=None, previews=(), public_visuals=(), defer_next=False, before_post=None,
             functions=(), _file_input=None, _file_count=None, _embedding_cache=None):
    if _file_input is not None and (not route.startswith("openai:") or previews or public_visuals
                                    or not callable(before_post) or type(_file_count) is not _FileCount):
        raise model.StepError("Use a currently admitted OpenAI file request.", unspent=True)
    from . import agent_semantic
    if route in agent_semantic.ROUTES:
        if (functions or schema or previews or public_visuals or instructions or effort!="low" or _file_input is not None):
            raise model.StepError("Choose the explicit embedding helper.",unspent=True)
        return agent_semantic.openai(route,prompt,key,accounts=accounts,on_throttle=on_throttle,
                                     before_post=before_post,cache=_embedding_cache)
    if _embedding_cache is not None:
        raise model.StepError("Choose the explicit embedding helper.",unspent=True)
    if functions and (schema is not None or route in LOCAL):
        raise model.StepError("Choose an approved native-tool model.",unspent=True)
    if previews:
        if not route.startswith("openai:"):
            raise model.StepError("Choose a provider that supports previews.", unspent=True)
        preview_signature(previews)
    if public_visuals:
        if previews or not route.startswith("openai:"):
            raise model.StepError("Choose a provider that supports visual evidence.", unspent=True)
        visual_signature(public_visuals)
    if route in LOCAL:
        return _rank(route, prompt, effort)
    provider, _, name = route.partition(":")
    if provider == "openai":
        # Same stateless Responses implementation and usage/error validation as Studio.
        from .client_provider import Provider
        payload,raw=_openai_payload(name,prompt,effort=effort,key=key,limit=limit,instructions=instructions,
            schema=schema,functions=functions,previews=previews,public_visuals=public_visuals,file_input=_file_input)
        if _file_input is not None and (_file_count.digest!=_count_digest(payload)
                or type(_file_count.tokens) is not int or not 0<_file_count.tokens<2**63):
            raise model.StepError("The selected file input changed after its count.",unspent=True)
        validation = schema
        if schema and (defer_next or "reflection" in schema.get("properties", {})):
            # The caller handles optional personal annotations then validates
            # every remaining field against the original strict action schema.
            validation = dict(type="object", properties={}, required=[])
        decode=None
        if functions:
            from .client_provider import _reply
            def decode(status,headers,body):
                return _reply(status,headers,body,None,limit,accounts=accounts,plain=True,
                    parse=lambda output,usage:(None,_openai_native(output,functions)))
        result, counts = Provider(lambda:key)._send(payload, raw, validation, limit, 90, lambda: True,
                                                    plain=schema is None, accounts=accounts,
                                                    on_throttle=on_throttle, before_post=before_post,
                                                    **({"decode":decode} if decode else {}))
        return (_json(result) if schema else result), counts
    text, counts = generated(provider=provider, name=name, key=key, port=port,
                             instructions=instructions, prompt=prompt, effort=effort, limit=limit,
                             timeout=90, schema=schema, grammar=grammar, accounts=accounts, on_throttle=on_throttle,
                             before_post=before_post,**({"functions":functions} if functions else {}))
    return text, model._usage(counts)
