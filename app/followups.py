"""Resolve a short follow-up from one authorized turn, never from transcript text."""

import calendar
import re

from app.contracts import Reply
from app.safety import blocked, normalize

MONTH = (
    r"(?:(?:this|last|previous) month|(?:"
    + "|".join(calendar.month_name[1:])
    + r")(?: \d{4})?)"
)
USAGE = re.compile(
    r"how (?:many(?: days)?|much) (?:did i (?:use|take)|have i (?:already )?(?:used|taken))"
    rf"(?: (?:in )?({MONTH}))?",
    re.I,
)
BALANCE = re.compile(
    r"how (?:many(?: days)?|much) (?:do i have left|(?:are|is) left|remain(?:s)?)"
)
CARRY = re.compile(
    r"how (?:many(?: days)?|much) (?:of (?:it|that|them) )?can i carry (?:over|forward)"
)
PERIOD = re.compile(rf"(?:what|how) about ({MONTH})", re.I)


def resolve(text: str, previous: Reply | None, ticket_id: str | None) -> str | None:
    """Return the original, an explicit request, or None when context is missing."""
    clean = normalize(text)
    # Let the graph handle invalid input before any shorthand can replace it.
    if len(clean) > 1000 or blocked(clean):
        return text
    q = clean.lower().rstrip("?.!").removeprefix("and ")
    if q in {
        "what's its status",
        "what is its status",
        "is it still open",
        "what about that ticket",
    }:
        return f"Status of {ticket_id}" if ticket_id else None

    leave = (
        previous is not None
        and previous.status == "answered"
        and (
            previous.record is not None
            or previous.tool_calls
            or any(s.section_id.startswith("leave-") for s in previous.sources)
        )
    )
    if BALANCE.fullmatch(q):
        return "How much leave do I have left?" if leave else None
    if CARRY.fullmatch(q):
        return "How much leave can I carry over?" if leave else None
    usage = USAGE.fullmatch(q)
    period = PERIOD.fullmatch(q)
    if usage or period:
        if not leave or (
            period and (not previous.tool_calls or previous.record is not None)
        ):
            return None
        month = (usage or period)[1]
        when = ""
        if month:
            when = " " + month if month.endswith("month") else " in " + month.title()
        return f"How much leave have I used{when}?"
    return text
