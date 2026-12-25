import pytest
from pydantic import ValidationError

from app.contracts import LeaveBalance
from app.mcp_client import call_leave, get_my_leave


def test_inconsistent_record():
    with pytest.raises(ValidationError):
        LeaveBalance(granted=12, used=5, remaining=8, updated_at="2026-12-01T00:00:00Z")


@pytest.mark.integration
async def test_balance_over_stdio():
    r = await get_my_leave("E102")
    assert (r.granted, r.used, r.remaining) == (12, 5, 7)
    assert len(r.monthly_usage) == 12 and sum(r.monthly_usage.values()) == r.used


@pytest.mark.integration
async def test_no_id_argument():
    assert (await call_leave({"employee_id": "E103"}, "E102")).isError


@pytest.mark.integration
@pytest.mark.parametrize("role", ["leave", "policy"])
def test_grants(role, monkeypatch):
    from app.database import reader_credentials

    user, password = reader_credentials("E102")
    monkeypatch.setenv("DESK_READER", user)
    monkeypatch.setenv("DESK_READER_PASSWORD", password)
    import psycopg

    from app.database import connect

    with connect(role) as conn:
        conn.autocommit = True
        for query in [
            "SELECT * FROM hr.leave_balances",
            "SELECT * FROM hr.leave_monthly",
            "UPDATE hr.leave_monthly SET used=1 WHERE false",
            "SELECT hr.allocate_leave('E103', 2, 1)",
            "UPDATE hr.my_leave SET used=1 WHERE false",
            "UPDATE hr.leave_balances SET used=1 WHERE false",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)
        if role == "policy":
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM hr.my_leave")


@pytest.mark.owner
async def test_live_change(isolated_db):
    from scripts.demo_balance import change

    try:
        change(7)
        changed = await get_my_leave("E102")
        assert changed.remaining == 5
        assert sum(changed.monthly_usage.values()) == 7
    finally:
        change(5)
    assert (await get_my_leave("E102")).remaining == 7


async def test_warm_sessions_isolate_roles_and_read_again(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from app.mcp_client import LeaveSessions

    opened, closed, reads = [], [], []

    @asynccontextmanager
    async def fake_session(employee):
        opened.append(employee)

        async def call(name, arguments):
            assert name == "get_my_leave" and arguments == {}
            reads.append(employee)
            used = reads.count(employee)
            granted = 12 if employee == "E102" else 20
            return SimpleNamespace(
                isError=False,
                structuredContent=dict(
                    granted=granted,
                    used=used,
                    remaining=granted - used,
                    updated_at="2026-12-01T00:00:00Z",
                    monthly_usage={
                        f"2026-{m:02}-01": used if m == 1 else 0 for m in range(1, 13)
                    },
                ),
            )

        try:
            yield SimpleNamespace(call_tool=call)
        finally:
            closed.append(employee)

    monkeypatch.setattr("app.mcp_client.leave_session", fake_session)
    pool = LeaveSessions()
    try:
        _, ready = pool.prepare("E102")
        await ready
        assert not reads
        first, other = await asyncio.gather(pool.lookup("E102"), pool.lookup("E103"))
        assert (first.remaining, other.remaining) == (11, 19)
        assert (await pool.lookup("E102")).remaining == 10
        assert opened == ["E102", "E103"]
    finally:
        await pool.close()
    assert sorted(closed) == opened


@pytest.mark.owner
async def test_reused_session_reads_committed_changes(isolated_db):
    import asyncio

    from app.mcp_client import LeaveSessions
    from scripts.demo_balance import change

    pool = LeaveSessions()
    try:
        first, same, other = await asyncio.gather(
            pool.lookup("E102"), pool.lookup("E102"), pool.lookup("E103")
        )
        assert (first.remaining, same.remaining, other.remaining) == (7, 7, 16)
        worker, _ = pool.prepare("E102")
        change(7)
        assert (await pool.lookup("E102")).remaining == 5
        assert pool.prepare("E102")[0] is worker
    finally:
        await pool.close()
    assert all(worker.done() for worker, _ in pool.workers.values())


async def test_shutdown_during_initialization(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    from app.mcp_client import LeaveSessions

    started = asyncio.Event()

    @asynccontextmanager
    async def pending(employee):
        started.set()
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr("app.mcp_client.leave_session", pending)
    pool = LeaveSessions()
    lookup = asyncio.create_task(pool.lookup("E102"))
    await started.wait()
    await asyncio.wait_for(pool.close(), 1)
    with pytest.raises(RuntimeError, match="Leave unavailable"):
        await lookup
