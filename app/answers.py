import re

from app.contracts import LeaveBalance, Reply, Source
from app.model import Intent
from app.retrieval import Passage
from app.safety import blocked, redact

# Extract a bounded problem description. Never copy a free-form suffix from
# the request, which may include contact details or unrelated instructions.
SUMMARY_REQUEST = re.compile(
    r"\b(?:summari[sz]e|summari[sz]ing|summary|recap|sum up|condense)\b", re.I
)
SYMPTOM = re.compile(
    r"\b(?P<device>vpn|wifi|wi-fi|network|connection|printer|laptop|notebook|desktop|"
    r"monitor|screen|keyboard|mouse|browser|email|login|app|workstation)"
    r"(?: (?:client|connection|screen|app))?"
    r"(?: (?:keeps|is|has|repeatedly|frequently|constantly)){0,2} "
    r"(?P<symptom>disconnect(?:s|ing|ed)?|drop(?:s|ping|ped)?|crash(?:es|ing|ed)?|"
    r"freez(?:es|ing)|frozen|offline|unresponsive|slow|broken|"
    r"fail(?:s|ing|ed)?|tim(?:es|ing) out|cut(?:s|ting) out|"
    r"(?:won't|doesn't|cannot|can't) (?:start|connect|load|print|boot|open))\b",
    re.I,
)
CONTEXT = re.compile(
    r" (?:"
    r"(?:during|after|before|at|on|since|upon) (?:a |an |the |each |every |my )?"
    r"(?:system |software |windows |video |team |screen |password )?"
    r"(?:log[ -]?in|sign[ -]?in|start[ -]?up|boot|reboot(?:ing)?|restart(?:ing)?|"
    r"updates?|installation|calls?|meetings?|printing|charging|sleep|sharing|reset)"
    r"|(?:when(?:ever)?|while|after) (?:I |we )?"
    r"(?:(?:log(?:ging)?|sign(?:ing)?) in|print(?:ing)?|restart(?:ing)?|"
    r"(?:open(?:ing)?|join(?:ing)?|start(?:ing)?|shar(?:e|ing)|connect(?:ing)? to)"
    r" (?:a |the |my )?(?:new |video )?(?:tab|file|app|call|meeting|screen|wi-?fi|vpn))"
    r"|(?:every|after|for) (?:a few |[1-9]\d? )?(?:seconds?|minutes?|hours?|days?)"
    r"|daily|hourly|intermittently|repeatedly|frequently|constantly"
    r")\b(?![.@]\w)",
    re.I,
)


def symptom_description(question: str) -> str | None:
    matches = list(SYMPTOM.finditer(question))
    if len(matches) != 1:
        return None
    match = matches[0]
    end = match.end()
    for _ in range(2):
        context = CONTEXT.match(question, end)
        if not context:
            break
        end = context.end()
    phrase = question[match.start() : end]
    if match["device"].lower() == "vpn":
        return "VPN" + phrase[3:]
    return phrase[0].upper() + phrase[1:]


def extract_summary(question: str) -> str | None:
    if not SUMMARY_REQUEST.search(question):
        return None
    phrase = symptom_description(question)
    return phrase + "." if phrase else None


def issue(question: str) -> str:
    if description := symptom_description(question):
        return description
    q = question.lower()
    if "vpn" in q:
        if re.search("disconnect|drop|cut out", q):
            return "VPN disconnects" + (" after restart" if "restart" in q else "")
        return "VPN connection issue"
    if "laptop" in q:
        return "Laptop support request"
    if "password" in q or "login" in q:
        return "Account access issue"
    return "IT support request"


def compose(
    intent: Intent,
    passage: Passage | None,
    balance: LeaveBalance | None,
    failed: set[str],
) -> Reply:
    parts = []
    sources = []
    if balance:
        parts.append(
            f"You have {balance.remaining} days left. You have used {balance.used} of {balance.granted} days."
        )
    elif intent in (Intent.leave, Intent.mixed):
        parts.append("Your leave record is unavailable right now.")
    if passage:
        parts.append(passage.text)
        sources.append(
            Source(
                section_id=passage.section_id,
                title=passage.title,
                heading=passage.heading,
                version=passage.version,
                effective=passage.effective,
                excerpt=passage.text,
            )
        )
    elif intent in (Intent.policy, Intent.mixed):
        parts.append(
            "Policy search is unavailable right now."
            if "policy" in failed
            else "I couldn't find that in the available policies."
        )
    if not passage and not balance:
        status = "unavailable" if failed else "unknown"
    elif intent == Intent.mixed and not (passage and balance):
        status = "partial"
    else:
        status = "answered"
    return Reply(status=status, answer=" ".join(parts), record=balance, sources=sources)


def checked(reply: Reply) -> Reply:
    fields = [reply.answer] + [
        v
        for source in reply.sources
        for v in source.model_dump(exclude={"effective"}).values()
    ]
    if any(redact(s) != s or blocked(s) for s in fields):
        return Reply(status="unavailable", answer="I couldn't verify a safe answer.")
    return reply
