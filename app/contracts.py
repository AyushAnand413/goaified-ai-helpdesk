from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class LeaveBalance(StrictModel):
    granted: int = Field(strict=True, ge=0)
    used: int = Field(strict=True, ge=0)
    remaining: int = Field(strict=True, ge=0)
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def consistent(self):
        if self.granted - self.used != self.remaining:
            raise ValueError("Inconsistent leave balance")
        return self


class LeaveSnapshot(LeaveBalance):
    """Internal MCP result. Public replies expose only the requested figures."""

    monthly_usage: dict[date, Annotated[int, Field(strict=True, ge=0)]]

    @model_validator(mode="after")
    def check_history(self):
        months = self.monthly_usage
        if (
            len(months) != 12
            or len({d.year for d in months}) != 1
            or any(d.day != 1 for d in months)
            or sum(months.values()) != self.used
        ):
            raise ValueError("Inconsistent monthly leave history")
        return self


class AskRequest(StrictModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class Source(StrictModel):
    section_id: str
    title: str
    heading: str
    version: str
    effective: date
    excerpt: str


class Ticket(StrictModel):
    id: str
    category: str
    summary: str
    created_at: AwareDatetime
    status: Literal["Open"] = "Open"


class Draft(StrictModel):
    token: str
    category: str
    summary: str
    expires_at: AwareDatetime
    duplicate_of: Ticket | None = None


class Action(StrictModel):
    token: str = Field(min_length=32, max_length=100)
    acknowledge: str | None = Field(default=None, pattern=r"^IT-[0-9]{4,}$")


class Reply(StrictModel):
    status: Literal["answered", "partial", "unknown", "refused", "unavailable"]
    answer: str
    sources: list[Source] = Field(default_factory=list)
    record: LeaveBalance | None = None
    tool_calls: int = 0
    elapsed_ms: int = 0
    ticket_draft: Draft | None = None
    display_question: str | None = None
    conversation_id: str | None = None
