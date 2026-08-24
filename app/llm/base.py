"""
Provider-agnostic LLM interface.

`Summarizer` (see summarizer.py) only ever talks to this interface, never
to the OpenAI or Anthropic SDKs directly. Swapping providers -- or adding
a third one later -- is a one-line change in `get_provider()` / the
EHR_LLM_PROVIDER env var, with zero changes to prompting, caching, or
disclaimer logic.
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class LLMProvider(ABC):
    """A minimal chat-completion interface: system prompt + user prompt in,
    plain text out. Deliberately narrow -- summarization is the only thing
    this platform currently needs an LLM for."""

    name: str = "base"

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        """Return the model's text completion. Implementations should raise
        `LLMProviderError` on failure rather than a provider-specific
        exception, so callers can handle failures uniformly."""
        raise NotImplementedError


class LLMProviderError(RuntimeError):
    """Raised for any provider failure (auth, rate limit, network, etc.)."""
