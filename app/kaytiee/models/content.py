"""Content project aggregate: one piece of content moving through the review workflow."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from kaytiee.core.errors import InvalidTransitionError
from kaytiee.models.common import Market, Platform
from kaytiee.models.review import (
    ALLOWED_TRANSITIONS,
    HUMAN_ONLY_TARGETS,
    Actor,
    ActorKind,
    ReviewEvent,
    ReviewStatus,
)


class ContentProject(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    title: str = Field(min_length=1, max_length=300)
    product_id: str | None = None
    market: Market
    platforms: list[Platform] = Field(min_length=1)
    status: ReviewStatus = ReviewStatus.DRAFT
    history: list[ReviewEvent] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def can_transition_to(self, target: ReviewStatus) -> bool:
        return target in ALLOWED_TRANSITIONS[self.status]

    def transition_to(self, target: ReviewStatus, actor: Actor, note: str | None = None) -> None:
        """Move to `target`, enforcing the workflow graph and human-only decisions."""
        if not self.can_transition_to(target):
            raise InvalidTransitionError(
                f"Cannot move content {self.id} from {self.status} to {target}"
            )
        if target in HUMAN_ONLY_TARGETS and actor.kind is not ActorKind.HUMAN:
            raise InvalidTransitionError(f"Only a human operator may set status {target}")
        if target is ReviewStatus.CHANGES_REQUESTED and not note:
            raise InvalidTransitionError("Requesting changes requires a note explaining why")
        self.history.append(
            ReviewEvent(from_status=self.status, to_status=target, actor=actor, note=note)
        )
        self.status = target

    @property
    def is_approved_for_publishing(self) -> bool:
        return self.status is ReviewStatus.APPROVED
