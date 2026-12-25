import json

import pytest

from app.guardrails import mask_personal_data, unmask
from app.providers import LLMResult, MockProvider, ProviderError, ToolCall
from app.service import run_assistant
from app.tools import ToolContext, execute


class Recorder(MockProvider):
    """Mock that remembers every request, to see what would have been sent to the model."""

    def __init__(self):
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        return super().generate(request)


def test_masking_is_stable_and_leaves_dates_and_contract_numbers():
    text = "Mail anna@example.de or anna@example.de, Tel. +49 371 123456, Auto C-AB 1234. V-204815 am 05.03.2026"
    masked = mask_personal_data(text)
    assert masked.text.count("[EMAIL_1]") == 2 and "[PHONE_1]" in masked.text and "[PLATE_1]" in masked.text
    assert "V-204815" in masked.text and "05.03.2026" in masked.text
    assert unmask("Antwort an [EMAIL_1]", masked) == "Antwort an anna@example.de"


def test_personal_data_never_reaches_the_model_or_the_audit_log(studio):
    provider = Recorder()
    reply = run_assistant(studio.assistants["buero-assistenz"], "Rückruf 0151 2345678 zu C-AB 1234", provider,
                          studio.runtime)
    sent = json.dumps([r.messages for r in provider.requests], ensure_ascii=False)
    assert reply.masked == {"PLATE": 1, "PHONE": 1} and "[PHONE_1]" in sent
    assert "0151 2345678" not in sent and "C-AB 1234" not in sent
    assert "0151" not in json.dumps(studio.audit.read()[-1])


def test_lookup_works_although_the_model_only_sees_a_placeholder(studio):
    class AsksForPlate:
        name = "openai"

        def generate(self, request):
            if request.messages[-1]["role"] == "tool":
                return LLMResult("Gefunden: " + request.messages[-1]["content"], "openai", "m")
            call = ToolCall("c1", "lookup_contract", '{"query": "[PLATE_1]"}')
            return LLMResult("", "openai", "m", tool_calls=[call])

    reply = run_assistant(studio.assistants["buero-assistenz"], "Vertrag zu C-AB 1234?", AsksForPlate(), studio.runtime)
    assert "V-204815" in reply.text and "C-AB 1234" in reply.text and "C-AB 1234" not in reply.steps[0]["preview"]


def test_tools_and_their_errors(studio):
    ctx = ToolContext(studio.runtime.knowledge, [], studio.settings.data_dir)
    names = ["search_guidelines", "lookup_contract", "list_followups"]
    assert "RL-05 / Neue Bankverbindung" in execute("search_guidelines", '{"query": "neue IBAN"}', names, ctx)[0]
    assert "V-198220" in execute("lookup_contract", '{"query": "Kunde K-2894"}', names, ctx)[0]
    assert "Kfz-Kündigungen" in execute("list_followups", '{"query": "Leitung Vertrag"}', names, ctx)[0]
    assert execute("lookup_contract", "{}", ["search_guidelines"], ctx)[0].startswith("ERROR: tool")
    assert execute("lookup_contract", "not json", names, ctx)[0] == "ERROR: arguments are not valid JSON."


def test_agent_stops_after_max_steps(studio):
    class Looping:
        name, calls = "loop", 0

        def generate(self, request):
            self.calls += 1
            call = ToolCall(f"c{self.calls}", "list_followups", '{"query": "x"}')
            return LLMResult("", "loop", "m", tool_calls=[call])

    provider = Looping()
    config = studio.assistants["buero-assistenz"]
    with pytest.raises(ProviderError, match="step limit"):
        run_assistant(config, "Offene Punkte", provider, studio.runtime)
    assert provider.calls == config.max_steps + 1


def test_blocked_input_is_not_sent(client, studio):
    res = client.post("/api/assistants/buero-assistenz/chat", json={"message": "STRENG VERTRAULICH: Budget 2027"})
    assert res.status_code == 422 and res.json()["blocked"] is True
    assert studio.audit.read()[-1]["blocked"] is True
