from app.experiments import load_experiment, run_experiment
from app.providers import ProviderError

from .conftest import ROOT


def test_health_and_list(client):
    assert client.get("/health").json() == {"status": "ok", "provider": "mock", "assistants": 3}
    ids = [a["id"] for a in client.get("/api/assistants").json()]
    assert "meeting-to-actions" in ids


def test_index_page_served(client):
    res = client.get("/")
    assert res.status_code == 200 and "Case Assistant Studio" in res.text


def test_chat_returns_structured_json(client):
    res = client.post(
        "/api/assistants/meeting-to-actions/chat",
        json={"message": "Anna sends the survey by Friday. We decided to drop region B."},
    )
    body = res.json()
    assert res.status_code == 200
    assert body["format_ok"] and set(body["data"]) == {"summary", "decisions", "action_items"}


def test_chat_reports_knowledge_sources(client):
    res = client.post(
        "/api/assistants/slide-headline-writer/chat",
        json={"message": "Revenue numbers grew 12% while costs stayed flat."},
    )
    assert any("slide-style-guide.md" in s for s in res.json()["sources"])


def test_chat_validation_errors(client):
    assert client.post("/api/assistants/nope/chat", json={"message": "x"}).status_code == 404
    assert client.post("/api/assistants/meeting-to-actions/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/assistants/meeting-to-actions/chat", json={"message": "   "}).status_code == 422


def test_provider_error_is_returned_with_hint(client, studio):
    class Broken:
        name = "claude"

        def generate(self, request):
            raise ProviderError("rate limited", "Wait a minute and try again.", retryable=True)

    studio.provider = Broken()
    res = client.post("/api/assistants/slide-headline-writer/chat", json={"message": "Some bullets."})
    assert res.status_code == 503 and res.json()["hint"].startswith("Wait")


def test_export_endpoint(client):
    res = client.get("/api/assistants/interview-synthesizer/export")
    assert res.status_code == 200 and "## Conversation starters" in res.text


def test_experiment_endpoint_writes_reports(client, settings):
    res = client.post("/api/experiments/headline-variants/run")
    body = res.json()
    assert res.status_code == 200
    assert {s["variant"] for s in body["summary"]} == {"baseline", "numbers-first", "strict-short"}
    assert (settings.reports_dir / "headline-variants.md").is_file()
    assert client.post("/api/experiments/..%2Fsecret/run").status_code == 404


def test_experiment_picks_best_variant(studio):
    spec = load_experiment(ROOT / "experiments" / "headline-variants.yaml")
    result = run_experiment(spec, studio.assistants, studio.provider, studio.knowledge)
    best = next(s for s in result["summary"] if s["variant"] == result["best_variant"])
    assert best["pass_rate"] == max(s["pass_rate"] for s in result["summary"])
    assert len(result["rows"]) == 6
