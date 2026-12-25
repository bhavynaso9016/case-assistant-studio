"""Runs one assistant turn: guardrails, knowledge, prompt, provider call, agent tool loop, format check."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .assistants import AssistantConfig, SkillConfig, resolve
from .guardrails import AuditLog, GuardrailError, Masked, Policy, check_blocked, mask_personal_data, unmask
from .knowledge import KnowledgeBase
from .prompts import build_system_prompt, parse_json_reply
from .providers import LLMRequest, Provider, ProviderError
from .tools import ToolContext, execute, specs

MAX_INPUT_CHARS = 20000
MAX_HISTORY = 10


@dataclass
class Runtime:
    """Everything a turn needs besides the assistant and the message."""

    knowledge: KnowledgeBase
    skills: dict[str, SkillConfig] = field(default_factory=dict)
    data_dir: Path = Path("data")
    policy: Policy = field(default_factory=Policy)
    audit: AuditLog | None = None


@dataclass
class AssistantReply:
    assistant_id: str
    text: str
    data: dict | None
    format_ok: bool
    format_error: str | None
    sources: list[str]
    skills: list[str]
    steps: list[dict]
    masked: dict[str, int]
    notice: str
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
    runtime: Runtime,
    history: list[dict[str, str]] | None = None,
    instructions: str | None = None,
) -> AssistantReply:
    message = validate_message(message)
    skills, knowledge_files, tool_names = resolve(config, runtime.skills)
    turns = [t for t in (history or []) if t.get("role") in {"user", "assistant"} and t.get("content")][-MAX_HISTORY:]
    try:
        for text in [message, *(t["content"] for t in turns)]:
            check_blocked(text, runtime.policy)
    except GuardrailError:
        if runtime.audit:
            runtime.audit.write(assistant=config.id, blocked=True)
        raise

    masked = Masked(message)
    if runtime.policy.mask_personal_data:
        turns = [{"role": t["role"], "content": mask_personal_data(t["content"], masked).text} for t in turns]
        message = mask_personal_data(message, masked).text

    chunks = runtime.knowledge.search(knowledge_files, message) if knowledge_files else []
    system = build_system_prompt(config, chunks, instructions, skills, tool_names, runtime.policy.mask_personal_data)
    messages: list[dict] = [*turns, {"role": "user", "content": message}]
    json_keys = config.output.json_keys if config.output.format == "json" else []
    ctx = ToolContext(runtime.knowledge, knowledge_files, runtime.data_dir)
    steps: list[dict] = []
    tokens_in = tokens_out = 0

    for step in range(config.max_steps + 1):
        last_round = step == config.max_steps
        result = provider.generate(
            LLMRequest(system=system, messages=messages, max_tokens=config.max_tokens, json_keys=json_keys,
                       tools=specs(tool_names), tool_choice="none" if last_round else "auto")
        )
        tokens_in, tokens_out = tokens_in + result.input_tokens, tokens_out + result.output_tokens
        if not result.tool_calls or last_round:
            break
        messages.append({
            "role": "assistant",
            "content": result.text or None,
            "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                           for c in result.tool_calls],
        })
        for call in result.tool_calls:
            # The model only knows placeholders such as [PLATE_1]; the lookup needs the real value.
            output, ok = execute(call.name, unmask(call.arguments, masked), tool_names, ctx)
            if runtime.policy.mask_personal_data:  # notes and contracts can contain personal data as well
                output = mask_personal_data(output, masked).text
            steps.append({"tool": call.name, "arguments": _args(call.arguments), "ok": ok, "preview": output[:160]})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})

    if not result.text.strip():
        raise ProviderError("The agent did not finish within its step limit.",
                            "Raise max_steps or simplify the request.")
    text = unmask(result.text, masked)
    data, error = (None, None)
    if json_keys:
        data, error = parse_json_reply(text, json_keys)
    if runtime.audit:
        runtime.audit.write(
            assistant=config.id, blocked=False, skills=config.skills, tools=[s["tool"] for s in steps],
            masked=masked.counts(), provider=result.provider, model=result.model,
            input_tokens=tokens_in, output_tokens=tokens_out, format_ok=error is None,
        )
    return AssistantReply(
        assistant_id=config.id,
        text=text,
        data=data,
        format_ok=error is None,
        format_error=error,
        sources=sorted({f"{c.source} / {c.heading}" for c in chunks}),
        skills=config.skills,
        steps=steps,
        masked=masked.counts(),
        notice=runtime.policy.reply_notice,
        provider=result.provider,
        model=result.model,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
    )


def _args(raw: str) -> dict | str:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw
