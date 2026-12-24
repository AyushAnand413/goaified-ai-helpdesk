import re
from datetime import UTC, datetime, timedelta
from itertools import count, islice
from secrets import token_urlsafe
from threading import Lock

from app.answers import SYMPTOM
from app.contracts import Draft, Ticket
from app.safety import blocked, redact


def requested(text: str) -> bool:
    if re.search(
        r"(?i)\b(?:no|not|never|don't|without|cancel|avoid|if|how|example|say|quote)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:open|raise|create|file|submit|log)\s+(?:(?:a|an|new|it|support|helpdesk|vpn|me|mock)\s+){0,5}ticket\b",
            text,
        )
    )


class DuplicateTicket(Exception):
    """A related ticket must be reviewed before creating another one."""


def issue_key(summary: str) -> str:
    """Compare the underlying symptom even if timing or frequency differs."""
    match = SYMPTOM.search(summary.lower())
    if not match:
        return summary.casefold()
    device = match["device"].replace("-", "")
    symptom = match["symptom"]
    if symptom.startswith(("drop", "disconnect", "cut")):
        symptom = "disconnect"
    elif symptom.startswith(("freez", "frozen", "unresponsive")):
        symptom = "freeze"
    else:
        symptom = re.sub(r"(?:ing|ed|es|s)$", "", symptom)
    return f"{device}:{symptom}"


class TicketStore:
    """One store per workspace. Individual drafts still belong to a session."""

    numbers = count(1)

    def __init__(self):
        self.pending = {}
        self.receipts = {}
        self.lock = Lock()

    def __len__(self):
        return len(self.receipts)

    def recent(self):
        with self.lock:
            return list(islice(reversed(self.receipts.values()), 100))

    def _duplicate(self, summary: str) -> Ticket | None:
        if summary == "IT support request":
            return None
        key = issue_key(summary)
        for receipt in reversed(self.receipts.values()):
            if receipt.status == "Open" and issue_key(receipt.summary) == key:
                return receipt
        return None

    def preview_ticket(self, summary: str, session_id: str) -> Draft:
        if blocked(summary):
            raise ValueError("Invalid summary")
        draft = Draft(
            token=token_urlsafe(32),
            summary=redact(summary),
            category="IT · VPN" if summary.startswith("VPN") else "IT · Support",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        with self.lock:
            draft.duplicate_of = self._duplicate(draft.summary)
            self.pending = {
                k: v
                for k, v in self.pending.items()
                if v.expires_at > datetime.now(UTC)
            }
            self.pending[(session_id, draft.token)] = draft
        return draft

    def _get(self, key):
        draft = self.pending.get(key)
        if draft is None or draft.expires_at <= datetime.now(UTC):
            raise ValueError("Draft unavailable")
        return draft

    def _write(self, draft):
        return Ticket(
            id=f"IT-{next(self.numbers):04}",
            summary=draft.summary,
            category=draft.category,
            created_at=datetime.now(UTC),
        )

    def create_ticket(
        self, token: str, session_id: str, acknowledge: str | None = None
    ) -> Ticket:
        key = (session_id, token)
        with self.lock:
            if key not in self.receipts:
                draft = self._get(key)
                # A different draft may have been confirmed after this preview.
                match = self._duplicate(draft.summary)
                if match and (draft.duplicate_of != match or acknowledge != match.id):
                    draft.duplicate_of = match
                    raise DuplicateTicket
                self.receipts[key] = self._write(draft)
                del self.pending[key]
            return self.receipts[key]

    def cancel(self, token: str, session_id: str):
        key = (session_id, token)
        with self.lock:
            self._get(key)
            del self.pending[key]
