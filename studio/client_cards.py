"""Pure typed shared-card validation; no authority, storage or provider I/O."""
import json
import re

from .agent_store import encode, identifier, text
from .agent_chat import INTERACTIVE_BODY as BODY

_SAFE_INT = 2**53-1
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_SENSITIVE = re.compile(r"password|passphrase|secret|credential|api[ _-]?key|private[ _-]?key|access[ _-]?token", re.I)

def _scalar(value):
    if type(value) is str:
        if "join1_" in value:
            raise ValueError("Keep invitations out of chat cards.")
        return text(value, 800, empty=True)
    if type(value) is bool or value is None or type(value) is int and abs(value) <= _SAFE_INT:
        return value
    raise ValueError("Choose ordinary text, a whole number, yes/no or null.")

def _display(value, depth=0):
    if depth < 4 and isinstance(value, dict) and len(value) <= 24:
        for key, v in value.items():
            text(key, 80)
            _display(v, depth+1)
    elif depth < 4 and isinstance(value, list) and len(value) <= 24:
        for v in value:
            _display(v, depth+1)
    else:
        _scalar(value)

def _field(schema):
    if not isinstance(schema, dict) or schema.get("type") not in ("string","integer","boolean"):
        raise ValueError("Use a simple text, whole-number or yes/no input.")
    kind = schema["type"]
    limits = {"string":{"maxLength","minLength"},"integer":{"minimum","maximum"},"boolean":set()}[kind]
    if set(schema)-({"type","title","enum"}|limits):
        raise ValueError("Use ordinary scalar fields, not executable, credential or remote inputs.")
    if "title" in schema and _SENSITIVE.search(text(schema["title"],80)):
        raise ValueError("Never request credentials in a chat form.")
    for key in limits.intersection(schema):
        v=schema[key]
        if type(v) is not int or abs(v)>_SAFE_INT or kind=="string" and not 0<=v<=800:
            raise ValueError("Check the field limit.")
    low,high=("minLength","maxLength") if kind=="string" else ("minimum","maximum")
    if limits and schema.get(low,-_SAFE_INT)>schema.get(high,_SAFE_INT):
        raise ValueError("Check the field limits.")
    if "enum" in schema:
        values=schema["enum"]
        if not isinstance(values,list) or not 1<=len(values)<=12:
            raise ValueError("Choose up to twelve options.")
        for v in values:
            _value({k:x for k,x in schema.items() if k!="enum"},v)
        if len({encode(v) for v in values})!=len(values):
            raise ValueError("Options must be distinct.")

def _value(schema, value):
    kind=schema["type"]
    if type(value) is not {"string":str,"integer":int,"boolean":bool}[kind]:
        raise ValueError("Check the field type.")
    _scalar(value)
    if (kind=="string" and not schema.get("minLength",0)<=len(value)<=schema.get("maxLength",800)
        or kind=="integer" and not schema.get("minimum",-_SAFE_INT)<=value<=schema.get("maximum",_SAFE_INT)
        or "enum" in schema and value not in schema["enum"]):
        raise ValueError("Check the field value.")

def descriptor(body, actor, now):
    if (not isinstance(body,dict) or set(body)!={"title","text","data","receiver","expires","actions"}
            or body["receiver"]!=actor or type(body["expires"]) is not int
            or not now<body["expires"]<=now+7*86400 or not isinstance(body["actions"],list)
            or not 0<=len(body["actions"])<=8):
        raise ValueError("Choose an expiring card with up to eight actions and yourself as the private receiver.")
    encoded=encode(body)
    if "join1_" in encoded:
        raise ValueError("Keep invitations out of chat cards.")
    if len(encoded.encode())>8192:
        raise ValueError("Choose a smaller card.")
    text(body["title"],120); text(body["text"],1200,empty=True)
    _display(body["data"])
    seen=set()
    for action in body["actions"]:
        if not isinstance(action,dict) or set(action)!={"id","label","inputSchema"}:
            raise ValueError("Choose a button and its input schema.")
        key=identifier(action["id"])
        if key in seen:
            raise ValueError("Button IDs must be distinct.")
        seen.add(key)
        text(action["label"],80)
        schema=action["inputSchema"]
        if (not isinstance(schema,dict) or set(schema)!={"type","properties","required","additionalProperties"}
                or schema["type"]!="object" or schema["additionalProperties"] is not False
                or not isinstance(schema["properties"],dict) or len(schema["properties"])>4
                or not isinstance(schema["required"],list)
                or not all(type(k) is str and k in schema["properties"] for k in schema["required"])
                or len(set(schema["required"]))!=len(schema["required"])):
            raise ValueError("Choose at most four simple form fields.")
        if schema["properties"] and any(_SENSITIVE.search(label) for label in (body["title"],body["text"],action["label"])):
            raise ValueError("Never request credentials in a chat form.")
        for key,spec in schema["properties"].items():
            if not _FIELD.fullmatch(key) or _SENSITIVE.search(key):
                raise ValueError("Choose non-sensitive field names.")
            _field(spec)
    return body


def read_only(body, actor, now):
    """Reuse the native descriptor for a deliberately authored display-only reply."""
    if not isinstance(body,dict) or set(body)!={"title","text","data"}:
        raise ValueError("Choose a plain read-only card with title, text and data.")
    return descriptor(dict(body,receiver=actor,expires=now+7*86400,actions=[]),actor,now)

def reply_attachment(body, actor, now):
    """Derive routing for an exact owner DM reply; no supplied receiver or expiry."""
    if isinstance(body,dict) and set(body)=={"title","text","data","actions"} and body["actions"]:
        return descriptor(dict(body,receiver=actor,expires=now+7*86400),actor,now)
    return read_only(body,actor,now)


def native_content(fields, *, channel):
    """Convert a strict provider envelope to the same content accepted by the SDK."""
    from .client_provider import _unique
    # Check the envelope before converting names or omitting an empty array.
    # Otherwise an extra SDK field could be silently overwritten or dropped.
    keys = {"title", "text", "data_json"}
    if not channel:
        keys.add("actions")
    if not isinstance(fields, dict) or set(fields) != keys:
        raise ValueError("Choose the offered card fields.")
    # Only display data and user-named form fields have an open set of keys.
    def value(raw):
        if not isinstance(raw,str) or len(raw.encode())>8192:
            raise ValueError("Choose a smaller JSON value.")
        return json.loads(raw,object_pairs_hook=_unique)
    body=dict(fields)
    body["data"]=value(body.pop("data_json"))
    if not channel:
        actions=body.pop("actions")
        if not isinstance(actions, list) or any(not isinstance(a, dict) or
                set(a) != {"id", "label", "input_schema_json"} for a in actions):
            raise ValueError("Choose an array of card actions with the offered fields.")
        if actions:
            body["actions"]=[dict(id=a["id"],label=a["label"],inputSchema=value(a["input_schema_json"]))
                             for a in actions]
    (read_only if channel else reply_attachment)(body,"self",0)
    return body


def display(body):
    """Only immutable authored content, not response routing or permissions."""
    return {k:body[k] for k in ("title","text","data",*(["actions"] if body["actions"] else []))}
