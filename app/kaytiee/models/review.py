"""Content review workflow: allowed state transitions and the human-approval rule."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ReviewStatus(StrEnum):
    DRAFT = "draft"
    RESEARCHING = "researching"
    PROCESSING = "processing"
    READY_FOR_REVIEW = "ready_for_review"
    CHANGES_REQUESTED = "changes_requested"
    APPROVED = "approved"
    PUBLISHED = "published"
    FAILED = "failed"


S = ReviewStatus
ALLOWED_TRANSITIONS: dict[ReviewStatus, frozenset[ReviewStatus]] = {
    S.DRAFT: frozenset({S.RESEARCHING, S.PROCESSING, S.FAILED}),
    S.RESEARCHING: frozenset({S.DRAFT, S.PROCESSING, S.FAILED}),
    S.PROCESSING: frozenset({S.READY_FOR_REVIEW, S.FAILED}),
    S.READY_FOR_REVIEW: frozenset({S.APPROVED, S.CHANGES_REQUESTED}),
    S.CHANGES_REQUESTED: frozenset({S.DRAFT, S.RESEARCHING, S.PROCESSING}),
    # Approval can be revoked; publishing is only reachable from APPROVED.
    S.APPROVED: frozenset({S.PUBLISHED, S.CHANGES_REQUESTED}),
    S.PUBLISHED: frozenset(),
    S.FAILED: frozenset({S.DRAFT, S.RESEARCHING, S.PROCESSING}),
}

# Decisions that only a human operator may make.
HUMAN_ONLY_TARGETS: frozenset[ReviewStatus] = frozenset(
    {S.APPROVED, S.CHANGES_REQUESTED, S.PUBLISHED}
)


class ActorKind(StrEnum):
    HUMAN = "human"
    SYSTEM = "system"


class Actor(BaseModel):
    kind: ActorKind
    name: str = Field(min_length=1, max_length=100)


class ReviewEvent(BaseModel):
    from_status: ReviewStatus
    to_status: ReviewStatus
    actor: Actor
    note: str | None = Field(default=None, max_length=2000)
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
