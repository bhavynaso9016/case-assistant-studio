"""Runs one assistant turn: retrieve knowledge, build the prompt, call the provider, check the format."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .assistants import AssistantConfig
from .knowledge import KnowledgeBase
from .prompts import build_system_prompt, parse_json_reply
from .providers import LLMRequest, Provider

MAX_INPUT_CHARS = 20000
MAX_HISTORY = 10


@dataclass
class AssistantReply:
    assistant_id: str
    text: str
    data: dict | None
    format_ok: bool
    format_error: str | None
    sources: list[str]
    provider: str
    model: str
    input_tokens: int
    output_tokens: int

    def to_dict(self) -> dict:
        return asdict(self)


def validate_message(message: str) -> str:
    message = (message or "").strip()
    if not message:
        raise ValueError("Message must not be empty.")
    if len(message) > MAX_INPUT_CHARS:
        raise ValueError(f"Message is too long ({len(message)} characters, limit {MAX_INPUT_CHARS}).")
    return message


def run_assistant(
    config: AssistantConfig,
    message: str,
    provider: Provider,
    knowledge: KnowledgeBase,
    history: list[dict[str, str]] | None = None,
    instructions: str | None = None,
) -> AssistantReply:
    message = validate_message(message)
    chunks = knowledge.search(config.knowledge, message) if config.knowledge else []
    system = build_system_prompt(config, chunks, instructions)
    turns = [t for t in (history or []) if t.get("role") in {"user", "assistant"} and t.get("content")]
    messages = turns[-MAX_HISTORY:] + [{"role": "user", "content": message}]
    json_keys = config.output.json_keys if config.output.format == "json" else []
    result = provider.generate(
        LLMRequest(
            system=system, messages=messages, max_tokens=config.max_tokens, effort=config.effort, json_keys=json_keys
        )
    )
    data, error = (None, None)
    if json_keys:
        data, error = parse_json_reply(result.text, json_keys)
    return AssistantReply(
        assistant_id=config.id,
        text=result.text,
        data=data,
        format_ok=error is None,
        format_error=error,
        sources=sorted({f"{c.source} / {c.heading}" for c in chunks}),
        provider=result.provider,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )
