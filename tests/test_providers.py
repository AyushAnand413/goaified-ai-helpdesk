import pytest

from app.model import Intent, get_provider
from app.quota import QuotaError
from app.settings import Settings


async def test_default_ollama_sends_separate_route_and_policy_schemas(monkeypatch):
    import json
    from pathlib import Path

    import httpx

    from app.retrieval import read_policies

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    model = get_provider(Settings(ollama_url="http://ollama:11434"))
    hit = next(iter(read_policies(Path("data/policies")).values()))
    messages = []

    async def post(client, url, *, json):
        assert str(client.base_url.join(url)) == "http://ollama:11434/api/chat"
        assert json["model"] == "qwen3:4b" and not json["stream"] and not json["think"]
        messages.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", client.base_url.join(url)),
            json={"message": {"content": next(replies)}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    replies = iter(
        [
            '{"route":"mixed"}',
            json.dumps(
                {
                    "section_id": hit.section_id,
                    "requested_fact": "policy",
                }
            ),
        ]
    )
    question = "Check my leave balance and explain this policy"
    assert await model.classify(question) == Intent.mixed
    assert (
        await model.select_policy("explain this policy", question, [hit])
        == hit.section_id
    )
    assert [list(m["format"]["properties"]) for m in messages] == [
        ["route"],
        ["requested_fact", "section_id"],
    ]
    evidence = json.loads(messages[1]["messages"][1]["content"])["candidates"]
    assert evidence[hit.section_id].endswith(hit.text)


def test_sarvam_requires_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "sarvam")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SARVAM_API_KEY"):
        get_provider(Settings())


async def test_sarvam_sends_only_routing_data(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    import sarvamai

    from app.providers.sarvam import Sarvam

    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    sdk = MagicMock()
    response = MagicMock()
    response.usage.prompt_tokens = 17
    response.usage.completion_tokens = 6
    response.choices[0].message.content = '{"route":"mixed","section_id":null}'
    complete = AsyncMock(return_value=response)
    sdk.return_value.chat.completions_v2 = complete
    monkeypatch.setattr(sarvamai, "AsyncSarvamAI", sdk)
    provider = Sarvam(Settings(llm_provider="sarvam"))
    from app import tracing

    with tracing.collect(True) as root:
        result = await provider.classify_with_evidence(
            "What is my balance and what rules apply?", []
        )
    (run,) = root["child_runs"]
    meta = run["extra"]["metadata"]
    assert (
        meta["ls_provider"] == "sarvam"
        and meta["ls_model_name"] == provider.settings.model_id
    )
    assert meta["usage_metadata"] == dict(
        input_tokens=17, output_tokens=6, total_tokens=23
    )
    assert result.route == Intent.mixed and result.section_id is None
    complete.assert_awaited_once()
    args = complete.await_args.kwargs
    assert args["model"] == "sarvam-105b-conversations"
    assert args["request_options"]["max_retries"] == 0
    assert args["response_format"]["json_schema"]["strict"]
    assert [msg["role"] for msg in args["messages"]] == ["system", "user"]


@pytest.mark.parametrize("mode", ["gemini", "ollama"])
async def test_contract(mode, monkeypatch):
    provider = get_provider(Settings(llm_provider=mode, gemini_api_key="fake"))

    async def send(*args):
        return output

    monkeypatch.setattr(provider, "generate", send)
    output = '{"route":"leave"}'
    assert await provider.classify("my leave") == Intent.leave
    output = '{"route":"admin"}'
    with pytest.raises(ValueError):
        await provider.classify("my leave")
    output = '{"section_id":"fake"}'
    with pytest.raises(ValueError):
        await provider.select_section("policy", [])

    output = '{"route":"policy","section_id":"invented"}'
    with pytest.raises(ValueError, match="Invalid source"):
        await provider.classify_with_evidence("policy", [])

    async def fail(*args):
        raise TimeoutError

    monkeypatch.setattr(provider, "generate", fail)
    with pytest.raises(TimeoutError):
        await provider.classify("leave")


async def test_no_dispatch(tmp_path):
    provider = get_provider(
        Settings(llm_provider="gemini", gemini_api_key="fake", gemini_verified_date="")
    )
    provider.ledger.path = tmp_path / "ledger"
    from app import tracing

    with tracing.collect(True) as root, pytest.raises(QuotaError):
        await provider.classify("leave")
    assert (
        not root["child_runs"] and root["extra"]["metadata"]["response_path"] == "quota"
    )


async def test_429_stops_dispatch(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    date = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    provider = get_provider(
        Settings(
            llm_provider="gemini",
            gemini_api_key="fake",
            gemini_verified_date=date,
            gemini_external_used="0",
        )
    )
    provider.ledger.path = tmp_path / "ledger"
    calls = []

    async def fail(*args):
        calls.append(1)
        exc = RuntimeError()
        exc.code = 429
        raise exc

    monkeypatch.setattr(provider, "_send", fail)
    for _ in range(2):
        with pytest.raises(QuotaError):
            await provider.classify("my leave")
    assert len(calls) == 1


async def test_gemini_deadline_covers_observed_latency_without_retries(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from google import genai

    client = MagicMock()
    sdk = client.return_value.aio.__aenter__.return_value
    sdk.models.generate_content = AsyncMock(
        return_value=MagicMock(text='{"route":"leave"}')
    )
    monkeypatch.setattr(genai, "Client", client)
    provider = get_provider(Settings(llm_provider="gemini", gemini_api_key="fake"))
    await provider._send("route", "{}", {})
    assert (
        sdk.models.generate_content.await_args.kwargs["model"]
        == "gemini-3.5-flash-lite"
    )
    options = client.call_args.kwargs["http_options"]
    assert 54000 < options.timeout < 90000
    assert options.retry_options.attempts == 1
    assert (
        sdk.models.generate_content.await_args.kwargs["config"].thinking_config is None
    )
