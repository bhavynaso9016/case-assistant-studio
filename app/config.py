"""Runtime settings read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # optional dependency, only used for local convenience
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _path(name: str, default: str) -> Path:
    value = Path(os.getenv(name) or default)
    return value if value.is_absolute() else PROJECT_ROOT / value


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    provider: str
    claude_model: str
    claude_fallbacks: bool
    assistants_dir: Path
    knowledge_dir: Path
    experiments_dir: Path
    reports_dir: Path

    @classmethod
    def from_env(cls) -> Settings:
        has_key = bool(os.getenv("ANTHROPIC_API_KEY"))
        provider = (os.getenv("LLM_PROVIDER") or ("claude" if has_key else "mock")).strip().lower()
        if provider not in {"claude", "mock"}:
            raise ValueError(f"LLM_PROVIDER must be 'claude' or 'mock', got '{provider}'")
        return cls(
            provider=provider,
            claude_model=os.getenv("CLAUDE_MODEL") or "claude-opus-5-5",
            claude_fallbacks=_bool("CLAUDE_FALLBACKS", True),
            assistants_dir=_path("ASSISTANTS_DIR", "assistants"),
            knowledge_dir=_path("KNOWLEDGE_DIR", "knowledge"),
            experiments_dir=_path("EXPERIMENTS_DIR", "experiments"),
            reports_dir=_path("REPORTS_DIR", "reports"),
        )
