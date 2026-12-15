"""Provider-independent AI request/response contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AIRequest:
    """Structured prompt request independent of any specific AI vendor."""

    prompt_name: str
    prompt_version: str
    language: str
    system_instruction: str
    user_prompt: str
    response_schema: dict[str, Any]
    temperature: float = 0.4
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AIResponse:
    """Validated JSON object returned by an AIProvider along with execution telemetry."""

    raw_text: str
    parsed_json: dict[str, Any]
    provider: str
    model: str
    attempts: int
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None
    interaction_id: str | None = None


class AIProvider(ABC):
    """Abstract interface implemented by offline mock, Gemini, or future cloud providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Stable identifier of the provider (e.g. 'mock', 'gemini')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model identifier used for generation."""

    @abstractmethod
    def generate_structured(self, request: AIRequest) -> AIResponse:
        """Execute a structured JSON generation request."""
