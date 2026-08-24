from __future__ import annotations

from app.config import settings
from app.llm.base import LLMProvider, LLMProviderError


class ClaudeProvider(LLMProvider):
    """Alternate provider using Anthropic's Messages API. Selected via
    EHR_LLM_PROVIDER=claude; same interface as OpenAIProvider so the rest
    of the app never branches on which one is active."""

    name = "claude"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or settings.anthropic_api_key
        self.model = model or settings.anthropic_model
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover
                raise LLMProviderError(
                    "anthropic package not installed. `pip install anthropic`."
                ) from exc
            if not self.api_key:
                raise LLMProviderError(
                    "ANTHROPIC_API_KEY is not set. Export it or set EHR_USE_MOCK_LLM=1 for local dev."
                )
            self._client = anthropic.Anthropic(api_key=self.api_key)
        return self._client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        client = self._get_client()
        try:
            response = client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            raise LLMProviderError(f"Claude request failed: {exc}") from exc

        text_blocks = [block.text for block in response.content if block.type == "text"]
        return "".join(text_blocks).strip()
