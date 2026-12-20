# Build status

This standalone MCP server looks up a synthetic build. It needs Python 3.11 or newer and the official Python MCP SDK. It reads no files or credentials and runs no model.

Copy `server.py` into an empty directory. In that directory, create a fresh environment and install the tested SDK.

```sh
python3 -m venv .venv
.venv/bin/python -I -m pip install 'mcp==2.3.0'
```

For an offline install, add `--no-index --find-links /path/to/wheels` to the install command with the SDK and all dependencies available for your platform.

## Try it over stdio

An ordinary MCP client can start `/absolute/path/.venv/bin/python -I /absolute/path/server.py`. The server waits for protocol messages on standard input. This example starts a fresh server, lists its tools and reads the demo build.

```sh
.venv/bin/python -I - <<'PY'
import asyncio
from pathlib import Path
import sys
from mcp import Client, StdioServerParameters

async def main():
    server = StdioServerParameters(command=sys.executable, args=["-I", str(Path("server.py").resolve())])
    async with Client(server) as client:
        print([tool.name for tool in (await client.list_tools()).tools])
        reply = await client.call_tool("build_status", {"build": "735", "days": 30})
        print(reply.content[0].text)
        print(reply.structured_content)

asyncio.run(main())
PY
```

The 30-day view reports 96 checks. Omit `days` for the 7-day view with 24 checks. Both include three release windows. Selecting a window has no effect on this server.

To embed the same tool in a Streamable HTTP application, use `make_server().streamable_http_app(stateless_http=True, json_response=True)`. The returned ASGI app handles `/mcp` and needs its lifespan enabled. This example supplies no public listener or authentication. Use stdio for the local trial.
