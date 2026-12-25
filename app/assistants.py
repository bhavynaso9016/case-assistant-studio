"""Assistant and skill definitions: one YAML file each, similar to a custom GPT or agent setup."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .tools import TOOLS

ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,48}$"


class ConfigError(Exception):
    """Raised when an assistant, skill or experiment file cannot be loaded."""


class OutputSpec(BaseModel):
    format: Literal["markdown", "json"] = "markdown"
    json_keys: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _json_needs_keys(self) -> OutputSpec:
        if self.format == "json" and not self.json_keys:
            raise ValueError("output.json_keys is required when output.format is 'json'")
        return self


class SkillConfig(BaseModel):
    """A reusable building block: instructions, knowledge files and/or tools shared by several assistants."""

    id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=3, max_length=60)
    description: str = Field(min_length=10, max_length=300)
    version: int = Field(default=1, ge=1)
    instructions: str = ""
    knowledge: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> SkillConfig:
        self.instructions = self.instructions.strip()
        if not (self.instructions or self.knowledge or self.tools):
            raise ValueError("a skill needs instructions, knowledge or tools")
        unknown = [t for t in self.tools if t not in TOOLS]
        if unknown:
            raise ValueError(f"unknown tool(s) {unknown}; available: {sorted(TOOLS)}")
        return self


class AssistantConfig(BaseModel):
    id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=3, max_length=60)
    department: str = Field(default="all departments", max_length=60)
    description: str = Field(min_length=10, max_length=300)
    instructions: str = Field(min_length=20)
    skills: list[str] = Field(default_factory=list)
    conversation_starters: list[str] = Field(default_factory=list, max_length=6)
    example_input: str = ""
    knowledge: list[str] = Field(default_factory=list)
    output: OutputSpec = Field(default_factory=OutputSpec)
    max_tokens: int = Field(default=4000, ge=256, le=32000)
    max_steps: int = Field(default=3, ge=1, le=6, description="tool rounds an agent may use before it must answer")

    @field_validator("instructions")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


def _load_yaml(path: Path, model: type[BaseModel]):
    try:
        config = model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError, OSError) as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc
    if config.id != path.stem:
        raise ConfigError(f"{path.name}: id '{config.id}' must match the file name '{path.stem}'")
    return config


def _check_knowledge(path: Path, files: list[str], knowledge_dir: Path | None) -> None:
    if knowledge_dir is not None:
        missing = [k for k in files if not (knowledge_dir / k).is_file()]
        if missing:
            raise ConfigError(f"{path.name}: knowledge file(s) not found: {', '.join(missing)}")


def load_skill(path: Path, knowledge_dir: Path | None = None) -> SkillConfig:
    skill = _load_yaml(path, SkillConfig)
    _check_knowledge(path, skill.knowledge, knowledge_dir)
    return skill


def load_skills(skills_dir: Path, knowledge_dir: Path | None = None) -> dict[str, SkillConfig]:
    if not skills_dir.is_dir():
        return {}
    return {s.id: s for s in (load_skill(p, knowledge_dir) for p in sorted(skills_dir.glob("*.yaml")))}


def load_assistant(
    path: Path, knowledge_dir: Path | None = None, skills: dict[str, SkillConfig] | None = None
) -> AssistantConfig:
    config = _load_yaml(path, AssistantConfig)
    _check_knowledge(path, config.knowledge, knowledge_dir)
    unknown = [s for s in config.skills if s not in (skills or {})]
    if unknown:
        raise ConfigError(f"{path.name}: unknown skill(s): {', '.join(unknown)}")
    return config


def load_all(
    assistants_dir: Path, knowledge_dir: Path | None = None, skills: dict[str, SkillConfig] | None = None
) -> dict[str, AssistantConfig]:
    if not assistants_dir.is_dir():
        raise ConfigError(f"Assistants folder not found: {assistants_dir}")
    return {a.id: a for a in (load_assistant(p, knowledge_dir, skills) for p in sorted(assistants_dir.glob("*.yaml")))}


def resolve(config: AssistantConfig, skills: dict[str, SkillConfig]) -> tuple[list[SkillConfig], list[str], list[str]]:
    """Skills, knowledge files and tool names of an assistant, with its skills merged in (no duplicates)."""
    used = [skills[s] for s in config.skills]
    knowledge = list(dict.fromkeys([*config.knowledge, *(k for s in used for k in s.knowledge)]))
    tools = list(dict.fromkeys(t for s in used for t in s.tools))
    return used, knowledge, tools
