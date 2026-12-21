# Parcel planner

Compare a packed box under three illustrative dimensional weight rules. The only tool, `compare_parcels`, returns a text summary and structured results. It never contacts a carrier, books a shipment or looks up prices.

## Run locally

Keep `server.py` and `view.html` together. From that folder, use Python 3.11 or newer and the official MCP SDK.

```sh
python3 -m venv .venv
.venv/bin/python -I -m pip install 'mcp==2.3.0'
```

A stdio client can launch `.venv/bin/python -IB server.py`. The process waits for MCP requests. To try it from the command line, run this client in the same folder.

```sh
.venv/bin/python -IB - <<'PY'
import asyncio, hashlib, sys
from pathlib import Path
from mcp import Client, StdioServerParameters

async def main():
    server = StdioServerParameters(command=sys.executable, args=["-IB", str(Path("server.py").resolve())])
    async with Client(server) as client:
        view, = (await client.read_resource("ui://parcel-planner/compare")).contents
        print(hashlib.sha256(view.text.encode("utf-8")).hexdigest())
        reply = await client.call_tool("compare_parcels", {
            "length_cm": 40, "width_cm": 30, "height_cm": 20, "weight_g": 2500,
        })
        print(reply.content[0].text)
        print(reply.structured_content)

asyncio.run(main())
PY
```

This box bills at 6, 5 or 4 kg. At 5,000 cm³/kg, reducing its volume by 1,500 cm³ reaches 4.5 kg at the same packed weight. Use whole outside dimensions from 1 to 200 cm and a packed weight from 1 to 100,000 g.

## Open the optional view

An MCP Apps host can render the two steps, request the comparison when you select **Compare** and show the result. Pick a divisor to see the volume reduction needed for the next half-kilo step. A smaller box cannot bring the billable weight below the packed weight.

For Studio, use this server block inside a reviewed installation. Replace both paths with absolute paths on the host. Grant `compare_parcels` separately to the intended caller. The view pin grants no tool access.

```json
{
  "server": {
    "command": ["/absolute/path/.venv/bin/python", "-IB", "/absolute/path/server.py"],
    "views": {
      "compare_parcels": {
        "uri": "ui://parcel-planner/compare",
        "sha256": "92e5463a9ffb7297c972601f4cc387f3bb51a292bc1806096b2bef3b4621696f"
      }
    }
  }
}
```

Check the first output line against the pinned hash. If you edit the HTML, review the new bytes before updating the pin and installation revision. Omit `views` to use the ordinary tool without the custom interface.
