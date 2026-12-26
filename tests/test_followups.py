from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.contracts import LeaveSnapshot
from app.graph import Dependencies, Helpdesk
from app.main import create_app
from app.model import Intent


def snapshot(used):
    return LeaveSnapshot(
        granted=12,
        used=used,
        remaining=12 - used,
        updated_at=datetime.now(UTC),
        monthly_usage={date(2026, m, 1): used if m == 7 else 0 for m in range(1, 13)},
    )


def test_leave_context_is_local_and_requires_fresh_reads(local_models, monkeypatch):
    app = create_app()
    model = AsyncMock()
    model.classify.return_value = Intent.leave
    read = AsyncMock(side_effect=[snapshot(5), snapshot(6), snapshot(7), snapshot(8)])
    app.state.desk = Helpdesk(
        Dependencies(model, local_models, search=lambda q: [], leave=read)
    )
    with TestClient(app) as c:
        c.post("/api/auth/demo")

        def ask(q, headers=None):
            return c.post("/api/ask", json={"question": q}, headers=headers).json()

        first = ask("How much leave do I have left?")
        chat = {"X-Conversation": first["conversation_id"]}
        short = "And how many did I use in July 2026?"
        assert ask(short)["status"] == "unknown"
        assert read.await_count == 1
        reply = ask(short, chat)
        assert reply["display_question"] == short
        assert "6 days of leave in July 2026" in reply["answer"]
        assert model.classify.await_args.args == (
            "How much leave have I used in July 2026?",
        )
        assert "7 days" in ask("What about July 2026?", chat)["answer"]
        monkeypatch.setattr(
            "app.voice.transcribe", lambda audio: "And how many do I have left?"
        )
        voice = c.post(
            "/api/voice", headers=chat, files={"audio": ("a", "abc", "audio/webm")}
        ).json()
        assert voice["record"]["remaining"] == 4
        assert ask("And how many has E103 used?", chat)["status"] == "refused"
        assert ask(short, chat)["status"] == "unknown"
        assert read.await_count == 4
        c.post("/api/auth/demo")
        assert (
            c.post("/api/ask", json={"question": short}, headers=chat).status_code
            == 404
        )


def test_ticket_followup_only_after_confirmation(local_models):
    app = create_app()
    model = AsyncMock()
    model.classify.return_value = Intent.support
    app.state.desk = Helpdesk(Dependencies(model, local_models, search=lambda q: []))
    with TestClient(app) as c:
        c.post("/api/auth/demo")

        def ask(q, headers=None):
            return c.post("/api/ask", json={"question": q}, headers=headers).json()

        first = ask("Open a ticket for my VPN disconnecting")
        headers = {"X-Conversation": first["conversation_id"]}
        q = "What's its status?"
        assert ask(q)["status"] == "unknown"
        receipt = c.post(
            "/api/tickets/confirm", json={"token": first["ticket_draft"]["token"]}
        ).json()
        reply = ask(q, headers)
        assert receipt["id"] in reply["answer"] and "Open" in reply["answer"]
        assert not reply["ticket_draft"]
        model.classify.assert_not_awaited()


def test_long_spoken_followup_cannot_bypass_input_limit(local_models, monkeypatch):
    app = create_app()
    model = AsyncMock()
    model.classify.return_value = Intent.leave
    app.state.desk = Helpdesk(Dependencies(model, local_models, search=lambda q: []))
    monkeypatch.setattr(
        "app.voice.transcribe", lambda audio: "And how many have I used" + "?" * 1001
    )
    with TestClient(app) as c:
        c.post("/api/auth/demo")
        reply = c.post("/api/voice", files={"audio": ("a", "abc", "audio/webm")}).json()
        assert reply["status"] == "refused"
        model.classify.assert_not_awaited()


@pytest.mark.integration
def test_mixed_then_usage_with_real_mcp(local_models):
    from pathlib import Path

    from app.retrieval import read_policies

    app = create_app()
    model = AsyncMock()
    model.classify.side_effect = [Intent.mixed, Intent.leave]
    model.select_policy.return_value = "leave-2"
    section = read_policies(Path("data/policies"))["leave-2"]
    from app.local_models import RetrievalPlan

    local_models.plan.side_effect = None
    local_models.plan.return_value = RetrievalPlan(
        "How much leave can I carry over?", True, False
    )
    local_models.contextual.side_effect = lambda query, hits, q: hits
    app.state.desk = Helpdesk(
        Dependencies(model, local_models, search=lambda q: [section])
    )
    with TestClient(app) as c:
        c.post("/api/auth/demo")
        first = c.post(
            "/api/ask",
            json={
                "question": "How much leave do I have left, and how much can I carry over?"
            },
        ).json()
        assert (
            first["record"]["remaining"] == 7
            and first["sources"][0]["section_id"] == "leave-2"
        )
        local_models.plan.return_value = RetrievalPlan(
            "How much leave have I used in July 2026?", False, False
        )
        second = c.post(
            "/api/ask",
            headers={"X-Conversation": first["conversation_id"]},
            json={"question": "And how many did I use in July 2026?"},
        ).json()
        assert second["tool_calls"] == 1
        assert second["answer"] == "You used 1 day of leave in July 2026."
