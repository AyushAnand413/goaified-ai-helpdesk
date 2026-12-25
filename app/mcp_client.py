import asyncio
import os
import sys
from contextlib import asynccontextmanager
from contextvars import Context

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import tracing
from app.contracts import LeaveSnapshot
from app.database import reader_credentials


@asynccontextmanager
async def leave_session(employee: str):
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
            yield session


async def call_leave(arguments: dict, employee: str):
    async with leave_session(employee) as session:
        with tracing.span("get_my_leave") as run:
            async with asyncio.timeout(5):
                result = await session.call_tool("get_my_leave", arguments)
            if run and (result.isError or not result.structuredContent):
                run["error"] = "tool_error"
            return result


async def get_my_leave(employee: str) -> LeaveSnapshot:
    return snapshot(await call_leave({}, employee))


def snapshot(result) -> LeaveSnapshot:
    if result.isError or not result.structuredContent:
        raise RuntimeError("Leave unavailable")
    return LeaveSnapshot.model_validate(result.structuredContent)


class LeaveSessions:
    """One stdio process per demo role. Never cache a tool response."""

    def __init__(self):
        self.workers = {}
        self.closed = asyncio.Event()

    async def _serve(self, employee, ready):
        # Enter and exit the SDK's AnyIO scopes in the same task.
        try:
            async with leave_session(employee) as session:
                ready.set_result(session)
                await self.closed.wait()
        except Exception:
            # A failed worker is replaced on the next lookup.
            return
        finally:
            if not ready.done():
                ready.set_result(None)

    def prepare(self, employee):
        if self.closed.is_set():
            raise RuntimeError("Leave unavailable")
        pair = self.workers.get(employee)
        if not pair or pair[0].done():
            ready = asyncio.get_running_loop().create_future()
            worker = asyncio.create_task(
                self._serve(employee, ready), context=Context()
            )
            self.workers[employee] = (worker, ready)
        return self.workers[employee]

    async def lookup(self, employee):
        worker, ready = self.prepare(employee)
        session = await asyncio.shield(ready)
        if session is None or worker.done():
            raise RuntimeError("Leave unavailable")
        try:
            async with asyncio.timeout(5):
                result = await session.call_tool("get_my_leave", {})
        except Exception:
            worker.cancel()
            raise
        return snapshot(result)

    async def close(self):
        self.closed.set()
        for worker, ready in self.workers.values():
            if not ready.done():
                ready.set_result(None)
                worker.cancel()
        await asyncio.gather(
            *(task for task, _ in self.workers.values()), return_exceptions=True
        )
