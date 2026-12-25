"""Check JSON before the MCP SDK rounds numbers or collapses duplicate fields."""
from contextlib import asynccontextmanager
import json

from . import client_json


class Numbers:
    """One connection. Refuse ambiguous or lossy messages before any result is used."""

    invalid = ""

    def _number(self, token):
        try:
            return client_json.number(token)
        except ValueError:
            # Let the SDK settle the request by ID. The caller rejects the
            # entire exchange before using any of the response, including null.
            self.invalid = "The app returned an unsupported number."
            return None

    def _object(self, pairs):
        try:
            return client_json.unique(pairs)
        except ValueError:
            # As with lossy numbers, let the SDK finish correlation, but
            # poison the exchange even when the remaining value validates.
            self.invalid = "The app returned repeated JSON fields."
            return dict(pairs)

    def decode(self, raw):
        return json.loads(raw, object_pairs_hook=self._object,
                          parse_float=self._number, parse_constant=self._number)

    def normalize(self, raw):
        return json.dumps(self.decode(raw), separators=(",", ":"), allow_nan=False)


@asynccontextmanager
async def stdio(command, errlog, numbers):
    """SDK transport over newline JSON. Keep the pinned SDK's process isolation and cleanup."""
    import anyio
    from anyio.streams.buffered import BufferedByteReceiveStream
    from mcp import types
    from mcp.client import stdio as sdk
    from mcp.shared.message import SessionMessage

    class Pipe(anyio.abc.ObjectReceiveStream, anyio.abc.ObjectSendStream):
        async def receive(self):
            try:
                line = await source.receive_until(b"\n", 8 * 1024 * 1024)
            except anyio.IncompleteRead:
                raise anyio.EndOfStream from None
            try:
                return SessionMessage(types.jsonrpc_message_adapter.validate_python(
                    numbers.decode(line), by_name=False))
            except ValueError as exc:
                return exc

        async def send(self, item):
            raw = item.message.model_dump_json(by_alias=True, exclude_unset=True)
            await process.stdin.send((raw + "\n").encode())

        async def aclose(self):
            await process.stdin.aclose()

    process = await sdk._create_platform_compatible_process(
        await sdk._get_executable_command(command[0]), command[1:], sdk.get_default_environment(), errlog)
    try:
        source = BufferedByteReceiveStream(process.stdout)
        stream = Pipe()
        yield stream, stream
    finally:
        with anyio.CancelScope(shield=True):
            await sdk._stop_server_process(process)


class _Response:
    def __init__(self, response, numbers):
        self.response = response
        self.numbers = numbers

    def __getattr__(self, key):
        return getattr(self.response, key)

    async def aread(self):
        raw = await self.response.aread()
        return self.numbers.normalize(raw).encode() if raw else raw

    async def aiter_text(self):
        # Decode complete events, not transport chunks. Preserve priming
        # events, cursor and retry metadata for the SDK's stream handling.
        from httpx2 import EventSource

        async for event in EventSource(self.response):
            data = event.data
            if data and event.event == "message":
                data = self.numbers.normalize(data)
            fields = [f"event: {event.event}", f"id: {event.id}"]
            if event.retry is not None:
                fields.append(f"retry: {event.retry}")
            fields.extend("data: " + line for line in data.split("\n"))
            yield "\n".join(fields) + "\n\n"


class HTTP:
    """Keep HTTP negotiation, delivery and session management in the SDK."""

    def __init__(self, http, numbers):
        self.http = http
        self.numbers = numbers

    def __getattr__(self, key):
        return getattr(self.http, key)

    async def send(self, *args, **kwargs):
        response = await self.http.send(*args, **kwargs)
        return _Response(response, self.numbers) if response.is_success else response
