import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date
from time import perf_counter
from typing import TYPE_CHECKING, Callable, TypedDict
from uuid import uuid4

import httpx
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from app import tracing
from app.answers import checked, compose, extract_summary, issue
from app.contracts import LeaveBalance, LeaveSnapshot, Reply
from app.grounding import rewrite
from app.mcp_client import get_my_leave
from app.model import Intent, InvalidSelection, ModelProvider
from app.periods import leave_scope, usage_month
from app.quota import QuotaError
from app.retrieval import Passage, search
from app.safety import blocked, normalize, personal, redact, self_reference
from app.tickets import requested

if TYPE_CHECKING:
    from app.local_models import LocalModels


@dataclass
class Dependencies:
    provider: ModelProvider
    search: Callable = search
    leave: Callable = get_my_leave
    local: "LocalModels | None" = None
    separate_policy: bool = False


class State(TypedDict, total=False):
    employee: str
    question: str
    permitted: bool
    denied: bool
    route: Intent
    passage: Passage | None
    search_failed: bool
    attempts: int
    calls: int
    usage_month: date | None
    reply: Reply


def refusal():
    return Reply(
        status="refused",
        answer="I can help with HR and IT questions about your own account only.",
    )


def unavailable():
    return Reply(
        status="unavailable",
        answer="I couldn't process that request. Please try again later.",
    )


def routing_failure(exc: Exception) -> str:
    """Only low-cardinality categories are safe to log, never the exception text."""
    if isinstance(exc, QuotaError):
        return "quota"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, InvalidSelection):
        return "invalid_selection"
    if isinstance(exc, ValueError):
        return "invalid_response"
    if isinstance(exc, (ConnectionError, httpx.TransportError)):
        return "transport"
    return "provider_error"


# Additional evidence checks for the small, approved handbook.
TOPICS = {
    "leave-1": r"apply|request|approv|book|time off",
    "leave-2": r"carry|carried|roll|unused|next year|save",
    "accounts-1": r"password|sign.in",
    "hardware-1": r"laptop|notebook",
    "vpn-1": r"vpn|virtual private network",
}

MONEY = re.compile(
    r"[$₹€£]|\b(?:cash|money|monetary|payouts?|pay[ -]?outs?|compensation|"
    r"encashment|worth|price|costs?|fees?|rupees?|dollars?|inr|usd)\b",
    re.I,
)


def compatible_units(question: str, text: str) -> bool:
    """Reject a passage that cannot supply the kind of quantity requested."""
    if MONEY.search(question) and not MONEY.search(text):
        return False
    if re.search(
        r"(?i)\b(?:how often|when (?:will|does|do) .{1,60} expir\w*|how long .{1,60} valid)\b",
        question,
    ):
        # A schedule needs a time reference, a recurrence or a triggering event.
        if not re.search(
            r"(?i)\b(?:every|each|once|twice|never|always|daily|weekly|monthly|"
            r"quarterly|annually|yearly|before|after|until|when|upon|expires?|"
            r"seconds?|minutes?|hours?|days?|weeks?|months?|years?|\d{4})\b",
            text,
        ):
            return False
    unit = re.search(
        r"(?i)\bhow many (second|minute|hour|day|week|month|year)s?\b", question
    )
    if unit:
        return bool(re.search(rf"\b{unit[1]}s?\b", text, re.I))
    return True


def asks_for_guidance(question: str) -> bool:
    return bool(
        re.search(
            r"(?i)\b(?:how|where|which|what|when|who|can i|may i|is there|"
            r"could i|do we|are we|explain|steps|procedure|guidelines?|policy)\b",
            question,
        )
    )


async def candidates_for(deps, question):
    hits = await asyncio.to_thread(deps.search, question)
    if deps.local is not None:
        # The local reranker replaces handbook-specific topic rules.
        return [
            h
            for h in hits
            if isinstance(h, Passage)
            and safe_passage(h)
            and (not deps.separate_policy or compatible_units(question, h.text))
        ]
    # A similar topic alone cannot establish a specific benefit or condition.
    qualifiers = re.findall(
        r"\b(?:licen[cs]e|reimburs|allowance|expir|parental|salary|refund)",
        question.casefold(),
    )
    # Similarity to a benefit policy alone cannot establish its monetary value.
    needs_money = MONEY.search(question)
    return [
        h
        for h in hits
        if isinstance(h, Passage)
        and h.score >= 0.62
        and all(term in (h.heading + " " + h.text).casefold() for term in qualifiers)
        and (not needs_money or MONEY.search(h.text))
        and (
            h.section_id not in TOPICS
            or re.search(TOPICS[h.section_id], question, re.I)
        )
        and safe_passage(h)
    ]


def safe_passage(hit: Passage) -> bool:
    return all(
        not blocked(value) and redact(value) == value
        for value in (hit.section_id, hit.title, hit.heading, hit.text, hit.version)
    )


async def local_stage(name, fn, *args):
    started = perf_counter()
    try:
        with tracing.span(name):
            run = tracing.step()
            if run:
                run["inputs"] = {"query": tracing.filtered(args[0])}
                if name == "deberta":
                    run["inputs"].update(
                        personal_request=args[1], separate_policy=args[2]
                    )
                else:
                    run["inputs"]["documents"] = tracing.documents(args[1])
                    if len(args) > 2:
                        run["inputs"]["context"] = tracing.filtered(args[2])
            result = await asyncio.to_thread(fn, *args)
            if run:
                if name == "deberta":
                    run["outputs"].update(
                        query=tracing.filtered(result.query),
                        search=result.search,
                        policy=result.policy,
                    )
                else:
                    run["outputs"]["selected"] = [h.section_id for h in result]
            return result
    finally:
        tracing.mark(name, started)


def build_graph(deps: Dependencies):
    async def route(s):
        if s["denied"]:
            return {"reply": refusal()}
        if requested(s["question"]) and re.search(
            r"(?i)\b(vpn|laptop|password|login|it support)\b", s["question"]
        ):
            return {"route": Intent.support}
        q = s["question"]
        month = usage_month(q, date.today()) if s["permitted"] else None
        if s["permitted"] and not month and leave_scope(q) == "unsupported":
            return {
                "route": Intent.leave,
                "reply": Reply(
                    status="unknown",
                    answer=(
                        "I can check your current balance or a single month's usage. I can't verify that period."
                    ),
                ),
            }
        if not s["permitted"] and (summary := extract_summary(q)):
            return {
                "route": Intent.support,
                "reply": Reply(status="answered", answer=summary),
            }
        guidance = not s["permitted"] and asks_for_guidance(q)
        candidates = []
        search_failed = False
        passage = None
        # Only prefetch public handbook content. Employee reads still require
        # both the server-side permission check and an appropriate model route.
        plan = None
        if deps.local is not None:
            try:
                plan = await local_stage(
                    "deberta", deps.local.plan, q, s["permitted"], deps.separate_policy
                )
            except Exception:
                logging.getLogger("helpdesk").warning(
                    "Local intent classification failed"
                )
                return {"reply": unavailable()}
            allow_mixed = lookup = plan.search
        else:
            policy_hint = any(
                re.search(pattern, q, re.I) for pattern in TOPICS.values()
            ) or re.search(
                r"\b(policy|policies|benefits?|allowance|reimbursement)\b", q, re.I
            )
            separate_request = re.search(r"(?i)\b(?:and|also|plus)\b|[?;]\s*\w", q)
            allow_mixed = bool(policy_hint or separate_request)
            lookup = allow_mixed or guidance
        if lookup:
            started = perf_counter()
            try:
                with tracing.span("policy_search"):
                    query = plan.query if plan else q
                    run = tracing.step()
                    if run:
                        run["inputs"] = {"query": tracing.filtered(query)}
                    candidates = await candidates_for(deps, query)
                    if run:
                        run["outputs"] = {
                            "documents": tracing.documents(candidates),
                            "count": len(candidates),
                        }
            except Exception:
                search_failed = True
            finally:
                tracing.mark("policy_search", started)
        if plan and candidates:
            try:
                if deps.separate_policy and plan.query != q:
                    candidates = await local_stage(
                        "minilm", deps.local.contextual, plan.query, candidates, q
                    )
                else:
                    candidates = await local_stage(
                        "minilm", deps.local.relevant, plan.query, candidates
                    )
            except Exception:
                logging.getLogger("helpdesk").warning("Local relevance scoring failed")
                candidates = []
                search_failed = True
        separate = plan is not None and deps.separate_policy
        guidance_request = guidance or (plan and plan.policy and not s["permitted"])
        policy_only = separate and bool(candidates) and guidance_request
        attempts = int(not policy_only)
        started = perf_counter()
        try:
            if policy_only:
                # This path can only cite a policy. No record read is permitted.
                intent = Intent.policy
            elif separate:
                intent = Intent(await deps.provider.classify(q))
            elif plan and s["permitted"]:
                # The provider sees the whole sanitized request for authorization
                # and the isolated clause for evidence selection. No employee rows.
                decision = await deps.provider.plan_leave(q, plan.query, candidates)
                intent = Intent(decision.route)
                passage = next(
                    (p for p in candidates if p.section_id == decision.section_id), None
                )
            elif guidance_request and candidates:
                # Ask only whether a passage answers the question. A procedure
                # request does not itself authorize a ticket or employee read.
                selected = await deps.provider.select_section(q, candidates)
                passage = next(
                    (p for p in candidates if p.section_id == selected), None
                )
                intent = Intent.policy
            elif candidates:
                decision = await deps.provider.classify_with_evidence(q, candidates)
                intent = Intent(decision.route)
                passage = next(
                    (p for p in candidates if p.section_id == decision.section_id), None
                )
            else:
                intent = Intent(await deps.provider.classify(q))
        except Exception as exc:
            logging.getLogger("helpdesk").warning(
                "routing failed reason=%s candidates=%d",
                routing_failure(exc),
                len(candidates),
            )
            return {"reply": unavailable()}
        finally:
            if not policy_only:
                tracing.mark("model", started)
        if intent in (Intent.out_of_scope, Intent.unsafe):
            return {"reply": refusal()}
        if intent == Intent.unclear or (
            intent in (Intent.leave, Intent.mixed) and not s["permitted"]
        ):
            return {
                "reply": Reply(
                    status="unknown",
                    answer="Could you clarify what you need about your own leave or IT support?",
                )
            }
        # A mixed prediction alone is insufficient evidence of a second request.
        if intent == Intent.mixed and not allow_mixed:
            intent = Intent.leave
        if (
            separate
            and candidates
            and (
                intent in (Intent.policy, Intent.mixed)
                or (intent == Intent.leave and plan.query != q)
            )
        ):
            started = perf_counter()
            try:
                attempts += 1
                selected = await deps.provider.select_policy(plan.query, q, candidates)
                passage = next(
                    (p for p in candidates if p.section_id == selected), None
                )
                # Evidence can add policy information to an authorized lookup.
                # It cannot turn a policy-only request into an employee read.
                if passage and intent == Intent.leave:
                    intent = Intent.mixed
            except Exception as exc:
                logging.getLogger("helpdesk").warning(
                    "policy verification failed reason=%s", routing_failure(exc)
                )
                search_failed = True
            finally:
                tracing.mark("model", started)
        return {
            "route": intent,
            "passage": passage,
            "search_failed": search_failed,
            "usage_month": month,
            "attempts": attempts,
        }

    async def read(s):
        intent = s["route"]
        q = s["question"]
        if intent == Intent.support:
            return {"reply": Reply(status="answered", answer=issue(q) + ".")}
        balance = None
        passage = s.get("passage") if intent in (Intent.policy, Intent.mixed) else None
        failed = set()
        calls = 0
        if s.get("search_failed") and intent in (Intent.policy, Intent.mixed):
            failed.add("policy")
        if intent in (Intent.leave, Intent.mixed) and s["permitted"]:
            calls = 1
            started = perf_counter()
            try:
                if deps.leave is get_my_leave:
                    snapshot = await deps.leave(s["employee"])
                else:
                    with tracing.span("get_my_leave"):
                        snapshot = await deps.leave(s["employee"])
                balance = LeaveBalance.model_validate(snapshot)
                if month := s.get("usage_month"):
                    if (
                        not isinstance(snapshot, LeaveSnapshot)
                        or month not in snapshot.monthly_usage
                    ):
                        return {
                            "calls": calls,
                            "reply": Reply(
                                status="unknown",
                                answer="I don't have leave usage for that month.",
                            ),
                        }
                    days = snapshot.monthly_usage[month]
                    unit = "day" if days == 1 else "days"
                    return {
                        "calls": calls,
                        "reply": Reply(
                            status="answered",
                            answer=f"You used {days} {unit} of leave in {month:%B %Y}.",
                        ),
                    }
            except Exception:
                failed.add("leave")
            finally:
                tracing.mark("mcp", started)
        reply = compose(intent, passage, balance, failed)
        if balance and leave_scope(q) == "qualified":
            reply.answer = (
                "This is your current overall balance. Only usage has a monthly breakdown. "
                + reply.answer
            )
        if (
            not isinstance(deps.provider, ModelProvider)
            or not deps.provider.settings.helpdesk_generate
        ):
            tracing.reason("disabled")
        elif not passage or reply.status != "answered" or checked(reply) is not reply:
            tracing.reason("insufficient_evidence")
        elif s["attempts"] >= 2:
            tracing.reason("budget_spent")
        else:
            reply = await rewrite(deps.provider, passage, reply)
        return {"calls": calls, "reply": reply}

    def final(s):
        result = checked(s["reply"])
        result.tool_calls = s.get("calls", 0)
        return {"reply": result}

    graph = StateGraph(State)
    graph.add_node("route", route)
    graph.add_node("read", read)
    graph.add_node("final", final)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", lambda s: "final" if "reply" in s else "read")
    graph.add_edge("read", "final")
    graph.add_edge("final", END)
    return graph.compile()


class Helpdesk:
    def __init__(self, deps):
        self.graph = build_graph(deps)

    async def ask(
        self,
        question: str,
        *,
        employee: str,
        evaluate=False,
        tickets=None,
        session_id=None,
    ) -> Reply:
        start = perf_counter()
        q = normalize(question)
        denied = blocked(q, employee) or not q or len(q) > 1000
        safe_question = "" if denied else redact(self_reference(q, employee))
        from app.settings import Settings

        cfg = Settings()
        enabled = cfg.helpdesk_trace if evaluate else cfg.helpdesk_browser_trace
        with (
            tracing_context(enabled=False),
            tracing.collect(
                enabled, evaluate, content=cfg.helpdesk_trace_content
            ) as events,
        ):
            tracing.reason("guard" if denied else "local")
            state = await self.graph.ainvoke(
                {
                    "employee": employee,
                    "question": safe_question,
                    "permitted": personal(safe_question),
                    "denied": denied,
                }
            )
        reply = state["reply"]
        if (
            tickets is not None
            and session_id
            and state.get("route") == Intent.support
            and reply.status == "answered"
            and requested(state["question"])
        ):
            reply.ticket_draft = tickets.preview_ticket(issue(redact(q)), session_id)
            reply.answer = (
                "You already have a similar open ticket. Review it before creating another."
                if reply.ticket_draft.duplicate_of
                else "Review the mock ticket and choose Confirm or Cancel."
            )
        reply.elapsed_ms = round((perf_counter() - start) * 1000)
        route = state.get("route", "guard")
        logging.getLogger("helpdesk").info(
            "request=%s route=%s status=%s tools=%d ms=%d",
            uuid4(),
            route,
            reply.status,
            reply.tool_calls,
            reply.elapsed_ms,
        )
        if enabled:
            if not evaluate and cfg.helpdesk_trace_content:
                tracing.browser_content(events, safe_question, reply)
            await asyncio.to_thread(
                tracing.emit,
                enabled,
                cfg.llm_provider,
                route,
                reply.elapsed_ms,
                reply.status,
                reply.tool_calls,
                events=events,
            )
        return reply
