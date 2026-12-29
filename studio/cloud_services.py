"""Deployment-defined OpenAPI connections. No network until an authorized dispatch.

The caller owns durable claims, Stop, budgets and exactly-once dispatch. No
schema, URL, credential name, header or transport setting comes from a recipe.
"""
from contextvars import ContextVar
from functools import partial
from hashlib import sha256
import hmac
from http.client import HTTPSConnection
import ipaddress
import json
import math
import os
import re
import socket
from urllib.parse import urlencode, urlsplit

from .text_rules import CONTROLS, INLINE_SECRET, SECRET


_MAX = 2**53 - 1
_ACTIONS = {"service_read": ("GET",), "service_write": ("POST", "PUT", "PATCH", "DELETE"),
            "service_compute": ("GET", "POST")}
_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")
_SEGMENT = re.compile(r"[a-zA-Z0-9_~-][a-zA-Z0-9_.~-]{0,95}")
_PRIVATE = re.compile(r"(?:^key|auth|authorization|apikey|authkey|accesskey|secretkey|cookie|token|password|"
                      r"secret|credentials?|passwd|bearer|sessionid|webhook|"
                      r"headers?|host|hostname|server|endpoint|proxy|redirect|callback|url|uri)$")
_BAD = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)


def _require(ok):
    if not ok:
        raise ValueError("Check the registered service operation and its arguments.")


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def loads(raw):
    """Decode a service document without accepting duplicate keys or non-JSON numbers."""
    def unique(pairs):
        value = dict(pairs)
        _require(len(value) == len(pairs))
        return value

    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: _require(False))


def _sign(key, purpose, value):
    return hmac.new(key.encode(), b"studio-openapi-v1:" + purpose + b":" + _json(value), sha256).hexdigest()


def _field(name):
    _require(_NAME.fullmatch(name) and not _PRIVATE.search(re.sub("[-_]", "", name.lower())))


def _safe(text, key):
    _require((key is None or key not in text) and
             not any(r.search(text) for r in (CONTROLS, INLINE_SECRET, SECRET)))


def _credential(key, row):
    _require(re.fullmatch(r"[\x21-\x7e]{16,512}", key) and key not in _json(row).decode())


def _scalar(schema, value):
    kind = schema["type"]
    if kind == "string":
        _require(type(value) is str and schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 1024))
    elif kind == "boolean":
        _require(type(value) is bool)
    else:
        _require((type(value) is int or kind == "number" and type(value) is float)
                 and math.isfinite(value) and schema.get("minimum", -_MAX) <= value <= schema.get("maximum", _MAX))
    _require("enum" not in schema or value in schema["enum"])


def _arguments(op, method, path):
    args = {}

    def add(name, where, required, schema):
        _field(name)
        kind = schema["type"]
        _require(name not in args and type(required) is bool and kind in ("integer", "number", "boolean", "string"))
        bounds = {"string": {"minLength", "maxLength"}, "boolean": set()}.get(kind, {"minimum", "maximum"})
        _require(set(schema) <= {"type", "enum", "description"} | bounds)
        if kind == "string":
            low, high = schema.get("minLength", 0), schema.get("maxLength", 1024)
            _require(type(low) is type(high) is int and 0 <= low <= high <= 1024)
        elif bounds:
            low, high = schema.get("minimum", -_MAX), schema.get("maximum", _MAX)
            _require(type(low) in (int, float) and type(high) in (int, float) and -_MAX <= low <= high <= _MAX)
        if "enum" in schema:
            _require(type(schema["enum"]) is list and 0 < len(schema["enum"]) <= 16)
            for item in schema["enum"]:
                _scalar(schema, item)
        args[name] = {**{k: v for k, v in schema.items() if k != "description"}, "in": where, "required": required}

    for p in op.get("parameters", []):
        _require(set(p) <= {"in", "name", "description", "required", "schema"}
                 and p["in"] in ("path", "query") and (p["in"] != "path" or p["required"] is True))
        add(p["name"], p["in"], p.get("required", False), p["schema"])
    placeholders = ["{" + k + "}" for k, s in args.items() if s["in"] == "path"]
    segments = path.split("/")[1:]
    _require(path.startswith("/") and len(path) <= 160 and
             sorted(part for part in segments if not _SEGMENT.fullmatch(part)) == sorted(placeholders))
    if "requestBody" in op:
        body = op["requestBody"]
        _require(method in ("POST", "PATCH", "PUT") and set(body) <= {"required", "description", "content"}
                 and body.get("required") is True and set(body["content"]) == {"application/json"})
        schema = body["content"]["application/json"]["schema"]
        _require(schema["type"] == "object" and set(schema) <= {
            "type", "description", "properties", "required", "additionalProperties"}
            and schema.get("additionalProperties", False) is False)
        required = schema.get("required", [])
        _require(type(required) is list and set(required) <= schema["properties"].keys() and schema["properties"])
        for name, field in schema["properties"].items():
            add(name, "body", name in required, field)
    _require(len(args) <= 16)
    return args


def _profile(row):
    name, spec, allow = row["name"], row["spec"], row["allow"]
    _require(set(row) - {"member"} == {"name", "root", "auth", "spec", "allow"}
             and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name)
             and row["auth"] in ("bearer", "x-api-key") and 0 < len(allow) <= 16)
    root = urlsplit(row["root"])
    _require(root.hostname and row["root"] == "https://" + root.hostname + root.path
             and re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}", root.hostname)
             and not root.hostname.endswith((".local", ".internal", ".localhost", ".localdomain"))
             and len(row["root"]) <= 240 and all(_SEGMENT.fullmatch(s) for s in root.path.split("/")[1:]))
    if "member" in row:
        # A random registration ID, never an address, login or credential. A new
        # account, slot revision or service contract needs a new target approval.
        m = row["member"]
        _require(type(m) is dict and set(m) == {"actor", "slot", "revision", "account"}
                 and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", m["actor"])
                 and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", m["slot"])
                 and type(m["revision"]) is int and 1 <= m["revision"] <= _MAX
                 and re.fullmatch(r"[a-f0-9]{32}", m["account"]))
        key = None
        version = sha256(_json(["studio-member-service-v1", row])).hexdigest()
    else:
        key = os.environ.get("STUDIO_CONNECTION_" + name.upper() + "_KEY", "")
        _credential(key, row)
        version = _sign(key, b"profile", row)
    _require(re.fullmatch(r"3\.[012]\.[0-9]+", spec["openapi"]) and spec["info"]["version"]
             and set(spec) <= {"openapi", "info", "paths"} and len(spec["paths"]) <= 64
             and type(allow) is dict and type(spec["info"]["version"]) is str)
    seen, groups = set(), {}
    for path, methods in spec["paths"].items():
        for verb, op in methods.items():
            _require(verb in ("get", "post", "put", "patch", "delete"))
            ident, method = op["operationId"], verb.upper()
            _require(_NAME.fullmatch(ident) and ident not in seen)
            seen.add(ident)
            if ident not in allow:
                continue
            rule = allow[ident]
            action, fields = rule["action"], rule["fields"]
            max_cost, charge = rule.get("max_micros", 0), rule.get("spent_field")
            _require(set(rule) <= {"action", "fields", "max_micros", "spent_field"}
                     and method in _ACTIONS[action] and type(fields) is list and len(set(fields)) == len(fields) <= 12
                     and type(max_cost) is int and 0 <= max_cost <= _MAX
                     and (action != "service_compute" or max_cost) and (max_cost or not charge))
            for field in fields + ([charge] if charge is not None else []):
                _field(field)
            _require(set(op) <= {"operationId", "description", "summary", "parameters", "requestBody", "responses"}
                     and type(op["responses"]) is dict
                     and any(re.fullmatch(r"2[0-9]{2}", code) for code in op["responses"]))
            groups.setdefault(action, []).append(dict(operation=ident, method=method, path=path,
                arguments=_arguments(op, method, path), fields=fields, max_micros=max_cost))
    _require(set(allow) <= seen)
    entries = {}
    for action, ops in groups.items():
        target = f"{name}:{action}:{version}"
        count = len(ops)
        info = dict(target=target, action=action, version=version, connection=name,
                    label=f"{name} · {action[8:]} · {count} operation{'s' if count != 1 else ''}",
                    minimum_micros=min(op["max_micros"] for op in ops),
                    operations=sorted(ops, key=lambda x: x["operation"]))
        if key is None:
            info["label"] += " · dedicated member only"
        data = _json(info)
        _require(len(data) <= 16384 and (key is not None or m["account"].encode() not in data))
        _safe(data.decode(), key)
        entries[target] = (info, row, key)
    return entries


def _registry():
    try:
        raw = os.environ.get("CLOUD_SERVICE_CONNECTIONS", "[]")
        _require(len(raw.encode()) <= 65536)
        rows = loads(raw)
        _require(type(rows) is list and len({r["name"] for r in rows}) == len(rows) <= 8)
    except _BAD:
        return {}
    entries = {}
    for row in rows:
        try:
            entries.update(_profile(row))
        except _BAD:
            continue  # A bad or disabled connection cannot authorize a partial scope.
    return entries


def _available(db, actor, row):
    if "member" not in row:
        return True
    m = row["member"]
    return (db is not None and m["actor"] == actor and
            db.table_exists("org_private_records") and
            db.execute("""SELECT 1 FROM org_private_records r JOIN org_members a ON a.id=r.actor
                WHERE a.active=1 AND r.actor=%s AND r.slot=%s AND r.revision=%s AND r.kind='credential'""",
                (actor, m["slot"], m["revision"])).fetchone() is not None)


def catalogue(db=None, actor=None):
    return {k: info for k, (info, row, _) in _registry().items()
            if actor is None or _available(db, actor, row)}


def _binding(row):
    service = {k: v for k, v in row.items() if k != "member"}
    return "openapi:" + sha256(_json(service)).hexdigest(), row["member"]["account"]


def member_binding(target):
    """Server-side provisioning only. Bind the credential to the exact adapter and account."""
    _, row, key = _registry().get(target, (None, None, None))
    _require(row and key is None)
    return _binding(row)


def targets(db, now):
    offered = []
    for item, row, key in _registry().values():
        target = {k: item[k] for k in ("action", "target", "label", "minimum_micros")}
        if key is None:
            actor = row["member"]["actor"]
            if not _available(db, actor, row):
                continue
            target["operator"] = actor
        offered.append(target)
    return offered


def describe(target):
    _require(type(target) is str)
    info = catalogue().get(target)
    _require(info)
    return info


def _request(target, operation, arguments):
    info, row, key = _registry().get(target, (None, None, None))
    _require(info and type(operation) is str and type(arguments) is dict)
    op = next((o for o in info["operations"] if operation in (o["operation"], o["method"]+" "+o["path"])), None)
    _require(op and arguments.keys() <= op["arguments"].keys())
    path, query, body = op["path"], {}, {}
    for name, schema in op["arguments"].items():
        if name not in arguments:
            _require(not schema["required"])
            continue
        val = arguments[name]
        _scalar(schema, val)
        text = val if type(val) is str else _json(val).decode()
        _safe(text, key)
        _require("://" not in text and not text.startswith("//"))
        if schema["in"] == "path":
            _require(_SEGMENT.fullmatch(text))
            path = path.replace("{" + name + "}", text)
        elif schema["in"] == "query":
            query[name] = text
        else:
            body[name] = val
    _require(len(_json(arguments)) <= 4096)
    # No templated value may select a sibling endpoint with different permissions.
    actual = path.split("/")
    for sibling, methods in row["spec"]["paths"].items():
        if sibling != op["path"] and op["method"].lower() in methods:
            parts = sibling.split("/")
            _require(len(parts) != len(actual) or
                     any(a != b and "{" not in a for a, b in zip(parts, actual)))
    if query:
        path += "?" + urlencode(sorted(query.items()))
    payload = _json(body) if any(a["in"] == "body" for a in op["arguments"].values()) else None
    plan = dict(target=target, action=info["action"], operation=op["operation"],
                arguments=dict(sorted(arguments.items())), version=info["version"], max_micros=op["max_micros"])
    plan["digest"] = sha256(_json(plan)).hexdigest()
    return plan, row, key, op, path, payload


def prepare(target, operation, arguments, *, db=None, actor=None):
    """Return only the canonical public recipe. Never trust its contents on replay."""
    try:
        plan, row, *_ = _request(target, operation, arguments)
        _require(actor is None or _available(db, actor, row))
        return plan
    except _BAD:
        raise ValueError("Choose a current service operation and valid arguments.") from None


def _checked(plan):
    request = _request(plan["target"], plan["operation"], plan["arguments"])
    _require(_json(plan) == _json(request[0]))
    return request


def verify(plan, result):
    """Verify local evidence under the current contract. Grants are checked separately."""
    try:
        checked, _, key, *_ = _checked(plan)
        return key is not None and _verify(key, checked, result)
    except _BAD:
        return False


def _verify(key, checked, result):
    fields = result.copy()
    signature = fields.pop("receipt")
    return fields["dispatched"] is True and hmac.compare_digest(
        signature, _sign(key, b"receipt", [checked["digest"], fields]))


# Records passes bytes only to a fixed adapter. Its one-shot sender leaves the
# transaction with the exact authorized operation, never a credential accessor.
_pending = ContextVar("studio_service_dispatch", default=None)


def _bound_dispatch(request):
    """One exact leased attempt; authenticate its receipt under the original pin."""
    frozen, _, key, *_ = request
    canonical = _json(frozen)
    receipt = ""

    def send(plan, *, authorized):
        nonlocal request, receipt
        _require(request is not None and _json(plan)==canonical)
        once, request = request, None
        result = _execute(once, authorized)
        receipt = result["receipt"]
        return result

    def check(plan, result):
        # Rotation can withhold a result, never erase a confirmed old charge.
        try:
            return bool(receipt and result.get("receipt")==receipt and _json(plan)==canonical
                        and _verify(key, frozen, result))
        except _BAD:
            return False

    return send, check


def _bind(version, value):
    pending = _pending.get()
    if pending is None:
        return False
    (frozen, row, _, op, path, payload), bound = pending
    if version != frozen["version"] or bound:
        return False
    key = value.decode("ascii")
    _credential(key, row)
    _require(all(key not in v for v in frozen["arguments"].values() if isinstance(v, str)))
    bound.append(_bound_dispatch((frozen,row,key,op,path,payload)))
    return True


def member_adapters():
    """Register once on the workspace Records instance, from trusted profiles only."""
    return {(row["member"]["actor"], *_binding(row)): partial(_bind, info["version"])
            for info, row, key in _registry().values() if key is None}


def dispatcher(db, actor, plan, records):
    """Called only for a current claim, before crossing the dispatch boundary."""
    request = _checked(plan)
    _, row, key, *_ = request
    if key is not None:
        return _bound_dispatch(request)
    m = row["member"]
    _require(records is not None and actor == m["actor"])
    bound = []
    token = _pending.set((request, bound))
    try:
        _require(records.use_credential(db, actor, m["slot"], m["revision"], _binding(row)) is True
                 and len(bound) == 1)
        return bound[0]
    finally:
        _pending.reset(token)


def _public_socket(address, timeout, source):
    """Resolve once. Require all answers public and connect to one numeric peer."""
    choices = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    _require(choices)
    for family, _, _, _, peer in choices:
        ip = ipaddress.ip_address(peer[0])
        _require(family in (socket.AF_INET, socket.AF_INET6) and ip.is_global
                 and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local))
    family, kind, proto, _, peer = choices[0]
    sock = socket.socket(family, kind, proto)
    try:
        sock.settimeout(timeout)
        sock.connect(peer)
        return sock
    except Exception:
        sock.close()
        raise


class _NotSent(Exception):
    pass


def _exchange(row, key, method, path, payload, current):
    root = urlsplit(row["root"])
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if row["auth"] == "bearer":
        headers["Authorization"] = "Bearer " + key
    else:
        headers["X-API-Key"] = key
    conn = HTTPSConnection(root.hostname, 443, timeout=12)
    conn.set_debuglevel(0)
    conn._create_connection = _public_socket
    conn.auto_open = False
    try:
        try:
            conn.connect()
            _require(current())
        except Exception:
            raise _NotSent from None
        conn.request(method, root.path + path, payload, headers)
        with conn.getresponse() as response:
            raw = response.read(65537)
            _require(len(raw) <= 65536 and not response.length)
            return response.status, raw
    finally:
        conn.close()


def _denied():
    return dict(outcome="failed", receipt="", response={}, spent_micros=0,
                reason="Connection, operation or permission unavailable.", dispatched=False)


def execute(plan, *, authorized):
    """Outside DB locks. Rebuild the exact request and never retry or follow redirects."""
    try:
        request = _checked(plan)
        _require(request[2] is not None)
    except _BAD:
        return _denied()
    return _execute(request, authorized)


def _execute(request, authorized):
    frozen, row, key, op, path, payload = request

    def current():
        try:
            return authorized() is True and frozen["target"] in _registry()
        except Exception:
            return False

    if not current():
        return _denied()
    result = dict(outcome="unknown", response={}, spent_micros=None if op["max_micros"] else 0,
                  reason="Service receipt unconfirmed.", dispatched=True)
    try:
        status, raw = _exchange(row, key, op["method"], path, payload, current)
        if 400 <= status < 500 and status != 408:
            result.update(outcome="failed", reason="Service declined the request.")
        _require(len(raw) <= 65536)
        data = loads(raw.decode("utf-8")) if raw else {}
        _require(type(data) is dict)
        cost = row["allow"][op["operation"]].get("spent_field")
        if cost and type(data.get(cost)) is int and 0 <= data[cost] <= _MAX:
            result["spent_micros"] = data[cost]
        declared = row["spec"]["paths"][op["path"]][op["method"].lower()]["responses"]
        _require(200 <= status < 300 and status != 202 and str(status) in declared)
        projection = {name: data[name] for name in op["fields"]}
        for value in projection.values():
            _require(type(value) in (str, bool) or type(value) in (int, float) and -_MAX <= value <= _MAX)
            if isinstance(value, str):
                _safe(value, key)
                if "member" in row:
                    _require(row["member"]["account"] not in value)
        _require(len(_json(projection)) <= 2048)
        result.update(outcome="succeeded", response=projection, reason="")
    except _NotSent:
        return _denied()
    except Exception:
        pass  # Provider diagnostics may contain credentials or private data.
    if not current():
        result.update(response={}, reason="Permission changed. Response withheld.")
    result["receipt"] = _sign(key, b"receipt", [frozen["digest"], result])
    return result
