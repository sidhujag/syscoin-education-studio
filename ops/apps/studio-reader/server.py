"""Explicit, read-only Studio views for a trusted local MCP client over stdio."""
import argparse
import asyncio
from pathlib import Path
import re
from typing import Literal

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import BaseModel, Field

from studio import agent_apps, agent_arrival, agent_store, client_dialogue
from studio.agent import Agent


class Page(BaseModel, extra="forbid", strict=True):
    cursor: int = Field(default=0, ge=0, lt=2**63)


class Catalog(Page):
    query: str = Field(default="", max_length=160)
    filter: Literal["all", "enabled", "pinned", "subscribed"] = "all"


class Receipt(BaseModel, extra="forbid", strict=True):
    app: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{16,80}$")


def _page(page, keys):
    items = []
    for row in page["items"]:
        item = {key: row[key] for key in keys}
        if "summary" in item:
            item["summary"] = client_dialogue.safe_body(item["summary"]) or "Summary unavailable."
        agent_store._check(item)
        if "join1_" in agent_store.encode(item):
            raise ValueError()
        items.append(item)
    return dict(items=items, next=page["next"])


def make_server(apps, *, thread=None, root=0, receipts=False):
    """Bind the signed placement and optional conversation once, before discovery."""
    def catalog(**fields):
        return _page(apps.catalog(**fields), ("id", "revision", "name", "provider", "enabled", "pinned", "subscribed"))

    def shared(cursor):
        page = apps.shared(destination, cursor=cursor)
        return _page(page, ("event", "app", "name", "provider", "author", "mode", "summary"))

    def receipt(app, revision, request_id):
        state = apps.receipt(dict(id=app, revision=revision), request_id)["state"]
        if state not in ("succeeded", "failed", "unconfirmed", "withheld"):
            raise ValueError()
        return dict(state=state)

    reads = {"studio_apps": (Catalog, catalog, "List authorized app metadata. Use next as the next cursor.")}
    if thread == "owner":
        thread = "owner:" + apps.member
    if thread is not None and thread != "owner:" + apps.member and not re.fullmatch(r"group:[1-9]\d{0,17}", thread):
        raise ValueError("Choose the agent's owner conversation or a group.")
    if type(root) is not int or not 0 <= root < 2**63 or root and not (thread or "").startswith("group:"):
        raise ValueError("Use a discussion root only in a group.")
    if thread:
        destination = dict(thread=thread, root=root)
        reads["studio_shared"] = (Page, shared, "List shared app summaries in the operator-selected thread.")
    if receipts:
        reads["studio_receipt"] = (Receipt, receipt, "Check the state of one known private app request.")

    async def tools(context, params):
        return types.ListToolsResult(tools=[
            types.Tool(name=name, description=description, input_schema=model.model_json_schema(),
                       annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False))
            for name, (model, _, description) in reads.items()])

    # The agent shares a monotonic serial across signed calls.
    lock = asyncio.Lock()

    async def call(context, params):
        try:
            model, read, _ = reads[params.name]
            fields = model.model_validate(params.arguments or {}).model_dump()
            async with lock:
                result = await asyncio.to_thread(read, **fields)
            return types.CallToolResult(content=[types.TextContent(text=agent_store.encode(result))],
                                        structured_content=result)
        except agent_apps.RestartSearch:
            return types.CallToolResult(is_error=True, content=[types.TextContent(
                text=agent_apps.RestartSearch.message)])
        except Exception:
            # Do not forward local paths, invalid inputs, provider errors or signed envelopes.
            return types.CallToolResult(is_error=True, content=[types.TextContent(
                text="Read unavailable. Check the selected operation, inputs and current Studio access.")])

    return Server("Studio reader", on_list_tools=tools, on_call_tool=call)


async def serve():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path, help="Absolute path to an existing personal agent file")
    parser.add_argument("--studio", required=True, help="Original Studio HTTPS origin")
    parser.add_argument("--thread", help="Expose shared app summaries for owner or group:N")
    parser.add_argument("--root", type=int, default=0, help="One group discussion root, zero for top-level posts")
    parser.add_argument("--receipts", action="store_true", help="Expose private request status by exact ID")
    args = parser.parse_args()
    try:
        if not args.store.is_absolute():
            raise ValueError()
        apps = agent_apps.Client(Agent(args.store), agent_arrival.https(args.studio))
        server = make_server(apps, thread=args.thread, root=args.root, receipts=args.receipts)
    except Exception:
        parser.error("Check the local agent store, active placement, Studio origin and selected thread.")
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve())
