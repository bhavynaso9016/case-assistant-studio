import yaml

from app.feedback import FeedbackEntry, FeedbackStore


def test_store_summary_and_draft_cases(tmp_path):
    store = FeedbackStore(tmp_path / "fb.jsonl")
    store.add(FeedbackEntry(assistant_id="a", rating="up", message="m1", reply="r1"))
    store.add(FeedbackEntry(assistant_id="a", rating="down", message="m2", reply="r2", comment="too long"))
    store.add(FeedbackEntry(assistant_id="b", rating="down", message="m3", reply="r3"))
    (tmp_path / "fb.jsonl").open("a").write("not json\n")
    summary = {s["assistant_id"]: s for s in store.summary()}
    assert summary["a"] == {"assistant_id": "a", "up": 1, "down": 1, "satisfaction": 0.5}
    assert summary["b"]["satisfaction"] == 0.0
    cases = yaml.safe_load(store.draft_cases("a"))["cases"]
    assert [c["input"] for c in cases] == ["m2"] and cases[0]["note"] == "too long"


def test_feedback_api_flow(client):
    body = {"rating": "down", "message": "notes", "reply": "bad", "comment": "missed owner"}
    res = client.post("/api/assistants/meeting-to-actions/feedback", json=body)
    assert res.status_code == 201 and res.json()["created_at"]
    assert client.get("/api/feedback/summary").json()[0]["down"] == 1
    assert "missed owner" in client.get("/api/assistants/meeting-to-actions/feedback/cases").text
    assert client.post("/api/assistants/meeting-to-actions/feedback", json={**body, "rating": "meh"}).status_code == 422
    assert client.post("/api/assistants/nope/feedback", json=body).status_code == 404
