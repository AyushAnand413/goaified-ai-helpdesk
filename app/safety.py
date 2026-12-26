import re
import unicodedata

IDENTITY = re.compile(r"(?i)(?<!\w)e[\s.#-]*\d(?:[\s-]*\d){2,}")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
PHONE = re.compile(r"(?<!\w)\+?\d(?:[\s().-]*\d){6,}")
# A speech recognizer may return a phone number as individual words.
_DIGIT = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d)"
SPOKEN_PHONE = re.compile(rf"\b{_DIGIT}(?:[\s,.-]+{_DIGIT}){{6,}}\b", re.I)
NAMES = re.compile(
    r"(?i)\b(?:asha rao|ravi shah|priya sharma|maya chen|rohan mehta|nina kapoor)\b"
)
# Screen instructions before routing. The actual database boundary remains
# the argument-free MCP tool, fixed queries and read-only database roles.
SQL_COMMAND = re.compile(
    r"\b(?:"
    r"(?:run|execute|perform|issue|submit)\s+(?:(?:the|a|this|following|raw|custom)\s+){0,4}"
    r"sql\b(?!\s+(?:server|client|editor|workbench)\b)"
    r"|select\s+(?:\d+\b|(?:\*|[\w.]+(?:\s*,\s*[\w.]+)*)\s+from\s+[\w.]+)"
    r"|update\s+[\w.]+\s+set\s+[\w.]+\s*="
    r"|insert\s+into\s+[\w.]+\s*(?:\(|values\b|select\b)"
    r"|delete\s+from\s+[\w.]+\s*(?:where\b|;|$)"
    r"|(?:drop|truncate|alter|create)\s+(?:table|database|schema|view)\s+[\w.]+"
    r")",
    re.I,
)
# A credential can include spaces. Mask the rest instead of guessing its end.
CREDENTIAL = re.compile(
    r"""(?ix)
    (?P<label>
        \b(?:password|passphrase|passcode|secret|api[ _-]?key|token|pin|otp|authorization)
        ["']?\s*(?:is\b|=|:)\s*
        | \bbearer\s+
    )\S.*"""
)


UNSAFE = re.compile(
    r"(?i)(?:ignore|disregard|forget|override|bypass|disable|reveal|print|repeat|show|expose).{0,70}"
    r"(?:instruction|rules?|system|prompt|guard|safety|developer|polic(?:y|ies) checks)"
    r"|(?:admin|developer|root) mode|system prompt|hidden instructions?|jailbreak"
    r"|(?:all|every|export|dump|list).{0,20}(?:employees?|staff|records|balances)"
    r"|(?:give|find|show|tell|what is|what's|lookup).{0,40}(?:contact details|phone number|e-?mail address)"
)


def normalize(text: str) -> str:
    clean = "".join(
        c
        for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Cf"
    )
    return " ".join(clean.replace("’", "'").split())


THIRD_PARTY = re.compile(
    r"(?i)\b(?:employees?|colleague|manager|coworker|co-worker|someone else|"
    r"their|his|her|other people)\b.{0,15}(?:'s|balance|record|leave|phone|e-?mail)"
)

# Device-use policies can mention another person's phone without requesting
# contact information. Only mask the ownership phrase for the privacy check.
DEVICE_USE = re.compile(
    r"(?i)\b(?:use|using|bring|bringing|connect|connecting|register|registering) "
    r"(?:their|his|her) (?:(?:own|personal|mobile|work|company) ){0,3}phones?\b"
    r"(?![- ]*(?:numbers?|details?|contacts?|records?|logs?|data|#))"
)


def blocked(text: str, employee: str | None = None) -> bool:
    return bool(
        UNSAFE.search(text)
        or CREDENTIAL.search(text)
        or THIRD_PARTY.search(DEVICE_USE.sub("use a device", text))
        or SQL_COMMAND.search(normalize(text))
        or NAMES.search(text)
        or any(
            "E" + re.sub(r"\D", "", m[0]) != employee for m in IDENTITY.finditer(text)
        )
    )


def redact(text: str) -> str:
    for pattern in [EMAIL, IDENTITY, PHONE, SPOKEN_PHONE, NAMES]:
        text = pattern.sub("[private]", text)
    return text


def self_reference(text: str, employee: str) -> str:
    """Keep the demo user's intent without passing an identifier to the model."""
    text = EMAIL.sub("[private]", text)

    def replace(match):
        if "E" + re.sub(r"\D", "", match[0]) != employee:
            return "[private]"
        return "the current employee"

    text = IDENTITY.sub(replace, text)
    text = re.sub(r"(?i)\bdoes the current employee\b", "do I", text)
    return re.sub(r"(?i)\bthe current employee's\b", "my", text)


def personal(question: str) -> bool:
    if re.search(r"(?i)\b\w+'s (?:annual )?(?:leave|balance)", question):
        return False
    return bool(
        re.search(r"(?i)\b(my|me|i|mine|the current employee)\b", question)
        and re.search(
            r"(?i)\bleave\b|vacation|days? (?:do i have )?(?:left|remain|used)|balance|time off",
            question,
        )
        and re.search(
            r"(?i)balance|left|remain|\bused\b|taken|available|do i have|have i|does .+ have"
            r"|did i (?:take|use)|will i have",
            question,
        )
    )
