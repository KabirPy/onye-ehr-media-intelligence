from __future__ import annotations

from app.config import settings
from app.llm.base import LLMProvider


def get_provider() -> LLMProvider:
    """Single place that decides which LLMProvider implementation is
    active. Controlled by EHR_LLM_PROVIDER ("openai" | "claude") and
    EHR_USE_MOCK_LLM (overrides both, for tests/offline dev)."""
    if settings.use_mock_llm:
        from app.llm.mock_provider import MockProvider

        return MockProvider()

    if settings.llm_provider == "claude":
        from app.llm.claude_provider import ClaudeProvider

        return ClaudeProvider()

    from app.llm.openai_provider import OpenAIProvider

    return OpenAIProvider()
