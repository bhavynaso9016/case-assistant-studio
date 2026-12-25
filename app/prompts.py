"""Builds the system prompt for an assistant from its instructions, skills, knowledge and output format."""

from __future__ import annotations

import json
import re

from .assistants import AssistantConfig, SkillConfig
from .knowledge import Chunk


def build_system_prompt(
    config: AssistantConfig,
    chunks: list[Chunk],
    instructions: str | None = None,
    skills: list[SkillConfig] | None = None,
    tools: list[str] | None = None,
    masking: bool = False,
) -> str:
    parts = [f"You are '{config.name}', an internal AI assistant for {config.department}.",
             instructions or config.instructions]
    for skill in skills or []:
        if skill.instructions:
            parts.append(f"Skill '{skill.name}' (v{skill.version}):\n{skill.instructions}")
    if chunks:
        knowledge = "\n\n".join(f"[{c.source} / {c.heading}]\n{c.text}" for c in chunks)
        parts.append(
            "Reference material from the company's knowledge files. Use it where it is relevant and "
            "do not invent facts that are not in the user's input or this material:\n\n" + knowledge
        )
    if tools:
        parts.append(
            f"You can call these tools: {', '.join(tools)}. Use them to look up facts such as "
            "guidelines, contracts or follow-ups instead of guessing. If a tool finds nothing, say so."
        )
    if masking:
        parts.append(
            "Personal data in the input was replaced by placeholders such as [EMAIL_1] or [PHONE_1]. "
            "Keep a placeholder unchanged where the value is needed and never guess the real value."
        )
    if config.output.format == "json":
        example = {key: "..." for key in config.output.json_keys}
        parts.append(
            "Reply with one JSON object only, no Markdown fences and no extra text. "
            f"Use exactly these top-level keys: {json.dumps(config.output.json_keys)}. "
            f"Shape: {json.dumps(example)}"
        )
    return "\n\n".join(parts)


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json_reply(text: str, required_keys: list[str]) -> tuple[dict | None, str | None]:
    """Parse a JSON reply. Returns (data, error). Tolerates Markdown code fences."""
    cleaned = _FENCE.sub("", text.strip()).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return None, f"Reply is not valid JSON: {exc.msg}"
    if not isinstance(data, dict):
        return None, "Reply is JSON but not an object"
    missing = [k for k in required_keys if k not in data]
    if missing:
        return data, f"Missing keys: {', '.join(missing)}"
    return data, None
