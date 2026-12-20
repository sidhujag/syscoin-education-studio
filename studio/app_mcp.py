"""One approved read on a fresh MCP connection. The host owns grants and receipts."""
import asyncio
from contextlib import AsyncExitStack, contextmanager
import hashlib
import json
import os
from urllib.parse import urlsplit


class Rejected(ValueError):
    """The contract or provider explicitly refused the request."""


def _encode(value):
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise Rejected("Expected a JSON value.") from None


class _Provider:
    """Ephemeral transport state. Keep credentials and raw SDK errors out of receipts."""

    credential = None
    refused = False

    async def _status(self, response):
        # The SDK maps a bare HTTP refusal and an ambiguous 5xx to the
        # same INTERNAL_ERROR. Keep the actual disposition for this POST.
        if response.request.method == "POST":
            self.refused = response.status_code in (400, 401, 403, 404, 405, 413, 415, 422, 429)

    @contextmanager
    def exchange(self):
        try:
            yield
        except Rejected:
            raise
        except Exception:
            if self.refused:
                raise Rejected("The app refused the request.") from None
            raise RuntimeError("The app did not confirm a result.") from None

    def public(self, value):
        if self.credential and _encode(self.credential)[1:-1] in _encode(value):
            raise Rejected("The app returned private connection details.")
        return value

    async def connect(self, stack, server):
        # Only the operator's installation config reaches this function. Never
        # splice an argument into the command, environment, URL or credentials.
        from mcp import Client, StdioServerParameters

        if set(server) == {"command"}:
            from mcp.client.stdio import stdio_client

            command = server["command"]
            if not isinstance(command, list) or not command or not all(isinstance(s, str) for s in command):
                raise Rejected("Invalid app command.")
            params = StdioServerParameters(command=command[0], args=command[1:])
            transport = stdio_client(params, errlog=stack.enter_context(open(os.devnull, "w")))
        elif "url" in server and set(server) <= {"url", "token_env"}:
            import httpx2
            from mcp.client.streamable_http import streamable_http_client

            url = urlsplit(server["url"])
            if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
                raise Rejected("Configure a trusted HTTPS endpoint.")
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
            transport = streamable_http_client(server["url"], http_client=http)
        else:
            raise Rejected("Choose one configured app transport.")
        return await stack.enter_async_context(Client(transport, cache=None, read_timeout_seconds=10))


def _describe(tool):
    hints = tool.annotations
    if hints and (hints.destructive_hint or hints.read_only_hint is False):
        return None
    ui = (tool.meta or {}).get("ui")
    if isinstance(ui, dict) and "visibility" in ui:
        if not isinstance(ui["visibility"], list) or "model" not in ui["visibility"]:
            return None
    if not tool.name or tool.input_schema.get("type") != "object":
        raise Rejected("Invalid app operation.")
    item = {"name": tool.name, "title": tool.title or (hints and hints.title) or tool.name,
            "description": tool.description or "", "inputSchema": tool.input_schema}
    if tool.output_schema is not None:
        item["outputSchema"] = tool.output_schema
    item["version"] = hashlib.sha256(_encode(item)).hexdigest()
    return item


async def _tools(client):
    tools, names, cursors = [], set(), set()
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        for tool in page.tools:
            if tool.name in names:
                raise Rejected("App operation names must be unique.")
            names.add(tool.name)
            item = _describe(tool)
            if item:
                tools.append(item)
        cursor = page.next_cursor
        if cursor is None:
            return tools
        if cursor in cursors:
            raise Rejected("The app repeated a page.")
        cursors.add(cursor)


def _validate(item, arguments):
    from jsonschema.exceptions import SchemaError, ValidationError
    from jsonschema.validators import Draft202012Validator, validator_for
    from referencing import Registry
    from referencing.exceptions import Unresolvable

    if not isinstance(arguments, dict):
        raise Rejected("Supply a JSON object.")
    try:
        for field in ("inputSchema", "outputSchema"):
            if field not in item:
                continue
            schema = item[field]
            validator = validator_for(schema, default=Draft202012Validator)
            validator.check_schema(schema)
            if field == "inputSchema":
                # Resolve local definitions only, never fetch an external schema.
                validator(schema, registry=Registry()).validate(arguments)
    except (ValidationError, SchemaError, Unresolvable, RecursionError, TypeError, ValueError):
        raise Rejected("Check the app contract and inputs.") from None


async def _call(client, name, arguments):
    from mcp import types
    from mcp.shared.exceptions import MCPError

    try:
        # Client.call_tool can re-list and resend on HEADER_MISMATCH. Use
        # the single session request and never follow an input challenge.
        result = await client.session.call_tool(name, arguments, allow_input_required=True)
    except MCPError as exc:
        if exc.code in (types.INVALID_PARAMS, types.METHOD_NOT_FOUND, types.HEADER_MISMATCH,
                        types.MISSING_REQUIRED_CLIENT_CAPABILITY, types.URL_ELICITATION_REQUIRED):
            raise Rejected("The app refused the request.") from None
        raise
    except RuntimeError as exc:
        # SDK 2.3 reports output-schema violations as RuntimeError. An
        # unrelated transport failure must stay unconfirmed.
        if str(exc).startswith(("Invalid structured content returned by tool ", "Invalid schema for tool ",
                                f"Tool {name} has an output schema but did not return structured content")):
            raise Rejected("The result did not match the app contract.") from None
        raise
    if not isinstance(result, types.CallToolResult) or result.is_error:
        raise Rejected("The app could not complete this request.")
    text = "\n".join(part.text for part in result.content if isinstance(part, types.TextContent)).strip()
    data = result.structured_content
    value = {"summary": text or "This result has no text preview.",
             "data": data if isinstance(data, dict) else None}
    if len(_encode(value)) > 32 * 1024:
        raise Rejected("The app result is too large.")
    return value


async def _run(server, request=None):
    async with asyncio.timeout(20):
        stack = AsyncExitStack()
        provider = _Provider()
        try:
            with provider.exchange():
                client = await provider.connect(stack, server)
                tools = provider.public(await _tools(client))
            if request is None:
                return tools
            name, version, arguments, before_call = request
            item = next((t for t in tools if t["name"] == name and t["version"] == version), None)
            if not item:
                raise Rejected("The app operation changed. Choose it again.")
            _validate(item, arguments)
            if before_call() is False:
                raise Rejected("App access changed.")
            with provider.exchange():
                return provider.public(await _call(client, name, arguments))
        finally:
            # Keep authorization exceptions distinct from SDK task-group errors.
            await stack.aclose()


def discovery(server: dict) -> list[dict]:
    return asyncio.run(_run(server))


def invoke(server, name, version, arguments, *, before_call) -> dict:
    """Pin a snapshot of the inputs through validation, authorization and send."""
    snapshot = json.loads(_encode(arguments))
    if snapshot != arguments:
        raise Rejected("Supply JSON arguments.")
    return asyncio.run(_run(server, (name, version, snapshot, before_call)))
