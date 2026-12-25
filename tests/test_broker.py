"""Hotline search, claims assistant and follow-up tracker."""

import json
from datetime import date

import pytest
from docx import Document
from openpyxl import load_workbook

from app.errors import DataError
from app.followups import FollowUps, meeting_brief
from app.guidelines import GuidelineIndex, evaluate
from app.providers import LLMResult

TODAY = date(2026, 12, 28)


class Fixed:
    """Stands in for a live model: returns one prepared JSON reply."""

    name = "openai"

    def __init__(self, reply):
        self.reply, self.requests = reply, []

    def generate(self, request):
        self.requests.append(request)
        return LLMResult(json.dumps(self.reply, ensure_ascii=False), "openai", "test-model")


def ask(client, question):
    return client.post("/api/hotline/search", json={"question": question}).json()


def test_hotline_answers_with_source_from_an_approved_guideline(client):
    body = ask(client, "Kann ich meine neue IBAN am Telefon durchgeben?")
    assert body["found"] and body["source"]["ref"] == "RL-05 / Neue Bankverbindung" and body["source"]["version"] == 5
    assert "nicht am Telefon" in body["answer"] and body["written_by"] == "guideline"


@pytest.mark.parametrize("question,reason", [
    ("Ich bin krank und will meine Reise stornieren", "Status „Entwurf“"),
    ("Steinschlag in der Windschutzscheibe", "abgelaufen"),
])
def test_drafts_and_expired_guidelines_are_named_but_not_used(client, question, reason):
    body = ask(client, question + ", bitte an max@example.de")
    assert not body["found"] and body["source"] is None and reason in body["hint"]
    assert "max@example.de" not in json.dumps(client.get("/api/hotline/gaps").json())


def test_model_answer_is_used_only_if_it_fits_the_passage(client, studio):
    ref = "RL-04 / Notdienst und Trocknung"
    studio.provider = Fixed({"ref": ref, "answer": "Ja, den Notdienst dürfen Sie sofort beauftragen."})
    body = ask(client, "Darf ich selbst einen Installateur rufen?")  # the word search alone picks a wrong passage here
    assert body["source"]["ref"] == ref and body["written_by"] == "test-model"
    studio.provider = Fixed({"ref": ref, "answer": "Ja, bis 5.000 Euro."})
    body = ask(client, "Darf ich selbst einen Installateur rufen?")
    assert "5.000" not in body["answer"] and "5.000" in body["to_check"][0]
    studio.provider = Fixed({"ref": "RL-99 / Erfunden", "answer": "Ja."})
    assert ask(client, "neue IBAN")["written_by"] == "guideline"


def test_search_quality_does_not_get_worse(settings):
    index = GuidelineIndex(settings.data_dir / "guidelines", TODAY)
    rows = evaluate(index, settings.data_dir / "hotline_questions.yaml")
    assert sum(r["ok"] for r in rows) >= 26 and not any(r["wrong_answer"] and not r["expected"] for r in rows)


def test_guideline_with_incomplete_header_is_reported(tmp_path):
    (tmp_path / "x.md").write_text("---\nid: X\n---\n# A\ntext\n", encoding="utf-8")
    with pytest.raises(DataError, match="x.md"):
        GuidelineIndex(tmp_path, TODAY)


def test_claim_takes_over_known_details_and_asks_only_for_the_rest(client):
    text = client.get("/api/claims/SM-1041").text
    body = client.post("/api/claims/process", json={"text": text, "claim_id": "SM-1041"}).json()
    known = {k["key"]: k for k in body["known"]}
    assert known["date"]["value"] == "2026-12-20" and "gestern" in known["date"]["source"]
    assert known["injured"]["value"] == "nein" and body["contract"]["contract_no"] == "V-204815"
    assert body["missing"] == ["Kennzeichen des Gegners", "Polizei"]
    assert "Kennzeichen" in body["message"] and "Fotos" not in body["message"]
    assert "versichert" not in body["message"]


def test_claim_warnings(studio):
    desk = studio.claims
    expired = desk.process(desk.text("SM-1044"))
    assert "Vertragslaufzeit" in expired.warnings[0] and "Z-MN 417" in [k.value for k in expired.known]
    urgent = desk.process("Rohr geplatzt, das Wasser läuft noch! Kundennummer K-9999", today=TODAY)
    assert urgent.warnings[0].startswith("Eilt") and "Vertrags- oder Kundennummer" in urgent.message
    with pytest.raises(DataError, match="not clear"):
        desk.process("Guten Tag, bitte rufen Sie mich zurück.")
    with pytest.raises(DataError, match="not found"):
        desk.text("../contracts")


def test_model_values_need_a_quote_from_the_message(client, studio):
    studio.provider = Fixed({"fields": {
        "ownership": {"value": "Miete", "quote": "unsere Hausverwaltung"},
        "photos": {"value": "ja", "quote": "Fotos im Anhang"},
    }})
    text = ("Am 20.12.2026 ist ein Rohr geplatzt, Küche nass, Wasser abgestellt. K-2894. "
            "Ich habe unsere Hausverwaltung informiert.")
    body = client.post("/api/claims/process", json={"text": text}).json()
    assert {k["key"]: k["value"] for k in body["known"]}["ownership"] == "Miete"
    assert body["missing"] == ["Fotos"] and "Zitat" in body["rejected"][0]


def test_followups_keep_source_and_need_a_person_to_close(client, studio):
    items = client.get("/api/followups").json()
    assert len(items) == 7 and items[0]["source"] == "2026-12-10_jour-fixe.md, Zeile 6"
    assert items[0]["warnings"] == ["überfällig"] and "freigegeben" in items[0]["maybe_done"]
    assert studio.followups.sync() == 0  # importing the notes again adds nothing
    url = f"/api/followups/{items[0]['id']}/close"
    assert client.post(url, json={"note": " "}).status_code == 422
    assert client.post(url, json={"note": "Freigabe am 18.12."}).json()["closed_on"] == "2026-12-28"
    assert client.post(url, json={"note": "noch einmal"}).status_code == 404
    assert len(client.get("/api/followups").json()) == 6
    wrong_date = {"text": "Rückruf", "source": "SM-1041", "due": "morgen"}
    assert client.post("/api/followups", json=wrong_date).status_code == 422


def test_meeting_brief_stays_short_and_exports(client, studio, settings):
    tracker = FollowUps(settings.data_dir)
    for n in range(20):
        tracker.add(f"Rückmeldung {n}", "Test", "Innendienst", "2026-12-30")
    brief = meeting_brief(tracker, TODAY)
    assert sum(len(s["rows"]) for s in brief["sections"]) == 10 and brief["left_out"] == 17
    assert client.get("/api/followups/brief.docx").status_code == 200
    text = "\n".join(p.text for p in Document(settings.reports_dir / "besprechung.docx").paragraphs)
    assert "Zu entscheiden" in text and "17 weitere offene Punkte" in text
    assert client.get("/api/followups/list.xlsx").status_code == 200
    assert load_workbook(settings.reports_dir / "wiedervorlage.xlsx").active.max_row == 28
