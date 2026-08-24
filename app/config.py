"""
Central configuration for the EHR Media Intelligence Platform.

All values are overridable via environment variables so the same code
runs in dev, CI, and (eventually) a real deployment without edits.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # --- Storage ---
    sqlite_path: str = os.getenv("EHR_SQLITE_PATH", "data/ehr_platform.sqlite3")
    vector_store_path: str = os.getenv("EHR_VECTOR_STORE_PATH", "data/chroma")

    # --- LLM provider ---
    # "openai" (default) or "claude". Swappable via env var, no code change.
    llm_provider: str = os.getenv("EHR_LLM_PROVIDER", "openai")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    llm_max_summary_words: int = int(os.getenv("EHR_SUMMARY_MAX_WORDS", "200"))

    # --- Embeddings / search ---
    embedding_model: str = os.getenv("EHR_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    search_top_k: int = int(os.getenv("EHR_SEARCH_TOP_K", "5"))

    # --- Misc ---
    use_mock_llm: bool = field(
        default_factory=lambda: _env_bool("EHR_USE_MOCK_LLM", default=False)
    )
    log_level: str = os.getenv("EHR_LOG_LEVEL", "INFO")


settings = Settings()
