from __future__ import annotations

from app.config import settings
from app.llm.base import LLMProvider, LLMProviderError


class OpenAIProvider(LLMProvider):
    """Default provider. Uses OpenAI's chat.completions API (works with
    gpt-4o / gpt-4o-mini and is also OpenAI-compatible with several other
    hosted providers if that's ever useful)."""

    name = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or settings.openai_api_key
        self.model = model or settings.openai_model
        self._client = None  # lazy import/construct, see below

    def _get_client(self):
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:  # pragma: no cover
                raise LLMProviderError(
                    "openai package not installed. `pip install openai`."
                ) from exc
            if not self.api_key:
                raise LLMProviderError(
                    "OPENAI_API_KEY is not set. Export it or set EHR_USE_MOCK_LLM=1 for local dev."
                )
            self._client = OpenAI(api_key=self.api_key)
        return self._client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        client = self._get_client()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max_tokens,
                temperature=0.2,  # low temperature: clinical summaries should be stable, not creative
            )
        except Exception as exc:  # noqa: BLE001 -- normalize every SDK error to LLMProviderError
            raise LLMProviderError(f"OpenAI request failed: {exc}") from exc

        choice = response.choices[0]
        return (choice.message.content or "").strip()
