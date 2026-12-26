from datetime import date
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.contracts import LeaveSnapshot
from app.graph import Dependencies, Helpdesk
from app.model import Intent
from app.periods import usage_month


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("this month", date(2026, 1, 1)),
        ("last month", date(2025, 12, 1)),
        ("in May 2026", date(2026, 5, 1)),
        ("since October", None),
        ("in February and March", None),
        ("on February 4th", None),
    ],
)
def test_calendar(phrase, expected):
    assert (
        usage_month("How much vacation have I used " + phrase + "?", date(2026, 1, 18))
        == expected
    )


def test_polite_request_is_not_a_calendar_month():
    assert (
        usage_month("May I check how much leave I have used?", date(2026, 6, 1)) is None
    )


def test_reject_inconsistent_monthly_usage():
    with pytest.raises(ValidationError):
        LeaveSnapshot(
            granted=10,
            used=4,
            remaining=6,
            updated_at="2026-01-01T00:00:00Z",
            monthly_usage={date(2026, m, 1): 0 for m in range(1, 13)},
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    "question, status, fact, calls",
    [
        (
            "How much leave have I used in July 2026?",
            "answered",
            "1 day of leave in July 2026",
            1,
        ),
        (
            "How many vacation days did I take in March 2026?",
            "answered",
            "0 days of leave in March 2026",
            1,
        ),
        ("How much vacation have I used in May 2025?", "unknown", "don't have", 1),
        ("What is my annual leave balance?", "answered", "7 days left", 1),
        (
            "How many days of leave did E1100 use in June 2026?",
            "refused",
            "own account",
            0,
        ),
    ],
)
async def test_monthly_mcp(local_models, question, status, fact, calls):
    provider = AsyncMock()
    provider.classify.return_value = Intent.leave
    desk = Helpdesk(Dependencies(provider, local_models, search=Mock(return_value=[])))
    reply = await desk.ask(question, employee="E102")
    assert (reply.status, reply.tool_calls) == (status, calls)
    assert fact in reply.answer
    assert "monthly_usage" not in reply.model_dump_json()
    assert "monthly_usage" not in str(provider.mock_calls)


@pytest.mark.parametrize(
    "question,expected",
    [
        ("Check my time off balance and may I use a holiday next quarter?", "current"),
        (
            "Give me my current balance and tell me whether we can use this benefit in April.",
            "current",
        ),
        ("Can we take leave in March? Show me my leave balance.", "current"),
        ("How much leave will I have next month?", "unsupported"),
        ("How much leave did I take last year?", "unsupported"),
        ("Check my leave balance next month and can we take holidays?", "unsupported"),
    ],
)
def test_record_period_is_separate_from_permission(question, expected):
    from app.periods import leave_scope

    assert leave_scope(question) == expected
