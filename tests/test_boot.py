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
        assert response.headers["X-Helpdesk-Model"] == "qwen3:4b"
        local.assert_called_once()
        local.return_value.plan.assert_not_called()


def test_gemini_requires_key():
    import pytest

    from app.settings import Settings

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        Settings(llm_provider="gemini", gemini_api_key="").validate_web()


def test_cached_model_is_reused(monkeypatch):
    import httpx

    from scripts.setup import Settings, ensure_ollama

    def inventory(self, url):
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"models": [{"name": "qwen3:4b"}]},
        )

    monkeypatch.setattr(httpx.Client, "get", inventory)
    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **kw: 1 / 0)
    ensure_ollama(Settings(ollama_model="qwen3:4b"))
