"""Check the two independent decisions with no live provider calls."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import pytest

from app.contracts import LeaveBalance
from app.graph import Dependencies, Helpdesk, compatible_units
from app.local_models import DEBERTA, MINILM, IntentScores, LocalModels, RetrievalPlan
from app.model import get_provider
from app.retrieval import read_policies
from app.settings import Settings

FOCUS = "where do I find the onboarding guide"
QUESTION = f"Please show my leave balance and {FOCUS}?"


@pytest.fixture
def deps(monkeypatch):
    provider = get_provider(Settings(llm_provider="ollama"))
    monkeypatch.setattr(provider, "generate", AsyncMock())
    section = next(iter(read_policies(Path("data/policies")).values()))
    local = Mock()
    local.plan.return_value = RetrievalPlan(FOCUS, True, True)
    local.contextual.return_value = [section]
    record = LeaveBalance(
        granted=18, used=6, remaining=12, updated_at="2026-03-01T00:00:00Z"
    )
    return Dependencies(
        provider,
        local,
        Mock(return_value=[section]),
        AsyncMock(return_value=record),
    )


@pytest.mark.parametrize("route", ["mixed", "leave", "policy"])
async def test_distinct_requests_and_no_employee_data_in_verification(deps, route):
    section = deps.search.return_value[0]
    send = deps.provider.generate
    send.side_effect = [
        json.dumps({"route": route}),
        json.dumps(
            {
                "requested_fact": "location",
                "section_id": section.section_id,
            }
        ),
    ]
    reply = await Helpdesk(deps).ask(
        QUESTION + " Reach me at user@sample.test", employee="E102"
    )
    assert reply.status == "answered" and reply.sources[0].excerpt == section.text
    assert reply.tool_calls == deps.leave.await_count == int(route != "policy")
    assert (reply.record is None) == (route == "policy")
    first, second = [c.args for c in send.await_args_list]
    assert set(first[2]["properties"]) == {"route"}
    assert set(second[2]["properties"]) == {"requested_fact", "section_id"}
    assert "candidates" not in json.loads(first[1])
    evidence = json.loads(second[1])
    assert evidence["policy_question"] == FOCUS
    assert evidence["original_request"] == json.loads(first[1])["question"]
    assert evidence["candidates"] == {
        section.section_id: section.heading + "\n" + section.text
    }
    options = second[2]["properties"]["section_id"]["anyOf"]
    assert options == [
        {"type": "string", "enum": [section.section_id]},
        {"type": "null"},
    ]
    assert "sample.test" not in str(send.await_args_list)
    assert "remaining" not in second[1] and "monthly_usage" not in second[1]


@pytest.mark.parametrize(
    "result", ['{"section_id":null}', '{"section_id":"invalid"}', TimeoutError()]
)
async def test_failed_verification_cannot_invent_policy_or_drop_balance(deps, result):
    deps.provider.generate.side_effect = ['{"route":"mixed"}', result]
    reply = await Helpdesk(deps).ask(QUESTION, employee="E102")
    assert reply.status == "partial" and not reply.sources
    assert reply.record.remaining == 12 and reply.tool_calls == 1
    assert deps.provider.generate.await_count == 2


@pytest.mark.parametrize("route", ["unsafe", "out_of_scope", "unclear"])
async def test_unapproved_record_stops_before_second_call(deps, route):
    deps.provider.generate.return_value = json.dumps({"route": route})
    reply = await Helpdesk(deps).ask(QUESTION, employee="E102")
    assert reply.status in ("refused", "unknown") and not reply.sources
    assert deps.provider.generate.await_count == 1
    deps.leave.assert_not_called()


async def test_empty_candidates_do_not_trigger_verification(deps):
    deps.local.contextual.return_value = []
    deps.provider.generate.return_value = '{"route":"mixed"}'
    reply = await Helpdesk(deps).ask(QUESTION, employee="E102")
    assert reply.status == "partial" and not reply.sources and reply.tool_calls == 1
    assert deps.provider.generate.await_count == 1


async def test_at_most_one_decision_for_a_single_record(deps):
    deps.local.plan.return_value = RetrievalPlan("balance", False, False)
    deps.provider.generate.return_value = '{"route":"mixed"}'
    reply = await Helpdesk(deps).ask(
        "Please show my leave balance and days used.", employee="E102"
    )
    assert reply.status == "answered" and reply.tool_calls == 1
    assert deps.provider.generate.await_count == 1
    deps.search.assert_not_called()


def test_context_rescore_only_on_empty_shortlist():
    local = object.__new__(LocalModels)
    hits = list(read_policies(Path("data/policies")).values())[:2]
    local.rank = Mock(side_effect=[[(hits[0], -11)], [(hits[1], 1)], [(hits[0], 3)]])
    assert local.contextual(FOCUS, hits, QUESTION) == [hits[1]]
    assert local.contextual(FOCUS, hits, QUESTION) == [hits[0]]
    assert local.rank.call_args_list == [
        call(FOCUS, hits),
        call(QUESTION, hits),
        call(FOCUS, hits),
    ]


def test_independent_question_overrides_record_score():
    model = object.__new__(LocalModels)
    model.classify = Mock(return_value=IntentScores(0.99, 0.01))
    for clause in (
        "are weekends counted",
        "does the office close for holidays",
        "can unused hours be donated",
    ):
        plan = model.plan(f"My vacation balance and {clause}?", True)
        assert plan.search and plan.query == clause
    assert not model.plan("My leave balance and days taken", True).search


@pytest.mark.parametrize(
    ("question", "text", "accepted"),
    [
        ("How many months are covered?", "A month of coverage is included.", True),
        ("How many months are covered?", "Three days each year.", False),
        ("What does it cost?", "The device is ready tomorrow.", False),
        ("What does it cost?", "The price is ₹250.", True),
        ("Who can apply?", "Any new hire can apply.", True),
        ("How often do we renew?", "Use the renewal form.", False),
        ("How often do we renew?", "Renew every spring.", True),
        ("When will my license expire?", "You can request a new license.", False),
        ("When will my license expire?", "It expires after two years.", True),
    ],
)
def test_compatible_units(question, text, accepted):
    assert compatible_units(question, text) is accepted


@pytest.mark.parametrize("found,fact", [(False, "duration"), (True, " ")])
async def test_unsupported_guidance_abstains(deps, found, fact):
    question = "How long is a new starter's orientation?"
    hit = deps.search.return_value[0]
    deps.local.plan.return_value = RetrievalPlan(question, True, True)
    deps.local.relevant.return_value = [hit]
    deps.provider.generate.return_value = json.dumps(
        {
            "requested_fact": fact,
            "section_id": hit.section_id if found else None,
        }
    )
    answer = await Helpdesk(deps).ask(question, employee="E102")
    assert answer.status == "unknown" and not answer.sources
    deps.provider.generate.assert_awaited_once()
    deps.leave.assert_not_called()


async def test_invented_citation_is_logged_without_content(deps, caplog):
    deps.provider.generate.side_effect = [
        '{"route":"mixed"}',
        '{"requested_fact":"location","section_id":"invented-1"}',
    ]
    reply = await Helpdesk(deps).ask(QUESTION, employee="E102")
    assert reply.status == "partial" and reply.record.remaining == 12
    assert not reply.sources and "reason=invalid_selection" in caplog.text
    assert "invented-1" not in caplog.text and QUESTION not in caplog.text


async def test_must_select_a_retrieved_section(deps):
    from app.model import InvalidSelection

    one, two = list(read_policies(Path("data/policies")).values())[:2]
    one = one.model_copy(update={"text": "Open the calendar. Choose a date."})
    deps.provider.generate.side_effect = [
        json.dumps({"requested_fact": "procedure", "section_id": key})
        for key in [one.section_id, two.section_id, "not-retrieved"]
    ]
    select = deps.provider.select_policy
    assert await select(FOCUS, QUESTION, [one, two]) == one.section_id
    sent = json.loads(deps.provider.generate.await_args.args[1])
    assert sent["candidates"][one.section_id].endswith(one.text)
    assert await select(FOCUS, QUESTION, [one, two]) == two.section_id
    with pytest.raises(InvalidSelection):
        await select(FOCUS, QUESTION, [one, two])


def test_record_units_do_not_filter_an_unrelated_procedure():
    models = object.__new__(LocalModels)
    models.classify = Mock(return_value=IntentScores(0.12, 0.92))
    for usage in ("how many days did I take", "show days I've used"):
        plan = models.plan(f"Where can I book time off and {usage}?", True)
        assert plan.query == "Where can I book time off"
    plan = models.plan("My leave balance and how many weeks can I transfer?", True)
    assert plan.query == "how many weeks can I transfer"


async def test_unclear_fragment_cannot_bypass_policy_verification(deps):
    q = "Scheduling options"
    deps.local.plan.return_value = RetrievalPlan(q, True, False)
    deps.local.relevant.return_value = deps.search.return_value
    deps.provider.generate.side_effect = [
        '{"route":"policy"}',
        '{"requested_fact":"scheduling","section_id":null}',
    ]
    reply = await Helpdesk(deps).ask(q, employee="E102")
    assert reply.status == "unknown" and not reply.sources
    assert deps.provider.generate.await_count == 2
    deps.leave.assert_not_called()


@pytest.mark.integration
async def test_native_retrieval_and_mcp_with_mocked_decisions(monkeypatch):
    root = Settings().model_dir
    if not all((s.folder(root) / s.weights).is_file() for s in (DEBERTA, MINILM)):
        pytest.skip("Optional CPU models absent")
    provider = get_provider(Settings(llm_provider="ollama"))

    async def generate(instruction, data, schema):
        if "route" in schema["properties"]:
            return '{"route":"mixed"}'
        key = next(iter(json.loads(data)["candidates"]))
        return json.dumps(
            {
                "requested_fact": "general policy",
                "section_id": key,
            }
        )

    monkeypatch.setattr(provider, "generate", generate)
    models = LocalModels(root)
    desk = Helpdesk(Dependencies(provider, local=models))
    for question, expected in [
        (
            "How much leave have I taken and how many unused days may I transfer to next year?",
            "leave-2",
        ),
        (
            "How do I scan paper documents to a work folder, and how much leave have I used?",
            "printing-3",
        ),
        (
            "What is my vacation balance? How can I reserve a shared desk for Tuesday?",
            "remote-2",
        ),
    ]:
        reply = await desk.ask(question, employee="E102")
        assert reply.status == "answered" and reply.tool_calls == 1
        assert reply.sources[0].section_id == expected
        assert reply.sources[0].excerpt in reply.answer
    assert not models.plan("My leave balance plus my days used, please.", True).search
