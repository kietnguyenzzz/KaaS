"""Permission management and human-in-the-loop execution approval for Kaytiee tools & skills.

Enforces three security tiers:
- READ_ONLY: Safe deterministic read/inspection operations inside workspace (never `.env`/secrets).
- API_COST_DRAFT: User-triggered AI generation and draft persistence under request/cost caps.
- PRODUCTION_ACTION: Production rendering, destructive edits, or external actions requiring
  explicit `ActorKind.HUMAN` approval. Auto-publishing remains strictly disabled.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from kaytiee.core.errors import InvalidTransitionError, UnsafePathError
from kaytiee.core.logging import get_logger
from kaytiee.core.paths import resolve_within
from kaytiee.models.review import Actor, ActorKind

log = get_logger("core.permissions")

_FORBIDDEN_FILE_NAMES = frozenset({".env", "credentials.json", "id_rsa", "id_ed25519"})
_FORBIDDEN_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx"})


class PermissionTier(StrEnum):
    READ_ONLY = "read_only"
    API_COST_DRAFT = "api_cost_draft"
    PRODUCTION_ACTION = "production_action"


class ApprovalDecision(BaseModel):
    action: str = Field(min_length=1, max_length=120)
    tier: PermissionTier
    allowed: bool
    actor_kind: ActorKind
    actor_name: str
    reason: str
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PermissionManager:
    """Central security policy guard for Skills, internal tools, and workspace file access."""

    def __init__(self, workspace_root: Path, *, allow_auto_publish: bool = False) -> None:
        self._workspace_root = workspace_root.resolve()
        self._allow_auto_publish = allow_auto_publish
        self._audit_log: list[ApprovalDecision] = []

    @property
    def audit_log(self) -> list[ApprovalDecision]:
        return list(self._audit_log)

    def assert_safe_workspace_path(self, target: str | Path) -> Path:
        """Resolve `target` inside workspace and strictly block `.env` or secret files."""
        resolved = resolve_within(self._workspace_root, target)
        name_lower = resolved.name.lower()
        if (
            name_lower in _FORBIDDEN_FILE_NAMES
            or (name_lower.startswith(".env.") and name_lower != ".env.example")
            or resolved.suffix.lower() in _FORBIDDEN_SUFFIXES
        ):
            raise UnsafePathError(
                f"Access to sensitive credential file '{resolved.name}' is strictly blocked."
            )
        return resolved

    def authorize(
        self,
        *,
        action: str,
        tier: PermissionTier,
        actor: Actor,
        human_approved: bool = False,
        note: str = "",
    ) -> ApprovalDecision:
        """Authorize an action according to its security tier and record an audit entry."""
        if action.lower() in {"auto_publish", "publish_external"} and not self._allow_auto_publish:
            decision = ApprovalDecision(
                action=action,
                tier=PermissionTier.PRODUCTION_ACTION,
                allowed=False,
                actor_kind=actor.kind,
                actor_name=actor.name,
                reason="Automatic publishing is permanently disabled in Kaytiee.",
            )
            self._audit_log.append(decision)
            log.warning("permission denied", extra={"action": action, "tier": tier.value})
            raise InvalidTransitionError(decision.reason)

        if (
            tier is PermissionTier.PRODUCTION_ACTION
            and actor.kind is not ActorKind.HUMAN
            and not human_approved
        ):
            decision = ApprovalDecision(
                action=action,
                tier=tier,
                allowed=False,
                actor_kind=actor.kind,
                actor_name=actor.name,
                reason=(
                    f"Production action '{action}' requires explicit human approval "
                    "(ActorKind.HUMAN)."
                ),
            )
            self._audit_log.append(decision)
            log.warning("permission denied", extra={"action": action, "tier": tier.value})
            raise InvalidTransitionError(decision.reason)

        decision = ApprovalDecision(
            action=action,
            tier=tier,
            allowed=True,
            actor_kind=actor.kind,
            actor_name=actor.name,
            reason=note or f"Authorized under tier '{tier.value}'.",
        )
        self._audit_log.append(decision)
        log.info(
            "permission granted",
            extra={"action": action, "tier": tier.value, "actor": actor.name},
        )
        return decision
