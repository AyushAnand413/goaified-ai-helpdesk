from pathlib import Path

import pytest

from app.model import Intent, get_provider
from app.retrieval import read_policies
from app.settings import Settings


async def test_default_provider_sends_separate_route_and_policy_schemas(monkeypatch):
    import json

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    model = get_provider(Settings())
    hit = next(iter(read_policies(Path("data/policies")).values()))
    messages = []

    async def generate(instruction, data, schema):
        messages.append((json.loads(data), schema))
        return next(replies)

    monkeypatch.setattr(model, "generate", generate)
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
    assert [list(m[1]["properties"]) for m in messages] == [
        ["route"],
        ["requested_fact", "section_id"],
    ]
    evidence = messages[1][0]["candidates"]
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
    response.choices[0].message.content = '{"route":"mixed"}'
    complete = AsyncMock(return_value=response)
    sdk.return_value.chat.completions_v2 = complete
    monkeypatch.setattr(sarvamai, "AsyncSarvamAI", sdk)
    provider = Sarvam(Settings(llm_provider="sarvam"))
    from app import tracing

    with tracing.collect(True) as root:
        result = await provider.classify("What is my balance and what rules apply?")
    (run,) = root["child_runs"]
    meta = run["extra"]["metadata"]
    assert (
        meta["ls_provider"] == "sarvam"
        and meta["ls_model_name"] == provider.settings.model_id
    )
    assert meta["usage_metadata"] == dict(
        input_tokens=17, output_tokens=6, total_tokens=23
    )
    assert result == Intent.mixed
    complete.assert_awaited_once()
    args = complete.await_args.kwargs
    assert args["model"] == "sarvam-105b-conversations"
    assert args["request_options"]["max_retries"] == 0
    assert args["response_format"]["json_schema"]["strict"]
    assert [msg["role"] for msg in args["messages"]] == ["system", "user"]


@pytest.mark.parametrize("mode", ["gemini", "sarvam"])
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
    hits = list(read_policies(Path("data/policies")).values())[:1]
    output = '{"section_id":"fake"}'
    with pytest.raises(ValueError):
        await provider.select_policy("policy", "policy", hits)

    output = '{"requested_fact":"policy","section_id":"invented"}'
    with pytest.raises(ValueError, match="Invalid source"):
        await provider.select_policy("policy", "policy", hits)

    async def fail(*args):
        raise TimeoutError

    monkeypatch.setattr(provider, "generate", fail)
    with pytest.raises(TimeoutError):
        await provider.classify("leave")


async def test_gemini_rate_limit_is_not_retried(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from google import genai

    client = MagicMock()
    sdk = client.return_value.aio.__aenter__.return_value
    error = RuntimeError()
    error.code = 429
    sdk.models.generate_content = AsyncMock(side_effect=error)
    monkeypatch.setattr(genai, "Client", client)
    provider = get_provider(Settings(llm_provider="gemini", gemini_api_key="fake"))
    with pytest.raises(RuntimeError) as caught:
        await provider.classify("my leave")
    assert caught.value is error
    sdk.models.generate_content.assert_awaited_once()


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
    await provider.generate("route", "{}", {})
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
