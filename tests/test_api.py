from app.experiments import load_experiment, run_experiment
from app.providers import ProviderError

from .conftest import ROOT


def test_health_and_agents(client):
    health = client.get("/health").json()
    assert health["assistants"] == 3 and health["skills"] == 5 and health["masking"] is True
    agents = {a["id"]: a["agent"] for a in client.get("/api/assistants").json()}
    assert agents == {"buero-assistenz": True, "hotline-antwort": False, "schadenmeldung": False}
    assert "Case Assistant Studio" in client.get("/").text


def test_chat_validation_and_provider_errors(client, studio):
    assert client.post("/api/assistants/nope/chat", json={"message": "x"}).status_code == 404
    assert client.post("/api/assistants/buero-assistenz/chat", json={"message": "   "}).status_code == 422

    class Broken:
        name = "openai"

        def generate(self, request):
            raise ProviderError("rate limited", "Wait a minute and try again.", retryable=True)

    studio.provider = Broken()
    res = client.post("/api/assistants/buero-assistenz/chat", json={"message": "Offene Punkte?"})
    assert res.status_code == 503 and res.json()["hint"].startswith("Wait")


def test_guide_audit_and_feedback_without_personal_data(client, studio):
    assert "User guide: Büro-Assistenz" in client.get("/api/assistants/buero-assistenz/guide").text
    client.post("/api/assistants/buero-assistenz/chat", json={"message": "Leitung Vertrag"})
    assert client.get("/api/audit").json()[-1]["tools"] == ["list_followups"]
    body = {"rating": "down", "message": "Kunde: max@example.de", "reply": "r", "comment": "Quelle fehlt"}
    assert client.post("/api/assistants/buero-assistenz/feedback", json=body).status_code == 201
    assert "max@example.de" not in studio.feedback.path.read_text(encoding="utf-8")


def test_experiment_picks_best_variant(client, settings, studio):
    assert client.post("/api/experiments/hotline-antwort-varianten/run").status_code == 200
    assert (settings.reports_dir / "hotline-antwort-varianten.md").is_file()
    assert client.post("/api/experiments/..%2Fsecret/run").status_code == 404
    result = run_experiment(load_experiment(ROOT / "experiments" / "hotline-antwort-varianten.yaml"),
                            studio.assistants, studio.provider, studio.runtime)
    best = next(s for s in result["summary"] if s["variant"] == result["best_variant"])
    assert best["pass_rate"] == max(s["pass_rate"] for s in result["summary"]) and len(result["rows"]) == 4
