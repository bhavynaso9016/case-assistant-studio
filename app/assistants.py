"""Assistant definitions: one YAML file per assistant, similar to a custom GPT setup."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class ConfigError(Exception):
    """Raised when an assistant or experiment file cannot be loaded."""


class OutputSpec(BaseModel):
    format: Literal["markdown", "json"] = "markdown"
    json_keys: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _json_needs_keys(self) -> OutputSpec:
        if self.format == "json" and not self.json_keys:
            raise ValueError("output.json_keys is required when output.format is 'json'")
        return self


class AssistantConfig(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,48}$")
    name: str = Field(min_length=3, max_length=60)
    description: str = Field(min_length=10, max_length=300)
    instructions: str = Field(min_length=20)
    conversation_starters: list[str] = Field(default_factory=list, max_length=6)
    knowledge: list[str] = Field(default_factory=list)
    output: OutputSpec = Field(default_factory=OutputSpec)
    effort: Literal["low", "medium", "high"] = "low"
    max_tokens: int = Field(default=4000, ge=256, le=32000)

    @field_validator("instructions")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


def load_assistant(path: Path, knowledge_dir: Path | None = None) -> AssistantConfig:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        config = AssistantConfig.model_validate(data)
    except (yaml.YAMLError, ValidationError, OSError) as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc
    if config.id != path.stem:
        raise ConfigError(f"{path.name}: id '{config.id}' must match the file name '{path.stem}'")
    if knowledge_dir is not None:
        missing = [k for k in config.knowledge if not (knowledge_dir / k).is_file()]
        if missing:
            raise ConfigError(f"{path.name}: knowledge file(s) not found: {', '.join(missing)}")
    return config


def load_all(assistants_dir: Path, knowledge_dir: Path | None = None) -> dict[str, AssistantConfig]:
    if not assistants_dir.is_dir():
        raise ConfigError(f"Assistants folder not found: {assistants_dir}")
    configs = {}
    for path in sorted(assistants_dir.glob("*.yaml")):
        config = load_assistant(path, knowledge_dir)
        configs[config.id] = config
    return configs
