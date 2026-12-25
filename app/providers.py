"""LLM providers: any OpenAI-compatible Chat Completions endpoint, and an offline mock for demos and tests."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import openai


class ProviderError(Exception):
    """A provider call failed. `hint` tells a non-technical user what to do next."""

    def __init__(self, message: str, hint: str, retryable: bool = False):
        super().__init__(message)
        self.hint = hint
        self.retryable = retryable


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string, as the model produced it


@dataclass
class LLMRequest:
    system: str
    messages: list[dict[str, Any]]
    max_tokens: int = 4000
    json_keys: list[str] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    tool_choice: str = "auto"  # "auto" or "none" (forces a final answer)


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: list[ToolCall] = field(default_factory=list)


class Provider(Protocol):
    name: str

    def generate(self, request: LLMRequest) -> LLMResult: ...


class OpenAIProvider:
    """Calls the Chat Completions API through the official `openai` SDK.

    `base_url` makes it work with any OpenAI-compatible endpoint, for example a company gateway
    or a locally hosted model, so confidential data can stay inside the network."""

    name = "openai"

    def __init__(self, model: str, base_url: str | None = None, client: Any | None = None):
        self.model = model
        # The client reads OPENAI_API_KEY from the environment; tests pass a fake client.
        self.client = client if client is not None else openai.OpenAI(base_url=base_url)

    def generate(self, request: LLMRequest) -> LLMResult:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": request.system}, *request.messages],
            "max_completion_tokens": request.max_tokens,
        }
        if request.tools:
            params["tools"] = request.tools
            params["tool_choice"] = request.tool_choice
        elif request.json_keys:
            params["response_format"] = {"type": "json_object"}
        try:
            response = self.client.chat.completions.create(**params)
        except openai.AuthenticationError as exc:
            raise ProviderError(str(exc), "The API key is missing or invalid. Check OPENAI_API_KEY.") from exc
        except openai.RateLimitError as exc:
            raise ProviderError(str(exc), "Too many requests right now. Wait a minute and try again.", True) from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(str(exc), "Could not reach the model API. Check the network or proxy.", True) from exc
        except openai.APIStatusError as exc:
            retry = exc.status_code >= 500
            hint = "The model service had a temporary problem, please retry." if retry else "The request was rejected."
            raise ProviderError(f"{exc.status_code}: {exc}", hint, retry) from exc

        choice = response.choices[0]
        message = choice.message
        if getattr(message, "refusal", None):
            raise ProviderError("The model declined this request.", "Rephrase the request or remove sensitive content.")
        calls = [
            ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}")
            for c in (message.tool_calls or [])
            if getattr(c, "type", "function") == "function"
        ]
        text = (message.content or "").strip()
        if not text and not calls:
            if choice.finish_reason == "length":
                raise ProviderError("The reply was cut off.", "Raise max_tokens for this assistant.", True)
            raise ProviderError("The model returned no text.", "Try again or shorten the input.", True)
        usage = getattr(response, "usage", None)
        return LLMResult(
            text=text,
            provider=self.name,
            model=getattr(response, "model", None) or self.model,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            tool_calls=calls,
        )


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


class MockProvider:
    """Deterministic offline provider. It does not 'think'; it reshapes the input so the whole
    workflow (UI, API, agent tools, experiments, n8n) can be tried without an API key.
    With tools it first calls the first tool once, then answers using the tool result."""

    name = "mock"
    model = "mock-1"

    def generate(self, request: LLMRequest) -> LLMResult:
        user_text = next((m["content"] for m in reversed(request.messages) if m["role"] == "user"), "")
        tool_outputs = [m["content"] for m in request.messages if m["role"] == "tool"]
        if request.tools and request.tool_choice != "none" and not tool_outputs:
            spec = request.tools[0]["function"]
            args = {p: user_text[:200] for p in spec["parameters"].get("required", [])}
            return LLMResult("", self.name, self.model, self._count(request, user_text), 5,
                             [ToolCall("call_mock_1", spec["name"], json.dumps(args, ensure_ascii=False))])

        sentences = [s.strip(" -•\t") for s in _SENTENCE.split(user_text) if s.strip(" -•\t")]
        if request.json_keys:
            data = {key: sentences[i :: len(request.json_keys)][:3] for i, key in enumerate(request.json_keys)}
            text = json.dumps(data, ensure_ascii=False)
        else:
            first = sentences[0] if sentences else "No input given"
            text = "**" + " ".join(first.split()[:12]).rstrip(".,;:") + "**\n\n"
            text += "\n".join(f"- {s}" for s in sentences[1:4])
            if tool_outputs:
                text += "\n\nLooked up: " + tool_outputs[-1][:300]
        return LLMResult(text.strip(), self.name, self.model, self._count(request, user_text), len(text.split()))

    @staticmethod
    def _count(request: LLMRequest, user_text: str) -> int:
        return len(request.system.split()) + len(user_text.split())


def build_provider(settings) -> Provider:
    if settings.provider == "openai":
        return OpenAIProvider(model=settings.openai_model, base_url=settings.openai_base_url)
    return MockProvider()
