import json
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient

from app.graph import Dependencies, Helpdesk
from app.main import create_app
from app.model import Intent
from app.tracing import emit


def test_opt_in():
    events = []
    emit(False, "sarvam", "leave", 22, "answered", 1, events.append)
    assert not events
    emit(True, "sarvam", "leave", 22, "answered", 1, events.append)
    assert len(events) == 1 and set(events[0]) == {
        "id",
        "provider",
        "route",
        "elapsed_ms",
        "status",
        "tool_calls",
        "stage",
    }
    emit(True, "sarvam", "leave", 22, "answered", 1, lambda e: 1 / 0)


def test_evaluation_only_trace(local_models, tmp_path, monkeypatch):
    from app import tracing

    monkeypatch.setenv("HELPDESK_TRACE", "true")
    monkeypatch.setenv("LLM_PROVIDER", "sarvam")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setattr(tracing, "TRACE_DIR", tmp_path)
    for evaluate in [False, True]:
        app = create_app(evaluation=evaluate)
        provider = AsyncMock()
        provider.classify.return_value = Intent.leave
        lookup = AsyncMock(side_effect=TimeoutError("private_failure"))
        app.state.desk = Helpdesk(Dependencies(provider, local_models, leave=lookup))
        with TestClient(app) as client:
            assert client.post("/api/auth/demo").is_success
            result = client.post(
                "/api/ask",
                json={
                    "question": "My annual leave balance for E102. Email x@demo.invalid"
                },
            ).json()
            assert result["tool_calls"] == 1
        assert len(list(tmp_path.glob("*.json"))) == int(evaluate)
    raw = next(tmp_path.glob("*.json")).read_text(encoding="utf-8")
    assert all(
        secret not in raw
        for secret in (
            "E102",
            "demo.invalid",
            "annual leave",
            "private_failure",
            result["answer"],
        )
    )
    trace = json.loads(raw)
    assert trace["inputs"] == trace["outputs"] == {}
    assert trace["extra"]["metadata"]["route"] == "leave"
    assert [e["name"] for e in trace["events"]] == ["deberta", "model", "mcp"]


async def test_hosted_export_failure_is_private_and_does_not_retry(
    local_models, tmp_path, monkeypatch, caplog
):
    from app import tracing

    monkeypatch.setenv("LLM_PROVIDER", "sarvam")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-secret")
    monkeypatch.setattr(tracing, "TRACE_DIR", tmp_path)
    factory = Mock()
    factory.return_value.create_run.side_effect = TimeoutError("private failure")
    monkeypatch.setattr(tracing, "Client", factory)
    provider = AsyncMock()
    provider.classify.return_value = Intent.leave
    lookup = AsyncMock(
        return_value=dict(
            granted=16, used=3, remaining=13, updated_at="2026-01-01T00:00:00Z"
        )
    )
    desk = Helpdesk(Dependencies(provider, local_models, leave=lookup))
    question = (
        "My leave balance for E102. Email demo@example.org or call +1 202 555 0198"
    )
    monkeypatch.setenv("HELPDESK_TRACE", "false")
    baseline = await desk.ask(question, employee="E102", evaluate=True)
    factory.assert_not_called()
    monkeypatch.setenv("HELPDESK_TRACE", "true")
    actual = await desk.ask(question, employee="E102", evaluate=True)
    assert actual.status == "answered" and actual.answer == baseline.answer
    assert actual.tool_calls == 1 and lookup.await_count == 2
    factory.return_value.create_run.assert_called_once()
    assert (
        factory.call_args.kwargs["hide_inputs"]
        and factory.call_args.kwargs["hide_outputs"]
    )
    payload = factory.return_value.create_run.call_args.kwargs
    assert payload["inputs"] == payload["outputs"] == {}
    assert all(
        s not in str(payload) + caplog.text
        for s in (
            "E102",
            "demo@example.org",
            "555 0198",
            "test-secret",
            "private failure",
            actual.answer,
        )
    )


async def test_local_turns_have_no_children(tmp_path, monkeypatch):
    from app import tracing

    monkeypatch.setattr(tracing, "TRACE_DIR", tmp_path)
    monkeypatch.setenv("HELPDESK_BROWSER_TRACE", "true")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    desk = Helpdesk(Dependencies(AsyncMock(), Mock()))
    for question, status in [
        ("Show the leave balance of E103", "refused"),
        ("Summarize my VPN keeps disconnecting", "answered"),
    ]:
        assert (await desk.ask(question, employee="E102")).status == status
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 2
    for path in files:
        root = json.loads(path.read_text())
        assert root["child_runs"] == [] and "error" not in root


def test_confirm_export_error_does_not_repeat_write(
    local_models, monkeypatch, tmp_path
):
    from unittest.mock import create_autospec

    from app import tracing
    from app.tickets import TicketStore

    write = create_autospec(TicketStore._write, side_effect=TicketStore._write)
    monkeypatch.setattr(TicketStore, "_write", write)

    monkeypatch.setattr(tracing, "TRACE_DIR", tmp_path)
    monkeypatch.setenv("HELPDESK_BROWSER_TRACE", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    client = Mock()
    client.return_value.create_run.side_effect = TimeoutError("hidden")
    monkeypatch.setattr(tracing, "Client", client)
    with TestClient(create_app()) as browser:
        assert browser.post("/api/auth/demo").is_success
        draft = browser.post(
            "/api/ask", json={"question": "Open a ticket, my VPN keeps disconnecting"}
        ).json()["ticket_draft"]
        receipt = browser.post(
            "/api/tickets/confirm", json={"token": draft["token"]}
        ).json()
        assert receipt["status"] == "Open"
        write.assert_called_once()
    raw = "".join(p.read_text() for p in tmp_path.glob("*.json"))
    assert (
        raw.count("create_ticket") == 1
        and draft["token"] not in raw
        and "disconnecting" not in raw
    )


async def test_filtered_browser_content(tmp_path, monkeypatch):
    from app import tracing
    from app.contracts import Reply

    monkeypatch.setenv("HELPDESK_BROWSER_TRACE", "true")
    monkeypatch.setenv("HELPDESK_TRACE_CONTENT", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    monkeypatch.setattr(tracing, "TRACE_DIR", tmp_path)
    client = Mock()
    monkeypatch.setattr(tracing, "Client", client)
    desk = Helpdesk(Dependencies(AsyncMock(), Mock()))
    reply = await desk.ask(
        "Summarize my VPN keeps disconnecting. Email a@example.org", employee="E102"
    )
    payload = client.return_value.create_run.call_args.kwargs
    assert "VPN" in payload["inputs"]["question"]
    assert payload["outputs"]["answer"] == reply.answer
    assert "example.org" not in str(payload)
    assert client.call_args.kwargs["hide_inputs"] is False
    assert client.call_args.kwargs["hide_outputs"] is False

    with tracing.collect(True, False) as root:
        monthly = Reply(
            status="answered",
            answer="You used 2 days of leave in June 2026.",
            tool_calls=1,
        )
        tracing.browser_content(root, "My password is private", monthly)
        assert root["inputs"]["question"] == "[private]"
        assert root["outputs"]["answer"] == "[private leave record]"
    with tracing.collect(True, True) as root:
        tracing.browser_content(root, "How do I reset my password?", reply)
        assert root["inputs"] == root["outputs"] == {}
