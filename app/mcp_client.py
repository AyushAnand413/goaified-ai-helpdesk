import asyncio
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import tracing
from app.contracts import LeaveSnapshot
from app.database import reader_credentials


async def call_leave(arguments: dict, employee: str):
    user, password = reader_credentials(employee)
    env = {
        key: os.environ[key]
        for key in ("PGHOST", "PGPORT", "PGDATABASE")
        if key in os.environ
    }
    env.update(DESK_READER=user, DESK_READER_PASSWORD=password)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.leave_server"], env=env
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            # Cold Python startup on Windows is separate from the tool's read budget.
            async with asyncio.timeout(15):
                await session.initialize()
            with tracing.span("get_my_leave") as run:
                async with asyncio.timeout(5):
                    result = await session.call_tool("get_my_leave", arguments)
                if run and (result.isError or not result.structuredContent):
                    run["error"] = "tool_error"
                return result


async def get_my_leave(employee: str) -> LeaveSnapshot:
    result = await call_leave({}, employee)
    if result.isError or not result.structuredContent:
        raise RuntimeError("Leave unavailable")
    return LeaveSnapshot.model_validate(result.structuredContent)
