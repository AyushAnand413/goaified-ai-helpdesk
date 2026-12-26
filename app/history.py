"""Bounded, in-process conversation history for the fictional workspaces."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from secrets import token_urlsafe
from threading import Lock

from fastapi import HTTPException

from app.contracts import Reply, Ticket
from app.followups import resolve
from app.safety import CREDENTIAL, normalize, redact
from app.tickets import TicketStore


def display_question(text: str) -> str:
    """Only the display copy enters history, even when routing refused the input."""
    text = normalize(text)
    if len(text) > 1000:
        return "Question exceeds the length limit"
    return redact(CREDENTIAL.sub(r"\g<label>[private]", text))


def title(reply: Reply) -> str:
    if reply.ticket_draft:
        return reply.ticket_draft.summary
    if reply.record and reply.sources:
        policy = reply.sources[0].title
        if policy.lower().startswith("leave "):
            return "Leave balance & policy"
        return f"Leave balance & {policy}"
    if reply.record:
        return "My leave balance"
    if reply.sources:
        return reply.sources[0].heading
    if reply.status == "refused":
        return "Request declined"
    if reply.tool_calls:
        return "My leave usage"
    if reply.status == "answered":
        return reply.answer.rstrip(".")[:72]
    return "Helpdesk question"


@dataclass
class Turn:
    reply: Reply
    voice: bool
    at: datetime
    view: str
    ticket_id: str | None = None


@dataclass
class Conversation:
    id: str = field(default_factory=lambda: token_urlsafe(16))
    turns: list[Turn] = field(default_factory=list)
    title: str = ""


class Workspace:
    def __init__(self):
        self.chats: dict[str, Conversation] = {}
        self.tickets = TicketStore()
        self.lock = Lock()

    def check(self, chat: str | None):
        if chat is not None and chat not in self.chats:
            raise HTTPException(404, "This conversation is no longer available.")

    def resolve_question(self, chat: str | None, text: str) -> str | None:
        with self.lock:
            self.check(chat)
            last = self.chats[chat].turns[-1] if chat else None
            return resolve(
                text, last.reply if last else None, last.ticket_id if last else None
            )

    def add(self, chat: str | None, reply: Reply, voice: bool, view: str):
        with self.lock:
            self.check(chat)
            thread = self.chats.pop(chat) if chat else Conversation(title=title(reply))
            reply.conversation_id = thread.id
            thread.turns.append(Turn(reply, voice, datetime.now(UTC), view))
            thread.turns = thread.turns[-30:]
            self.chats[thread.id] = thread
            if len(self.chats) > 30:
                del self.chats[next(iter(self.chats))]

    def finish(self, token: str, ticket: Ticket | None):
        with self.lock:
            for chat in self.chats.values():
                for turn in chat.turns:
                    draft = turn.reply.ticket_draft
                    if draft and draft.token == token:
                        turn.ticket_id = ticket.id if ticket else None
                        turn.reply.ticket_draft = None
                        turn.reply.answer = (
                            f"Ticket {ticket.id} is open. {ticket.summary}."
                            if ticket
                            else "Draft cancelled. No ticket was created."
                        )

    @staticmethod
    def present(turn: Turn, view: str):
        reply = turn.reply.model_dump(mode="json")
        draft = turn.reply.ticket_draft
        if draft and (turn.view != view or draft.expires_at <= datetime.now(UTC)):
            reply.update(
                ticket_draft=None,
                answer="This draft is no longer available here. You can request a new ticket.",
            )
        return dict(**reply, voice=turn.voice, at=turn.at)

    def history(self, view: str):
        with self.lock:
            return dict(
                conversations=[
                    dict(
                        id=chat.id,
                        title=chat.title,
                        updated=chat.turns[-1].at,
                        turns=[self.present(t, view) for t in chat.turns],
                    )
                    for chat in reversed(self.chats.values())
                ],
                tickets=self.tickets.recent(),
            )
