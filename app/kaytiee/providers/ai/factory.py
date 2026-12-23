"""Factory selecting the configured AIProvider (Mock, Gemini, or OpenAI)."""

from __future__ import annotations

from kaytiee.config.settings import AIProviderName, Settings
from kaytiee.providers.ai.base import AIProvider
from kaytiee.providers.ai.gemini import (
    GeminiAIProvider,
    HttpGetTransport,
    HttpTransport,
    _default_urllib_get_transport,
    _default_urllib_transport,
)
from kaytiee.providers.ai.mock import MockAIProvider
from kaytiee.providers.ai.openai import OpenAIProvider


def create_ai_provider(
    settings: Settings,
    override_provider: AIProviderName | None = None,
    *,
    gemini_transport: HttpTransport = _default_urllib_transport,
    gemini_get_transport: HttpGetTransport = _default_urllib_get_transport,
) -> AIProvider:
    """Instantiate an AIProvider from Settings (with optional CLI/API override)."""
    chosen = override_provider if override_provider is not None else settings.ai_provider
    if chosen is AIProviderName.MOCK:
        return MockAIProvider()
    if chosen is AIProviderName.GEMINI:
        return GeminiAIProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            base_url=settings.gemini_api_base_url,
            api_revision=settings.gemini_api_revision,
            timeout_seconds=settings.ai_timeout_seconds,
            max_retries=settings.ai_max_retries,
            retry_backoff_seconds=settings.ai_retry_backoff_seconds,
            max_requests_per_run=settings.ai_max_requests_per_run,
            max_output_tokens=settings.ai_max_output_tokens,
            transport=gemini_transport,
            get_transport=gemini_get_transport,
        )
    if chosen is AIProviderName.OPENAI:
        return OpenAIProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            base_url=settings.openai_api_base_url,
            timeout_seconds=settings.ai_timeout_seconds,
            max_retries=settings.ai_max_retries,
            retry_backoff_seconds=settings.ai_retry_backoff_seconds,
            transport=gemini_transport,
        )
    raise ValueError(f"Unsupported AI provider: {chosen!r}")
