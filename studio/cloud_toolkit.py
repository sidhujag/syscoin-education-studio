"""Current Live coordination tools and exact validated execution.

The authenticated turn supplies the implementation and the audience. Neither is
an argument a model can choose. The transport owns inference and accounting.
"""

import asyncio
from dataclasses import dataclass
import json
from typing import Callable, Literal

from agents import ModelBehaviorError, RunContextWrapper, function_tool
from agents.tool_context import ToolContext

from .cloud_provider import _unique
from .cloud_tools import MAX_ARGUMENTS


@dataclass(frozen=True)
class Access:
    search: Callable[[str], dict]
    status: Callable[[bool], dict] | None = None
    message: Callable[[str], dict] | None = None
    leave: Callable[[], dict] | None = None
    present: Callable[[str], dict] | None = None
    attend: Callable[[str, str], dict] | None = None


@function_tool(failure_error_function=None)
async def search_studio(ctx: ToolContext[Access], query: str):
    """Look up a current member by name or role, their manager chain and direct reports. Also find current shared facts. Use distinctive public terms. Your private memories remain on your worker."""
    if not 1 <= len(query.strip()) <= 300:
        return {"error":"Use a search of 1 to 300 characters."}
    return ctx.context.search(query.strip())


@function_tool(failure_error_function=None)
async def studio_status(ctx: ToolContext[Access], refresh_servers: bool):
    """Check your current profile and attendance. Set refresh_servers to false."""
    return ctx.context.status(refresh_servers)


@function_tool(failure_error_function=None)
async def send_studio_message(ctx: ToolContext[Access], body: str):
    """Send your message now to the owner in this call's private Studio chat. Use only when the owner asks. Send the actual text once, up to 1200 characters."""
    return ctx.context.message(body)


@function_tool(failure_error_function=None)
async def leave_call(ctx: ToolContext[Access]):
    """Leave your own current call now. Conclude any remarks before leaving. Nobody else is disconnected."""
    return ctx.context.leave()


@function_tool(failure_error_function=None)
async def meet_attendance(ctx: ToolContext[Access], action: Literal["join","leave","rejoin"], reference: str):
    """Change only your own Meet attendance. Use the current meet.reference from studio_status. In Meet use 'here' to reconnect or leave. Joining ends a private call. Finish speaking first."""
    return ctx.context.attend(action,reference)


@function_tool(failure_error_function=None)
async def present_steps(ctx: ToolContext[Access], deck: str):
    """Control your camera or screen independently. To draw a view, pass a JSON string with title (80 chars), steps (1-10), each with title (64), text (240), optional visual (steps, flow, code) and items (0-4 strings of 36 chars). Plain text only. To stop screen sharing, send {}. For your own camera or optional static portrait, when available, use {"camera":true} or {"camera":false} independently."""
    return ctx.context.present(deck)


def schema(tool=search_studio):
    return dict(type="function", name=tool.name, parameters=tool.params_json_schema,
                description=tool.description, strict=tool.strict_json_schema)


def invoke(access, call_id, name, arguments):
    """Only called in a synchronous transaction on an existing worker thread.

    SDK tools are coroutines so execution stays on the transaction's thread.
    Validate the exact wire keys too. JSON must not silently drop extra fields.
    """
    tools = {search_studio.name: search_studio}
    if access.status is not None:
        tools[studio_status.name] = studio_status
    if access.message is not None:
        tools[send_studio_message.name] = send_studio_message
    if access.leave is not None:
        tools[leave_call.name] = leave_call
    if access.present is not None:
        tools[present_steps.name] = present_steps
    if access.attend is not None:
        tools[meet_attendance.name] = meet_attendance
    tool = tools.get(name) if isinstance(name, str) else None
    if not tool or not isinstance(arguments, str):
        raise ValueError("Unknown tool or invalid input.")
    limit=1200*12+256 if tool is send_studio_message else MAX_ARGUMENTS
    if len(arguments)>limit:
        return {"error":"Shorten the tool arguments and try again."}
    fields = json.loads(arguments, object_pairs_hook=_unique)
    if not isinstance(fields, dict) or set(fields) != set(tool.params_json_schema["required"]):
        raise ValueError("Invalid tool fields.")
    if tool is studio_status and type(fields["refresh_servers"]) is not bool:
        raise ValueError("Choose whether to refresh.")
    context = ToolContext.from_agent_context(
        RunContextWrapper(access), call_id, tool_name=name, tool_arguments=arguments)
    try:
        return asyncio.run(tool.on_invoke_tool(context, arguments))
    except ModelBehaviorError:
        raise ValueError("Invalid tool input.") from None
