"""Calendar interpretation for leave queries, independent of model routing."""

import calendar
import re
from datetime import date, timedelta

CURRENT_PERIOD = re.compile(r"\b(?:this|current) (?:week|month|quarter|year)\b", re.I)
OTHER_PERIOD = re.compile(
    r"\b(?:(?:last|previous|past|next|following|coming) (?:\d+ )?(?:days?|weeks?|months?|quarters?|years?)"
    r"|yesterday|tomorrow|since|between|will i have|did i have|was my"
    r"|january|february|march|april|june|july|august|september|october|november|december"
    r"|(?:in|during|for|of|on) may|\d{4}|q[1-4])\b",
    re.I,
)


def usage_month(question: str, today: date) -> date | None:
    """Resolve only single-month usage. A balance or a date range needs different data."""
    question = re.sub(r"(?i)^may (?:i|we)\b", "", question)
    if re.search(r"\b\d{1,2}(?:st|nd|rd|th)?\b", question, re.I):
        return None
    if not re.search(r"(?i)\b(?:used|taken|did i (?:take|use))\b", question):
        return None
    if re.search(
        r"(?i)\b(?:from|since|between|before|after|until|through|and|or|balance|remaining|left|next|week|quarter|yesterday)\b",
        question,
    ):
        return None
    relative = re.findall(r"(?i)\b(this|current|last|previous) month\b", question)
    years = re.findall(r"\b\d{4}\b", question)
    names = re.findall(
        r"(?i)\b(" + "|".join(calendar.month_name[1:]) + r")\b", question
    )
    if len(relative) + len(names) != 1 or len(years) > 1:
        return None
    if relative:
        if years:
            return None
        first = today.replace(day=1)
        if relative[0].lower() in ("last", "previous"):
            return (first - timedelta(days=1)).replace(day=1)
        return first
    if re.search(r"(?i)\b(?:last|previous|following|coming|year)\b", question):
        return None
    year = int(years[0]) if years else today.year
    if not year:
        return None
    return date(year, list(calendar.month_name).index(names[0].title()), 1)


def leave_scope(question: str) -> str:
    """Check the record clause only. A rollover deadline belongs to policy."""
    scope = "current"
    for clause in re.split(r"(?i)\b(?:and|also)\b|[?;]", question):
        if not re.search(
            r"(?i)\b(balance|left|remaining|used|taken|available|take|use|have)\b",
            clause,
        ):
            continue
        # Permission to do something in a later period is a policy issue.
        # Never discard a date attached to an actual balance or usage lookup.
        if re.search(
            r"(?i)\b(?:(?:can|may|could|must|should)\s+(?:I|we)|(?:I|we)\s+(?:can|may|could|must|should))\s+(?:take|use)\b",
            clause,
        ) and not re.search(
            r"(?i)\b(?:balance|left|remaining|used|taken|available|have)\b", clause
        ):
            continue
        if OTHER_PERIOD.search(clause):
            return "unsupported"
        if CURRENT_PERIOD.search(clause):
            if re.search(r"(?i)\b(?:used|taken|take|use|spent)\b", clause):
                return "unsupported"
            scope = "qualified"
    return scope
