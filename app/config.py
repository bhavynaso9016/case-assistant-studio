"""Runtime settings read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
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


@dataclass(frozen=True)
class Settings:
    provider: str
    openai_model: str
    openai_base_url: str | None
    assistants_dir: Path
    skills_dir: Path
    knowledge_dir: Path
    data_dir: Path
    experiments_dir: Path
    reports_dir: Path
    policy_file: Path
    fixed_today: date | None = None  # only for the demo data, see .env.example

    @property
    def today(self) -> date:
        return self.fixed_today or date.today()

    @classmethod
    def from_env(cls) -> Settings:
        has_key = bool(os.getenv("OPENAI_API_KEY"))
        provider = (os.getenv("LLM_PROVIDER") or ("openai" if has_key else "mock")).strip().lower()
        if provider not in {"openai", "mock"}:
            raise ValueError(f"LLM_PROVIDER must be 'openai' or 'mock', got '{provider}'")
        model = (os.getenv("OPENAI_MODEL") or "").strip()
        if provider == "openai" and not model:
            raise ValueError("OPENAI_MODEL must be set when LLM_PROVIDER is 'openai' (see .env.example)")
        demo_day = (os.getenv("STUDIO_TODAY") or "").strip()
        return cls(
            provider=provider,
            openai_model=model,
            openai_base_url=(os.getenv("OPENAI_BASE_URL") or "").strip() or None,
            assistants_dir=_path("ASSISTANTS_DIR", "assistants"),
            skills_dir=_path("SKILLS_DIR", "skills"),
            knowledge_dir=_path("KNOWLEDGE_DIR", "knowledge"),
            data_dir=_path("DATA_DIR", "data"),
            experiments_dir=_path("EXPERIMENTS_DIR", "experiments"),
            reports_dir=_path("REPORTS_DIR", "reports"),
            policy_file=_path("POLICY_FILE", "policy.yaml"),
            fixed_today=date.fromisoformat(demo_day) if demo_day else None,
        )
