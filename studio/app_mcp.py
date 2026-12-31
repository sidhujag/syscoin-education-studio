"""One approved read on a fresh MCP connection. The host owns grants and receipts."""
import asyncio
import base64
from contextlib import AsyncExitStack, contextmanager
import hashlib
import json
import os
import re
from urllib.parse import urlsplit

from . import app_mcp_wire, client_json


_VIEW_MIME = "text/html;profile=mcp-app"
_VIEW_BYTES = 512 * 1024


class Rejected(ValueError):
    """The contract or provider explicitly refused the request."""


class ResultUnavailable(Rejected):
    """The provider reported completion, but its result cannot be returned."""


class ConfigError(Rejected):
    """Safe installation diagnostic. Only static labels and numeric positions."""


def view_map(server):
    """Pin each view to one tool and one immutable, local-to-MCP resource."""
    entries = server.get("views", {})
    if not isinstance(entries, dict):
        raise ConfigError("server.views must be an object keyed by tool name.")
    approved, pins = {}, {}
    for index, (name, entry) in enumerate(entries.items()):
        field = f"server.views[{index}]"
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name)
                or not isinstance(entry, dict) or set(entry) != {"uri", "sha256"}):
            raise ConfigError(f"{field} needs a tool name, uri and sha256.")
        uri, digest = entry["uri"], entry["sha256"]
        if (not isinstance(uri, str) or len(uri) > 1024
                or not re.fullmatch(r"ui://[A-Za-z0-9_.~-]+(?:/[A-Za-z0-9_.~-]+)*", uri)
                or any(part in (".", "..") for part in uri[5:].split("/"))):
            raise ConfigError(f"{field}.uri needs a fixed ui:// resource.")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ConfigError(f"{field}.sha256 needs 64 lowercase hexadecimal digits.")
        if pins.setdefault(uri, digest) != digest:
            raise ConfigError(f"{field}.sha256 must match the other pin for this resource.")
        approved[name] = dict(uri=uri, sha256=digest)
    return approved


def endpoint(server, *, preflight=False):
    """Validate one transport without connecting. HTTPS has no local command."""
    view_map(server)
    fields = server.keys() - {"resources", "views"}
    if fields == {"command"}:
        command = server["command"]
        if not isinstance(command, list) or not command or not all(isinstance(s, str) for s in command):
            raise ConfigError("server.command must be a nonempty list of strings.")
        if preflight and (not command[0].strip() or any("\0" in arg for arg in command)):
            raise ConfigError("server.command needs a usable executable and arguments.")
        return command
    if "url" not in fields or fields - {"url", "token_env"}:
        raise ConfigError("server needs one transport, command or url with optional token_env.")
    # urlsplit silently strips tabs and newlines, but the HTTP transport
    # receives the original value. Validate the same URL at both boundaries.
    raw = server["url"]
    if not isinstance(raw, str) or not raw.isprintable() or any(c.isspace() for c in raw):
        raise ConfigError("server.url needs a valid HTTPS URL.")
    try:
        url = urlsplit(raw)
        if preflight:
            _ = url.port
    except (TypeError, ValueError, AttributeError):
        if not preflight:
            raise
        raise ConfigError("server.url needs a valid HTTPS URL.") from None
    if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
        raise ConfigError("server.url needs an HTTPS endpoint without user information or a fragment.")
    if preflight and "token_env" in server:
        key = server["token_env"]
        if not isinstance(key, str) or not key.strip() or "=" in key or "\0" in key:
            raise ConfigError("server.token_env needs an environment variable name.")


def resource_map(server):
    """Only the installation can map a public operation to a fixed MCP identifier."""
    entries = server.get("resources", {})
    if not isinstance(entries, dict):
        raise Rejected("Configure resource names and fixed URIs.")
    approved = {}
    for alias, uri in entries.items():
        if (not isinstance(alias, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", alias)
                or not isinstance(uri, str) or len(uri) > 1024 or not uri.isprintable()
                or re.search(r"[\s{}*?#\\]", uri) or uri in approved):
            raise Rejected("Choose unique fixed resource URIs.")
        parts = urlsplit(uri)
        if (not parts.scheme or parts.scheme in ("ui", "data", "javascript")
                or not (parts.netloc or parts.path) or parts.username is not None):
            raise Rejected("Choose a resource URI without credentials.")
        approved[uri] = "resource:" + alias
    return approved


def _encode(value):
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise Rejected("Expected a JSON value.") from None


class _Provider:
    """Ephemeral transport state. Keep credentials and raw SDK errors out of receipts."""

    credential = None
    refused = False

    def __init__(self):
        self.numbers = app_mcp_wire.Numbers()

    async def _status(self, response):
        # Suppress redirect targets (logged by the SDK) and prevent a 3xx
        # body from being mistaken for a successful JSON or event stream.
        if response.is_redirect:
            response.headers.pop("location", None)
            response.headers.pop("content-type", None)
        # The SDK maps a bare HTTP refusal and an ambiguous 5xx to the
        # same INTERNAL_ERROR. Keep the actual disposition for this POST.
        if response.request.method == "POST":
            self.refused = response.status_code in (400, 401, 403, 404, 405, 413, 415, 422, 429)

    @contextmanager
    def exchange(self, *, admitted=False):
        try:
            yield
        except Exception as exc:
            if admitted and self.numbers.invalid and not self.refused:
                # A poisoned exchange cannot establish whether the original call failed.
                raise RuntimeError("The app did not confirm a result.") from None
            if isinstance(exc, Rejected):
                raise
            if self.refused or self.numbers.invalid:
                raise Rejected("The app refused the request.") from None
            raise RuntimeError("The app did not confirm a result.") from None

    def public(self, value):
        if self.numbers.invalid:
            raise Rejected(self.numbers.invalid)
        if self.credential and _encode(self.credential)[1:-1] in _encode(value):
            raise Rejected("The app returned private connection details.")
        return value

    async def connect(self, stack, server):
        # Only the operator's installation config reaches this function. Never
        # splice an argument into the command, environment, URL or credentials.
        from mcp import Client

        if command := endpoint(server):
            errlog = stack.enter_context(open(os.devnull, "w"))
            transport = app_mcp_wire.stdio(command, errlog, self.numbers)
        else:
            import httpx2
            from mcp.client.streamable_http import streamable_http_client

            headers = {}
            if "token_env" in server:
                token = os.environ.get(server["token_env"])
                if not token or not token.isascii() or not token.isprintable():
                    raise Rejected("Check the app credential.")
                self.credential = token
                headers["Authorization"] = "Bearer " + token
            # The SDK follows same-origin redirects up to max_redirects even
            # with follow_redirects=False. A redirect must not replay a POST.
            http = await stack.enter_async_context(httpx2.AsyncClient(
                headers=headers, trust_env=False, max_redirects=0, timeout=10,
                event_hooks={"response": [self._status]}))
            transport = streamable_http_client(server["url"], http_client=app_mcp_wire.HTTP(http, self.numbers))
        extensions = None
        if server.get("views"):
            from mcp.client import advertise

            extensions = [advertise("io.modelcontextprotocol/ui", {"mimeTypes": [_VIEW_MIME]})]
        return await stack.enter_async_context(Client(transport, cache=None, extensions=extensions,
                                                      read_timeout_seconds=10))


def _visible(entry):
    ui = (entry.meta or {}).get("ui")
    if isinstance(ui, dict) and "visibility" in ui:
        return isinstance(ui["visibility"], list) and "model" in ui["visibility"]
    return True


def _describe(tool):
    hints = tool.annotations
    if (hints and (hints.destructive_hint or hints.read_only_hint is False)) or not _visible(tool):
        return None
    if not tool.name or tool.input_schema.get("type") != "object":
        raise Rejected("Invalid app operation.")
    item = {"name": tool.name, "title": tool.title or (hints and hints.title) or tool.name,
            "description": tool.description or "", "inputSchema": tool.input_schema}
    if tool.output_schema is not None:
        item["outputSchema"] = tool.output_schema
    item["version"] = hashlib.sha256(_encode(item)).hexdigest()
    return item


async def _pages(listing):
    cursors = set()
    cursor = None
    while True:
        page = await listing(cursor=cursor)
        yield page
        cursor = page.next_cursor
        if cursor is None:
            return
        if cursor in cursors:
            raise Rejected("The app repeated a page.")
        cursors.add(cursor)


def _linked(tool, pin):
    meta = tool.meta or {}
    ui = meta.get("ui")
    return (isinstance(ui, dict) and ui.get("resourceUri") == pin["uri"]
            and ui.get("visibility", ["model", "app"]) in (["model"], ["app", "model"], ["model", "app"])
            and meta.get("ui/resourceUri", pin["uri"]) == pin["uri"])


async def _tools(client, approved, views, *, reading=False):
    tools, names = [], set()
    async for page in _pages(client.list_tools):
        for tool in page.tools:
            if approved and tool.name.startswith("resource:"):
                continue
            if tool.name in names:
                raise Rejected("App operation names must be unique.")
            names.add(tool.name)
            item = _describe(tool)
            if not item:
                continue
            # The version identifies the operation. The optional UI binding
            # is independent and checked again on each read and form call.
            pin = views.get(tool.name)
            if pin and _linked(tool, pin):
                if "app" in tool.meta["ui"].get("visibility", ["model", "app"]):
                    item["interactive"] = True
            elif reading:
                continue
            tools.append(item)
    return tools


def _mime(value):
    return value.split(";", 1)[0].strip().lower() if value is not None else None


async def _resources(client, approved, reads):
    items, seen = [], set()
    async for page in _pages(client.list_resources):
        for entry in page.resources:
            name = approved.get(entry.uri)
            if not name:
                continue
            if name in seen:
                raise Rejected("The app repeated a resource.")
            seen.add(name)
            mime = _mime(entry.mime_type)
            if mime not in (None, "text/plain", "application/json") or not _visible(entry):
                continue
            # Only public labels leave the adapter. Do not pass provider icons,
            # links, annotations, private metadata or the transport URI through.
            title = (entry.title or entry.name or name).replace(entry.uri, name)
            item = dict(name=name, title=title,
                        description=(entry.description or "").replace(entry.uri, name),
                        inputSchema={"type": "object", "additionalProperties": False})
            reads[name] = entry.uri, mime
            item["version"] = hashlib.sha256(_encode([item, reads[name]])).hexdigest()
            items.append(item)
    return items


def _numeric(value):
    """Match decimal JSON steps exactly without changing the wire value."""
    if isinstance(value, float):
        from fractions import Fraction
        exact = Fraction(str(value))
        return exact.numerator if exact.denominator == 1 else exact
    if isinstance(value, dict):
        return {key: _numeric(v) for key, v in value.items()}
    if isinstance(value, list):
        return [_numeric(v) for v in value]
    return value


@contextmanager
def _contract(message, *, rejection=Rejected):
    from jsonschema.exceptions import SchemaError, ValidationError
    from referencing.exceptions import Unresolvable

    try:
        yield
    except (ValidationError, SchemaError, Unresolvable, RecursionError, TypeError, ValueError, ArithmeticError):
        raise rejection(message) from None


def _validate(item, arguments):
    from jsonschema.validators import Draft202012Validator, validator_for
    from referencing import Registry

    def compile_schema(schema):
        validator = validator_for(schema, default=Draft202012Validator)
        validator.check_schema(schema)
        # Local definitions only. Never retrieve an external schema.
        return validator(_numeric(schema), registry=Registry())

    if not isinstance(arguments, dict):
        raise Rejected("Supply a JSON object.")
    with _contract("Check the app contract and inputs."):
        compile_schema(item["inputSchema"]).validate(_numeric(arguments))
        if "outputSchema" in item:
            return compile_schema(item["outputSchema"])


async def _read(client, uri, advertised, title):
    from mcp import types

    # Client.read_resource can repeat the request to resolve input challenges.
    result = await client.session.read_resource(uri, allow_input_required=True)
    if not isinstance(result, types.ReadResourceResult) or result.result_type != "complete":
        raise Rejected("The app did not complete the resource read.")
    # The provider confirmed the read. Only the returned body is in question.
    if len(result.contents) != 1:
        raise ResultUnavailable("Expected a single resource.")
    part, = result.contents
    if not isinstance(part, types.TextResourceContents) or part.uri != uri:
        raise ResultUnavailable("Expected the requested text resource.")
    mime = _mime(part.mime_type) if part.mime_type is not None else advertised
    if (advertised and advertised != mime) or mime not in (None, "text/plain", "application/json"):
        raise ResultUnavailable("The resource type changed.")
    if len(part.text.encode()) > 32 * 1024:
        raise ResultUnavailable("The app result is too large.")
    data, summary = None, part.text
    if mime == "application/json":
        try:
            data = json.loads(part.text, object_pairs_hook=client_json.unique, parse_float=client_json.number)
        except (ValueError, RecursionError):
            raise ResultUnavailable("Expected JSON resource content.") from None
        if isinstance(data, (dict, list)) and data:
            summary = title
    return {"summary": summary, "data": data}


async def _call(client, item, arguments, resource, output):
    from mcp import types
    from mcp.shared.exceptions import MCPError

    name = item["name"]
    try:
        if resource:
            return await _read(client, *resource, item["title"])
        # One tools/call. No header mismatch retries or input challenges.
        # The same checked decimal contract applies to input and output,
        # avoiding the SDK's second, binary float multipleOf evaluation.
        from pydantic import TypeAdapter
        request = types.CallToolRequest(params=types.CallToolRequestParams(name=name, arguments=arguments))
        result = await client.session.send_request(
            request, TypeAdapter(types.CallToolResult | types.InputRequiredResult))
    except MCPError as exc:
        if exc.code in (types.INVALID_PARAMS, types.METHOD_NOT_FOUND, types.HEADER_MISMATCH,
                        types.MISSING_REQUIRED_CLIENT_CAPABILITY, types.URL_ELICITATION_REQUIRED):
            raise Rejected("The app refused the request.") from None
        raise
    if not isinstance(result, types.CallToolResult) or result.is_error:
        raise Rejected("The app could not complete this request.")
    text = "\n".join(part.text for part in result.content if isinstance(part, types.TextContent)).strip()
    data = result.structured_content
    if output is not None:
        with _contract("The result did not match the app contract.", rejection=ResultUnavailable):
            if "structured_content" not in result.model_fields_set:
                raise ValueError
            output.validate(_numeric(data))
    # MCP permits any JSON value. The SDK uses None for both absent and explicit null.
    if not text and data is None:
        if "structured_content" not in result.model_fields_set:
            raise ResultUnavailable("The app returned no supported content.")
        text = "The app returned JSON null."
    return {"summary": text or "This result has no text preview.", "data": data}


async def _view(client, pin):
    from mcp import types
    from pydantic import TypeAdapter

    # A single SDK request, with no input challenge retries. Preserve the wire
    # keys because the SDK's text/blob union silently drops a second payload.
    request = types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri=pin["uri"]))
    result = await client.session.send_request(request, TypeAdapter(dict))
    parts = result.get("contents")
    if (result.get("resultType", "complete") != "complete" or not isinstance(parts, list)
            or len(parts) != 1 or not isinstance(parts[0], dict)):
        raise Rejected("Expected one completed app view.")
    part, = parts
    value = part.get("text", part.get("blob"))
    if (part.get("uri") != pin["uri"] or part.get("mimeType") != _VIEW_MIME or not isinstance(value, str)
            or ("text" in part and "blob" in part)):
        raise Rejected("Expected the approved app view.")
    ui = (part.get("_meta") or {}).get("ui", {})
    if (not isinstance(ui, dict) or ui.get("domain") or ui.get("permissions")
            or not isinstance(ui.get("csp", {}), dict) or any(ui.get("csp", {}).values())):
        raise Rejected("Use a self-contained app view.")
    try:
        if len(value) > 4 * ((_VIEW_BYTES + 2) // 3):
            raise ValueError
        body = value.encode() if "text" in part else base64.b64decode(value, validate=True)
        if len(body) > _VIEW_BYTES or hashlib.sha256(body).hexdigest() != pin["sha256"]:
            raise ValueError
        html = body.decode()
        if not html.strip() or "\0" in html:
            raise ValueError
    except ValueError:
        raise Rejected("The app view does not match the approved HTML.") from None
    return html


async def _run(server, request=None, *, reading=False, form=False):
    approved = resource_map(server)
    views = view_map(server)
    if reading or form:
        if not isinstance(request[0], str) or request[0] not in views:
            raise Rejected("This operation has no approved app view.")
    async with asyncio.timeout(20):
        stack = AsyncExitStack()
        provider = _Provider()
        try:
            with provider.exchange():
                client = await provider.connect(stack, server)
                caps, tools, reads = client.server_capabilities, [], {}
                resource = bool(approved) and request is not None and request[0].startswith("resource:")
                if (reading or form) and caps.resources is None:
                    raise Rejected("The app has no view resources.")
                if caps.tools is not None and not resource:
                    tools = await _tools(client, approved, views if caps.resources is not None else {},
                                         reading=reading)
                if approved and caps.resources is not None and (request is None or resource):
                    tools.extend(await _resources(client, approved, reads))
                provider.public(tools)
            if request is None:
                return tools
            name, version, arguments, before_call = request
            item = next((t for t in tools if t["name"] == name and t["version"] == version), None)
            if not item or (form and not item.get("interactive")):
                raise Rejected("The app operation changed. Choose it again.")
            output = None if reading else _validate(item, arguments)
            if before_call() is False:
                raise Rejected("App access changed.")
            with provider.exchange(admitted=not reading):
                if reading:
                    return provider.public(await _view(client, views[name]))
                value = await _call(client, item, arguments, reads.get(name), output)
                try:
                    value = provider.public(value)
                    if len(_encode(value)) > 32 * 1024:
                        raise Rejected("The app result is too large.")
                except Rejected as exc:
                    raise ResultUnavailable(str(exc)) from None
                return value
        finally:
            # Keep authorization exceptions distinct from SDK task-group errors.
            await stack.aclose()


def discovery(server: dict) -> list[dict]:
    return asyncio.run(_run(server))


def read_view(server, name, version, *, before_read, form=False) -> str:
    """Read reviewed HTML for an authorized result, never call its tool."""
    return asyncio.run(_run(server, (name, version, None, before_read), reading=True, form=form))


def invoke(server, name, version, arguments, *, before_call, from_view=False) -> dict:
    """Pin a snapshot of the inputs through validation, authorization and send."""
    snapshot = json.loads(_encode(arguments))
    if snapshot != arguments:
        raise Rejected("Supply JSON arguments.")
    return asyncio.run(_run(server, (name, version, snapshot, before_call), form=from_view))
