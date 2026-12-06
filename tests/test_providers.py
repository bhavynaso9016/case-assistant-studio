from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.providers import FALLBACK_BETA, ClaudeProvider, LLMRequest, MockProvider, ProviderError


class FakeMessages:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def fake_client(response=None, error=None):
    messages = FakeMessages(response, error)
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages)), messages


def text_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=120, output_tokens=30),
    )


REQUEST = LLMRequest(system="sys", messages=[{"role": "user", "content": "hi"}], max_tokens=1000, effort="low")


def test_claude_request_shape_with_fallbacks():
    client, messages = fake_client(text_response("Hello"))
    result = ClaudeProvider(client=client).generate(REQUEST)
    call = messages.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["system"] == "sys"
    assert call["output_config"] == {"effort": "low"}
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"
    assert (result.text, result.input_tokens, result.output_tokens) == ("Hello", 120, 30)


def test_claude_without_fallbacks_uses_plain_endpoint():
    client, messages = fake_client(text_response("Hi"))
    ClaudeProvider(client=client, fallbacks=False).generate(REQUEST)
    assert "betas" not in messages.calls[0]


def test_refusal_becomes_provider_error():
    client, _ = fake_client(text_response("", stop_reason="refusal"))
    with pytest.raises(ProviderError, match="declined"):
        ClaudeProvider(client=client).generate(REQUEST)


def test_auth_error_has_helpful_hint():
    response = httpx2.Response(401, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    client, _ = fake_client(error=anthropic.AuthenticationError("bad key", response=response, body=None))
    with pytest.raises(ProviderError) as info:
        ClaudeProvider(client=client).generate(REQUEST)
    assert "ANTHROPIC_API_KEY" in info.value.hint and not info.value.retryable


def test_connection_error_is_retryable():
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    client, _ = fake_client(error=error)
    with pytest.raises(ProviderError) as info:
        ClaudeProvider(client=client).generate(REQUEST)
    assert info.value.retryable


def test_mock_returns_requested_json_keys():
    request = LLMRequest(system="s", messages=[{"role": "user", "content": "One. Two. Three."}], json_keys=["a", "b"])
    result = MockProvider().generate(request)
    assert result.text.startswith("{") and '"a"' in result.text and '"b"' in result.text
