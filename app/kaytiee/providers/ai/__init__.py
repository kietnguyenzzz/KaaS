"""Provider-agnostic AI interface and implementations (Mock, Gemini)."""

from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse
from kaytiee.providers.ai.factory import create_ai_provider
from kaytiee.providers.ai.gemini import GeminiAIProvider
from kaytiee.providers.ai.mock import MockAIProvider

__all__ = [
    "AIProvider",
    "AIRequest",
    "AIResponse",
    "GeminiAIProvider",
    "MockAIProvider",
    "create_ai_provider",
]
