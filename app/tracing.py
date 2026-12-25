"""Request-local traces with optional filtered browser text. Never serialize graph state."""

import logging
import os
import re
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
from langsmith import Client

from app.quota import QuotaError
from app.safety import CREDENTIAL, redact

TRACE_DIR = Path(".local/traces")
_current = ContextVar("helpdesk_trace", default=None)
_details = ContextVar("browser_details", default=False)
_step = ContextVar("browser_step", default=None)
_model = ContextVar("helpdesk_model", default=None)
TYPES = {
    "deberta": "chain",
    "minilm": "chain",
    "policy_search": "retriever",
    "routing": "llm",
    "verification": "llm",
    "generation": "llm",
    "get_my_leave": "tool",
    "create_ticket": "tool",
}
MODELS = {"sarvam-105b-conversations", "gemini-3.5-flash-lite", "qwen3:4b"}


def new_run(name, kind, parent=None):
    now = datetime.now(UTC)
    uid = str(uuid4())
    order = now.strftime("%Y%m%dT%H%M%S%fZ") + uid
    return dict(
        name=name,
        run_type=kind,
        id=uid,
        start_time=now,
        inputs={},
        outputs={},
        trace_id=parent["id"] if parent else uid,
        parent_run_id=parent["id"] if parent else None,
        dotted_order=parent["dotted_order"] + "." + order if parent else order,
        extra={"metadata": {}},
    )


@contextmanager
def collect(enabled, evaluation=True, *, content=False):
    root = None
    if enabled:
        root = new_run(
            "helpdesk.evaluation" if evaluation else "helpdesk.browser", "chain"
        )
        root.update(events=[], child_runs=[])
    detail_token = _details.set(enabled and content and not evaluation)
    token = _current.set(root)
    try:
        yield root
    finally:
        _details.reset(detail_token)
        _current.reset(token)
        if root:
            root["end_time"] = datetime.now(UTC)


def reason(value):
    root = _current.get()
    if root and value in {
        "generated",
        "generation_rejected",
        "generation_timeout",
        "budget_spent",
        "disabled",
        "insufficient_evidence",
        "guard",
        "local",
        "quota",
    }:
        root["extra"]["metadata"]["response_path"] = value


def usage(inputs, outputs, total=None):
    run = _model.get()
    if run is None or not all(type(n) is int and n >= 0 for n in (inputs, outputs)):
        return
    run["extra"]["metadata"]["usage_metadata"] = {
        "input_tokens": inputs,
        "output_tokens": outputs,
        "total_tokens": total
        if type(total) is int and total >= 0
        else inputs + outputs,
    }


def quota_skip():
    root = _current.get()
    run = _model.get()
    if root and run:
        root["child_runs"].remove(run)
        reason("quota")


def category(exc):
    if isinstance(exc, QuotaError):
        return "quota"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, ValueError):
        return "invalid_response"
    if isinstance(exc, httpx.TransportError):
        return "transport"
    return "failed"


@contextmanager
def span(name, settings=None):
    root = _current.get()
    if root is None or name not in TYPES:
        yield
        return
    run = new_run(name, TYPES[name], root)
    meta = run["extra"]["metadata"]
    token = None
    if settings is not None:
        meta["ls_provider"] = settings.llm_provider
        root["extra"]["metadata"]["response_path"] = "model"
        if settings.model_id in MODELS:
            meta["ls_model_name"] = settings.model_id
        token = _model.set(run)
    detail = _details.get()
    step_token = _step.set(run if detail else None)
    if detail and name == "get_my_leave":
        run["inputs"] = {"scope": "current employee", "arguments": {}}
    root["child_runs"].append(run)
    start = perf_counter()
    try:
        yield run
    except BaseException as exc:
        run["error"] = category(exc)
        raise
    finally:
        _step.reset(step_token)
        if detail:
            if run.get("error"):
                run["outputs"] = {"error": run["error"]}
            elif name == "get_my_leave":
                run["outputs"] = {"status": "retrieved", "record": "[private]"}
        if token is not None:
            _model.reset(token)
        run["end_time"] = datetime.now(UTC)
        meta["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
        meta["outcome"] = "error" if "error" in run else "ok"


def mark(stage, start):
    root = _current.get()
    if root and stage in {"model", "mcp", "policy_search", "deberta", "minilm"}:
        root["events"].append(
            dict(
                name=stage,
                time=datetime.now(UTC).isoformat(),
                kwargs={"elapsed_ms": round((perf_counter() - start) * 1000)},
            )
        )


def filtered(question):
    if CREDENTIAL.search(question):
        return "[private]"
    question = redact(question)
    if not question or re.search(
        r"(?i)@|https?://|[a-z0-9_+/=-]{20,}|\b(?:secret|bearer|token|api[ _-]?key|"
        r"passcode|pin|otp|credentials?|my name is|ssn)\b|"
        r"\bpassword\b(?!\s*(?:[?.!]|$|reset\b|expire\b|policy\b))",
        question,
    ):
        question = "[private]"
    return re.sub(r"\d+", "[number]", question)


def browser_content(root, question, reply):
    if not root or root["name"] != "helpdesk.browser":
        return
    root["inputs"] = {"question": filtered(question)}
    # Monthly usage can be present in the answer even without a record object.
    answer = reply.answer
    if reply.record or reply.tool_calls:
        answer = " ".join(
            ["[private leave record]", *(s.excerpt for s in reply.sources)]
        )
    root["outputs"] = {"answer": redact(answer)}


def step():
    return _step.get() if _details.get() else None


def documents(hits):
    return [
        dict(
            section_id=h.section_id,
            title=redact(h.title),
            heading=redact(h.heading),
            text=redact(h.text),
            version=h.version,
            effective=h.effective.isoformat(),
            similarity=float(h.score),
        )
        for h in hits
    ]


def model_input(data, kind):
    run = step()
    if run is None:
        return
    fields = {"response_schema": kind.__name__}
    for key in ("question", "policy_question", "original_request", "search_focus"):
        if data.get(key):
            fields[key] = filtered(data[key])
    if "candidates" in data:
        fields["candidates"] = {k: redact(v) for k, v in data["candidates"].items()}
    if "section" in data:
        fields.update(section_id=data["section_id"], section=redact(data["section"]))
    run["inputs"] = fields


def model_output(result):
    run = step()
    if run is None:
        return
    fields = result.model_dump(mode="json", include={"route", "section_id"})
    if hasattr(result, "requested_fact"):
        fields["requested_fact"] = filtered(result.requested_fact)
    if run["name"] == "generation":
        # The proposed text is untrusted until the grounding check completes.
        fields["status"] = "proposal received"
    run["outputs"] = fields


def export(event):
    import json

    root = event.pop("events")
    root["extra"]["metadata"]["outcome"] = event["status"]
    root["extra"]["metadata"].update(event)
    if event["status"] == "unavailable":
        root["error"] = "unavailable"
    TRACE_DIR.mkdir(exist_ok=True, parents=True)
    (TRACE_DIR / f"{root['id']}.json").write_text(
        json.dumps(root, default=datetime.isoformat), encoding="utf-8"
    )
    if os.getenv("LANGSMITH_API_KEY"):
        publish(root)


def publish(root):
    show = root["name"] == "helpdesk.browser" and bool(root["inputs"])
    with closing(
        Client(
            hide_inputs=not show,
            hide_outputs=not show,
            auto_batch_tracing=False,
            omit_traced_runtime_info=True,
            timeout_ms=5000,
        )
    ) as client:
        parent = root.copy()
        children = parent.pop("child_runs")
        for run in [parent, *children]:
            if not show and run is not parent:
                run = dict(run, inputs={}, outputs={})
            client.create_run(
                project_name=os.getenv("LANGSMITH_PROJECT") or "goaified-demo", **run
            )


def emit(
    enabled,
    provider,
    route,
    elapsed_ms,
    status,
    tool_calls,
    sink=export,
    *,
    events=None,
):
    if not enabled:
        return
    try:
        event = dict(
            id=events["id"] if events else str(uuid4()),
            provider=provider
            if provider in {"ollama", "gemini", "sarvam"}
            else "unknown",
            route=route
            if route in {"policy", "mixed", "leave", "support", "guard", "ticket"}
            else "guard",
            elapsed_ms=elapsed_ms,
            status=status
            if status in {"answered", "refused", "unknown", "partial", "unavailable"}
            else "unknown",
            tool_calls=tool_calls,
            stage="final",
        )
        if events is not None:
            event["events"] = events
        sink(event)
    except Exception:
        logging.getLogger("helpdesk").warning("Trace export failed")


@contextmanager
def confirmed_ticket(settings, evaluation):
    enabled = settings.helpdesk_trace if evaluation else settings.helpdesk_browser_trace
    start = perf_counter()
    status = "unavailable"
    try:
        with (
            collect(
                enabled, evaluation, content=settings.helpdesk_trace_content
            ) as root,
            span("create_ticket"),
        ):
            run = step()
            if run:
                root["inputs"] = run["inputs"] = {"action": "confirm mock ticket"}
            yield
            status = "answered"
            if run:
                run["outputs"] = {"status": "confirmed"}
                root["outputs"] = run["outputs"]
    finally:
        if root and root["inputs"] and not root["outputs"]:
            root["outputs"] = {"status": "unavailable"}
        emit(
            enabled,
            settings.llm_provider,
            "ticket",
            round((perf_counter() - start) * 1000),
            status,
            1,
            events=root,
        )
