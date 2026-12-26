from fastapi.testclient import TestClient

from app.main import create_app


def test_health(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.delenv("HELPDESK_GENERATE", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    local = Mock()
    monkeypatch.setattr("app.local_models.LocalModels", local)
    with TestClient(create_app()) as client:
        response = client.get("/health")
        assert response.json() == {"status": "ok"}
        assert not client.app.state.deps.provider.settings.helpdesk_generate
        assert client.app.state.deps.local is local.return_value
        assert response.headers["X-Helpdesk-Model"] == "sarvam-105b-conversations"
        local.assert_called_once()
        local.return_value.plan.assert_not_called()


def test_gemini_requires_key():
    import pytest

    from app.settings import Settings

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        Settings(llm_provider="gemini", gemini_api_key="").validate_web()
