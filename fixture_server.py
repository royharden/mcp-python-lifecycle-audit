"""Fixed synthetic stdio peer; never accepts external commands or data."""

import os
import sys

import anyio
import mcp.types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server


async def serve(scenario: str) -> None:
    """Serve a single diagnostic operation using SDK protocol handling."""
    async def list_tools(ctx: ServerRequestContext, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[types.Tool(name="diagnose", input_schema={"type": "object"})])

    async def diagnose(ctx: ServerRequestContext, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name != "diagnose" or params.arguments:
            raise ValueError("Only the fixed diagnostic is available")
        await ctx.session.report_progress(0, 1, "operation-started")
        if scenario == "disconnect":
            os._exit(23)
        if scenario in ("slow", "exception"):
            # Event-driven deliberate stall; the client deadline ends this call.
            await anyio.Event().wait()
        return types.CallToolResult(content=[], structured_content={"ok": True})

    server = Server("synthetic-lifecycle-fixture", on_call_tool=diagnose, on_list_tools=list_tools)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("success", "slow", "disconnect", "exception"):
        sys.exit(2)
    anyio.run(serve, sys.argv[1])
