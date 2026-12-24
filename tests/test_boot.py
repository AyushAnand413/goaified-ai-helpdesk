from fastapi.testclient import TestClient

from app.main import create_app


def test_health():
    with TestClient(create_app()) as client:
        assert client.get("/health").json() == {"status": "ok"}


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
