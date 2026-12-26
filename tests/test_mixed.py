"""Mixed questions exercise the real provider parser without live inference."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.graph import Dependencies, Helpdesk
from app.model import get_provider
from app.retrieval import read_policies
from app.settings import Settings


@pytest.mark.parametrize("provider", ["gemini", "sarvam"])
async def test_candidate_schema_and_fenced_json(provider, monkeypatch):
    model = get_provider(Settings(llm_provider=provider, gemini_api_key="offline"))
    hits = list(read_policies(Path("data/policies")).values())[:2]
    expected = hits[-1].section_id
    decision = json.dumps({"requested_fact": "rule", "section_id": expected})
    generate = AsyncMock(return_value=f"```json\n{decision}\n```")
    monkeypatch.setattr(model, "generate", generate)
    result = await model.select_policy(
        "what rules apply?", "What remains of my leave and what rules apply?", hits
    )
    assert result == expected
    options = generate.await_args.args[2]["properties"]["section_id"]["anyOf"]
    assert next(o for o in options if o["type"] == "string")["enum"] == [
        h.section_id for h in hits
    ]
    assert any(o["type"] == "null" for o in options)


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        ('{"route":"mixed","section_id":"invented"}', "invalid_response"),
        ('{"route":"admin","section_id":null}', "invalid_response"),
        ('prefix {"route":"mixed","section_id":null}', "invalid_response"),
        (None, "invalid_response"),
        (TimeoutError("secret@example.com"), "timeout"),
        (ConnectionError("secret@example.com"), "transport"),
    ],
)
async def test_failed_routing_is_private_and_diagnosable(
    local_models, output, reason, caplog, monkeypatch
):
    model = get_provider(Settings(llm_provider="sarvam"))

    async def generate(*args):
        if isinstance(output, Exception):
            raise output
        return output

    monkeypatch.setattr(model, "generate", generate)
    leave = AsyncMock()
    policies = read_policies(Path("data/policies"))
    desk = Helpdesk(
        Dependencies(model, local_models, lambda _: list(policies.values()), leave)
    )
    reply = await desk.ask(
        "What's my vacation balance and can unused days roll over?", employee="E102"
    )
    assert reply.status == "unavailable" and reply.tool_calls == 0
    leave.assert_not_awaited()
    assert f"reason={reason}" in caplog.text
    assert "secret@example" not in caplog.text and "vacation balance" not in caplog.text


@pytest.mark.integration
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (
            "What is my remaining vacation balance, and may I roll days into January?",
            "leave-2",
        ),
        (
            "Can unused days be carried forward, and what is my leave balance?",
            "leave-2",
        ),
        (
            "How many days have I taken from my annual leave and where do I apply for more?",
            "leave-1",
        ),
        (
            "How much time off do I have left? Also, how do I reset my work password?",
            "accounts-1",
        ),
        (
            "What's my annual leave balance and how can I replace my notebook?",
            "hardware-1",
        ),
    ],
)
async def test_new_mixed_questions(question, expected, monkeypatch, cpu_models):
    model = get_provider(Settings(llm_provider="sarvam"))

    async def generate(instruction, data, schema):
        # Simulate model output only. The database determines rank and content.
        if "route" in schema["properties"]:
            return '{"route":"mixed"}'
        candidates = json.loads(data)["candidates"]
        return json.dumps(
            {"requested_fact": "policy", "section_id": next(iter(candidates))}
        )

    send = AsyncMock(side_effect=generate)
    monkeypatch.setattr(model, "generate", send)
    reply = await Helpdesk(Dependencies(model, cpu_models)).ask(
        question, employee="E102"
    )
    assert reply.status == "answered" and reply.record.remaining == 7
    assert reply.tool_calls == 1 and reply.sources[0].section_id == expected
    assert reply.sources[0].excerpt in reply.answer
    assert send.await_count == 2
