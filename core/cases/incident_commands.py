"""Human inputs only; no client-supplied lifecycle state or actor."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Evidence = Annotated[list[int], Field(min_length=1, max_length=20)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Declare(Command):
    command: Literal["declare"]
    lead: Name
    backup: Name
    due: AwareDatetime
    assets: Text
    impact: Text
    questions: Text
    evidence: Evidence


class Page(Command):
    command: Literal["page"]
    delivery: Literal["sent", "delivered", "failed", "unknown"]
    evidence: Evidence


class Accept(Command):
    command: Literal["accept", "accept_handoff"]


class Escalate(Command):
    command: Literal["escalate"]
    due: AwareDatetime
    delivery: Literal["sent", "delivered", "failed", "unknown"]
    evidence: Evidence


class ContainmentReview(Command):
    command: Literal["containment"]
    action_id: Name
    effect: Text
    approver: Name
    owner: Name
    due: AwareDatetime
    next_step: Text


class ManualVerification(Command):
    command: Literal["manual_verification"]
    action_id: Name
    evidence_id: int
    observation: Text


class Task(Command):
    command: Literal["task"]
    kind: Literal["remediation", "follow_up"]
    title: Annotated[Name, Field(max_length=100)]
    owner: Name
    due: AwareDatetime


class Complete(Command):
    command: Literal["complete"]
    task_id: int
    evidence: Evidence


class Criteria(Command):
    command: Literal["criteria"]
    service_owner: Name
    soc_reviewer: Name
    service_check: Text
    sources: Annotated[list[Name], Field(min_length=1, max_length=20)]
    activity: Text
    start: AwareDatetime
    end: AwareDatetime


class Check(Command):
    command: Literal["check"]
    role: Literal["service", "soc"]
    result: Literal["pass", "blocked", "fail"]
    evidence: Evidence
    reporting: Annotated[list[Name], Field(max_length=20)] = Field(default_factory=list)
    no_recurrence: bool = False
    observation: Text
    next_due: AwareDatetime | None = None
    next_step: Text | None = None


class Handoff(Command):
    command: Literal["handoff"]
    receiver: Name
    impact: Text
    questions: Text
    evidence: Evidence
    next_step: Text
    due: AwareDatetime


class Close(Command):
    command: Literal["close"]
    decision: Text
    final_impact: Text
    evidence: Evidence
    # The server's current preview, echoed only after the operator reviews it.
    reviewed: Annotated[str, Field(min_length=1, max_length=128)]


IncidentCommand = Annotated[
    Declare
    | Page
    | Accept
    | Escalate
    | ContainmentReview
    | ManualVerification
    | Task
    | Complete
    | Criteria
    | Check
    | Handoff
    | Close,
    Field(discriminator="command"),
]
