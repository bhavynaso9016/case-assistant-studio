"""Builds the system prompt for an assistant from its instructions, knowledge and output format."""

from __future__ import annotations

import json
import re

from .assistants import AssistantConfig
from .knowledge import Chunk


def build_system_prompt(config: AssistantConfig, chunks: list[Chunk], instructions: str | None = None) -> str:
    parts = [f"You are '{config.name}', an assistant for consulting case teams.", (instructions or config.instructions)]
    if chunks:
        knowledge = "\n\n".join(f"[{c.source} / {c.heading}]\n{c.text}" for c in chunks)
        parts.append(
            "Reference material from the team's knowledge files. Use it where it is relevant and "
            "do not invent facts that are not in the user's input or this material:\n\n" + knowledge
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
