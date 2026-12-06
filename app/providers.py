"""LLM providers: Claude (Anthropic Messages API) and an offline mock for demos and tests."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ProviderError(Exception):
    """A provider call failed. `hint` tells a non-technical user what to do next."""

    def __init__(self, message: str, hint: str, retryable: bool = False):
        super().__init__(message)
        self.hint = hint
        self.retryable = retryable


@dataclass
class LLMRequest:
    system: str
    messages: list[dict[str, str]]
    max_tokens: int = 4000
    effort: str = "low"
    json_keys: list[str] = field(default_factory=list)


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class Provider(Protocol):
    name: str

    def generate(self, request: LLMRequest) -> LLMResult: ...


class ClaudeProvider:
    """Calls Claude through the official Anthropic Python SDK."""

    name = "claude"

    def __init__(self, model: str = "claude-opus-5-5", fallbacks: bool = True, client: Any | None = None):
        self.model = model
        self.fallbacks = fallbacks
        # The client reads ANTHROPIC_API_KEY from the environment; tests pass a fake client.
        self.client = client if client is not None else anthropic.Anthropic()

    def generate(self, request: LLMRequest) -> LLMResult:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": request.messages,
            "output_config": {"effort": request.effort},
        }
        try:
            if self.fallbacks:
                response = self.client.beta.messages.create(**params, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                response = self.client.messages.create(**params)
        except anthropic.AuthenticationError as exc:
            raise ProviderError(str(exc), "The Claude API key is missing or invalid. Check ANTHROPIC_API_KEY.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError(str(exc), "Too many requests right now. Wait a minute and try again.", True) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(str(exc), "Could not reach the Claude API. Check the network or proxy.", True) from exc
        except anthropic.APIStatusError as exc:
            retry = exc.status_code >= 500
            hint = "Claude had a temporary problem, please retry." if retry else "The request was rejected."
            raise ProviderError(f"{exc.status_code}: {exc}", hint, retry) from exc

        if getattr(response, "stop_reason", None) == "refusal":
            raise ProviderError("Claude declined this request.", "Rephrase the request or remove sensitive content.")
        text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text").strip()
        if not text:
            raise ProviderError("Claude returned no text.", "Try again or raise max_tokens for this assistant.", True)
        usage = getattr(response, "usage", None)
        return LLMResult(
            text=text,
            provider=self.name,
            model=getattr(response, "model", self.model),
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
        )


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


class MockProvider:
    """Deterministic offline provider. It does not 'think'; it reshapes the input so the whole
    workflow (UI, API, experiments, n8n) can be tried without an API key."""

    name = "mock"
    model = "mock-1"

    def generate(self, request: LLMRequest) -> LLMResult:
        user_text = request.messages[-1]["content"] if request.messages else ""
        sentences = [s.strip(" -•\t") for s in _SENTENCE.split(user_text) if s.strip(" -•\t")]
        if request.json_keys:
            data = {key: sentences[i :: len(request.json_keys)][:3] for i, key in enumerate(request.json_keys)}
            text = json.dumps(data, ensure_ascii=False)
        else:
            first = sentences[0] if sentences else "No input given"
            words = first.split()[:12]
            text = "**" + " ".join(words).rstrip(".,;:") + "**\n\n" + "\n".join(f"- {s}" for s in sentences[1:4])
        return LLMResult(
            text=text.strip(),
            provider=self.name,
            model=self.model,
            input_tokens=len(request.system.split()) + len(user_text.split()),
            output_tokens=len(text.split()),
        )


def build_provider(settings) -> Provider:
    if settings.provider == "claude":
        return ClaudeProvider(model=settings.claude_model, fallbacks=settings.claude_fallbacks)
    return MockProvider()
