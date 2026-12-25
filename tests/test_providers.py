from types import SimpleNamespace

import httpx2
import openai
import pytest

from app.providers import LLMRequest, MockProvider, OpenAIProvider, ProviderError


class FakeCompletions:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def fake_client(response=None, error=None):
    completions = FakeCompletions(response, error)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def completion(content="Hello", tool_calls=None, refusal=None, finish_reason="stop"):
    message = SimpleNamespace(content=content, tool_calls=tool_calls, refusal=refusal)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        model="test-model",
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
    )


REQUEST = LLMRequest(system="sys", messages=[{"role": "user", "content": "hi"}], max_tokens=1000)
URL = "https://api.example.test/v1/chat/completions"


def test_request_shape_and_json_mode():
    client, calls = fake_client(completion("{}"))
    result = OpenAIProvider("test-model", client=client).generate(
        LLMRequest(system="sys", messages=[{"role": "user", "content": "hi"}], json_keys=["a"])
    )
    call = calls.calls[0]
    assert call["messages"][0] == {"role": "system", "content": "sys"} and call["model"] == "test-model"
    assert call["response_format"] == {"type": "json_object"} and "tools" not in call
    assert (result.input_tokens, result.output_tokens) == (120, 30)


def test_tool_calls_are_parsed_and_tools_sent():
    tool_call = SimpleNamespace(id="c1", type="function",
                                function=SimpleNamespace(name="lookup_contract", arguments='{"query": "V-204815"}'))
    client, calls = fake_client(completion(None, tool_calls=[tool_call]))
    spec = {"type": "function", "function": {"name": "lookup_contract", "parameters": {}}}
    result = OpenAIProvider("m", client=client).generate(
        LLMRequest(system="s", messages=REQUEST.messages, tools=[spec], tool_choice="auto")
    )
    assert calls.calls[0]["tools"] == [spec] and calls.calls[0]["tool_choice"] == "auto"
    assert result.text == "" and result.tool_calls[0].name == "lookup_contract"


def test_refusal_and_cut_off_become_provider_errors():
    client, _ = fake_client(completion(None, refusal="no"))
    with pytest.raises(ProviderError, match="declined"):
        OpenAIProvider("m", client=client).generate(REQUEST)
    client, _ = fake_client(completion("", finish_reason="length"))
    with pytest.raises(ProviderError, match="cut off"):
        OpenAIProvider("m", client=client).generate(REQUEST)


def test_auth_error_has_helpful_hint():
    response = httpx2.Response(401, request=httpx2.Request("POST", URL))
    client, _ = fake_client(error=openai.AuthenticationError("bad key", response=response, body=None))
    with pytest.raises(ProviderError) as info:
        OpenAIProvider("m", client=client).generate(REQUEST)
    assert "OPENAI_API_KEY" in info.value.hint and not info.value.retryable


def test_connection_error_is_retryable():
    client, _ = fake_client(error=openai.APIConnectionError(request=httpx2.Request("POST", URL)))
    with pytest.raises(ProviderError) as info:
        OpenAIProvider("m", client=client).generate(REQUEST)
    assert info.value.retryable


def test_mock_returns_requested_json_keys():
    request = LLMRequest(system="s", messages=[{"role": "user", "content": "One. Two. Three."}], json_keys=["a", "b"])
    result = MockProvider().generate(request)
    assert result.text.startswith("{") and '"a"' in result.text and '"b"' in result.text
