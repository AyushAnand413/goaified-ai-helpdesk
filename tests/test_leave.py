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
