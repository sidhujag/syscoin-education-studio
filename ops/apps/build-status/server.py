"""Read-only MCP example with fixture data. Run as a stdio server."""
from typing import Annotated, Literal

from mcp import types
from mcp.server import MCPServer
from pydantic import BaseModel


class Status(BaseModel):
    build: str
    days: int
    status: str
    checks: int
    release_windows: list[str]


def make_server():
    server = MCPServer("Build status")

    @server.tool(title="Check build status", annotations=types.ToolAnnotations(read_only_hint=True))
    def build_status(build: str, days: Literal[7, 30] = 7) -> Annotated[types.CallToolResult, Status]:
        """Check build 735 and see available release windows over 7 or 30 days."""
        if build != "735":
            raise ValueError("The example includes build 735 only.")
        checks = 24 if days == 7 else 96
        status = Status(build=build, days=days, status="Passed", checks=checks,
                        release_windows=["Tuesday morning", "Thursday afternoon", "Next Monday"])
        summary = f"Build {build} passed all {checks} checks in the last {days} days."
        return types.CallToolResult(content=[types.TextContent(text=summary)],
                                    structured_content=status.model_dump())

    return server


if __name__ == "__main__":
    make_server().run()
