"""Claims assistant: takes over what the customer has already told us and drafts one targeted question.

Every value keeps its source (a quote from the message or the contract record). The message to the customer
is built from a template, so it can never promise cover."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

from .assistants import AssistantConfig
from .contracts import PLATE, find_contract, normal_plate
from .errors import DataError
from .providers import Provider
from .service import Runtime, run_assistant, validate_message
from .textcheck import contains_quote

ASSISTANT_ID = "schadenmeldung"
MAX_QUESTIONS = 3
_CLAIM_ID = re.compile(r"SM-\d{4}")
_RECEIVED = re.compile(r"^Eingang:\s*(\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)
_HEADER = re.compile(r"^(?:Eingang|Betreff):.*$", re.MULTILINE)
_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b")
_RELATIVE = {"vorgestern": 2, "gestern": 1, "heute": 0}
_TIME = re.compile(r"\b\d{1,2}(?:[:.]\d{2})? ?Uhr\b")
_REFERENCE = re.compile(r"(?:Aktenzeichen|Vorgangsnummer|Tagebuchnummer)[ :]*(?:lautet |ist )?([\w./-]*\d[\w/-]*)",
                        re.I)
_NEGATION = re.compile(r"\b(?:nicht|kein|keine|keinen|niemand|ohne)\b", re.I)
_LATER = re.compile(r"\b(?:kommt|kommen|reiche\w*|schicke\w*|folgt|folgen)\b.*\bnach\b", re.I)


@dataclass
class Known:
    key: str
    label: str
    value: str
    source: str


@dataclass
class ClaimResult:
    claim_id: str
    claim_type: str
    type_name: str
    contract: dict | None
    known: list[Known]
    missing: list[str]
    warnings: list[str]
    message: str
    notice: str
    written_by: str = "rules"
    rejected: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class ClaimDesk:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.types = yaml.safe_load((data_dir / "claim_types.yaml").read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        return [{"claim_id": p.stem, "subject": self._subject(p.read_text(encoding="utf-8"))}
                for p in sorted((self.data_dir / "claims").glob("SM-*.txt"))]

    @staticmethod
    def _subject(text: str) -> str:
        hit = re.search(r"^Betreff:\s*(.+)$", text, re.MULTILINE)
        return hit[1].strip() if hit else ""

    def text(self, claim_id: str) -> str:
        path = self.data_dir / "claims" / f"{claim_id}.txt"
        if not _CLAIM_ID.fullmatch(claim_id) or not path.is_file():
            raise DataError(f"Claim '{claim_id}' not found.", not_found=True)
        return path.read_text(encoding="utf-8")

    def process(self, text: str, claim_id: str = "", today: date | None = None, config: AssistantConfig | None = None,
                provider: Provider | None = None, runtime: Runtime | None = None) -> ClaimResult:
        text = validate_message(text)
        received = _RECEIVED.search(text)
        reference = date.fromisoformat(received[1]) if received else (today or date.today())
        body = _HEADER.sub("", text).strip()
        contract = find_contract(text, self.data_dir)
        kind = self._claim_type(text, contract)
        known, rejected, writer = [], [], "rules"
        warnings = [f"Eilt: In der Nachricht steht „{w}“. Bitte sofort anrufen."
                    for w in kind.get("urgent", []) if w in body.lower()]
        if contract:
            known.append(Known("contract_no", "Vertragsnummer", contract["contract_no"], "Vertragsbestand"))
        else:
            warnings.append("Kein eindeutiger Vertrag gefunden.")
        for spec in kind["fields"]:
            hit = _extract(spec, body, reference, contract)
            if hit:
                known.append(Known(spec["key"], spec["label"], *hit))
        found = {k.key for k in known}
        open_specs = [s for s in kind["fields"] if s["key"] not in found]
        if open_specs and config and provider and runtime and provider.name != "mock":
            extra, rejected, writer = _ask_model(open_specs, body, config, provider, runtime)
            known += extra
            found |= {k.key for k in extra}
        warnings += self._check(known, contract, kind, reference)
        missing = [s for s in kind["fields"] if s["key"] not in found]
        required = [s for s in missing if s.get("required", True)]
        questions = [s["question"] for s in required]
        if not contract:
            questions.insert(0, "Wie lautet Ihre Vertrags- oder Kundennummer?")
        return ClaimResult(
            claim_id=claim_id, claim_type=kind["id"], type_name=kind["name"], contract=contract, known=known,
            missing=[s["label"] + ("" if s.get("required", True) else " (kann nachgereicht werden)") for s in missing],
            warnings=warnings, message=_message(questions), rejected=rejected, written_by=writer,
            notice="Entwurf. Bitte vor dem Versand prüfen. Keine Aussage dazu, ob der Schaden versichert ist.",
        )

    def _claim_type(self, text: str, contract: dict | None) -> dict:
        lowered = text.lower()
        scores = {t["id"]: sum(w in lowered for w in t["words"]) for t in self.types}
        best = max(self.types, key=lambda t: (scores[t["id"]], bool(contract) and contract["branch"] == t["id"]))
        if not scores[best["id"]]:
            raise DataError("The type of claim is not clear. Known types: " + ", ".join(t["name"] for t in self.types))
        return best

    @staticmethod
    def _check(known: list[Known], contract: dict | None, kind: dict, reference: date) -> list[str]:
        warnings = []
        day = next((date.fromisoformat(k.value) for k in known if k.key == "date"), None)
        if day and day > reference:
            warnings.append("Das Schadendatum liegt nach dem Eingang der Meldung.")
        if contract:
            if day and not contract["start"] <= day.isoformat() <= contract["end"]:
                warnings.append(f"Das Schadendatum liegt außerhalb der Vertragslaufzeit ({contract['start']} bis "
                                f"{contract['end']}). Bitte vor dem Versand klären.")
            if contract["branch"] != kind["id"]:
                warnings.append(f"Der Vertrag {contract['contract_no']} gehört zu einer anderen Sparte.")
        return warnings


def _sentences(text: str) -> list[str]:
    # "Str. 5" or "18.12.2026" must not end a sentence, so a capital letter or a line break has to follow.
    flat = re.sub(r"(?<![.!?:,])\n(?!\n)", " ", text)
    return [" ".join(s.split()) for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ])|\n+", flat) if s.strip()]


def _extract(spec: dict, text: str, reference: date, contract: dict | None) -> tuple[str, str] | None:
    """Value and source for one field, or None if the message does not say it."""
    kind = spec["kind"]
    if kind == "date":
        return _find_date(text, reference)
    if kind == "time":
        hit = _TIME.search(text)
        return (hit[0], f"Nachricht: „{hit[0]}“") if hit else None
    if kind == "reference":
        hit = _REFERENCE.search(text)
        return (hit[1], f"Nachricht: „{hit[0]}“") if hit else None
    if kind == "plate_other":
        own = normal_plate(contract["object"]) if contract else ""
        others = [p for p in PLATE.findall(text) if normal_plate(p) != own]
        # Without a contract we cannot tell whose plate it is.
        return (others[0], f"Nachricht: „{others[0]}“") if contract and others else None
    for sentence in _sentences(text):
        if any(w in sentence.lower() for w in spec["words"]):
            if kind == "yes_no":
                value = "nein" if _NEGATION.search(sentence) else "folgt" if _LATER.search(sentence) else "ja"
                return value, f"Nachricht: „{sentence}“"
            return sentence, "Nachricht"
    return None


def _find_date(text: str, reference: date) -> tuple[str, str] | None:
    hit = _DATE.search(text)
    if hit:
        year = int(hit[3]) + (2000 if len(hit[3]) == 2 else 0)
        try:
            return date(year, int(hit[2]), int(hit[1])).isoformat(), f"Nachricht: „{hit[0]}“"
        except ValueError:
            return None
    for word, days in _RELATIVE.items():
        if re.search(rf"\b{word}\b", text, re.I):
            return ((reference - timedelta(days=days)).isoformat(),
                    f"Nachricht: „{word}“, gerechnet ab {reference:%d.%m.%Y}")
    return None


def _ask_model(specs: list[dict], text: str, config: AssistantConfig, provider: Provider,
               runtime: Runtime) -> tuple[list[Known], list[str], str]:
    """Asks the model only for fields the rules did not find. A value counts only with a word-for-word quote."""
    wanted = "\n".join(f"- {s['key']}: {s['label']}" for s in specs)
    reply = run_assistant(config, f"Gesuchte Angaben:\n{wanted}\n\nNachricht:\n{text}", provider, runtime)
    fields = (reply.data or {}).get("fields")
    known, rejected = [], []
    for spec in specs:
        entry = fields.get(spec["key"]) if isinstance(fields, dict) else None
        if not isinstance(entry, dict) or not entry.get("value"):
            continue
        value, quote = str(entry["value"]).strip(), str(entry.get("quote") or "")
        if not contains_quote(text, quote):
            rejected.append(f"{spec['label']}: „{value}“ verworfen, weil das Zitat nicht in der Nachricht steht.")
            continue
        if spec["kind"] == "date":
            try:
                value = date.fromisoformat(value).isoformat()
            except ValueError:
                rejected.append(f"{spec['label']}: „{value}“ ist kein gültiges Datum.")
                continue
        known.append(Known(spec["key"], spec["label"], value, f"KI, Nachricht: „{quote}“"))
    if not isinstance(fields, dict):
        rejected.append("Die KI-Antwort war unbrauchbar. Es gelten nur die Angaben aus den Regeln.")
    return known, rejected, reply.model


def _message(questions: list[str]) -> str:
    asked = questions[:MAX_QUESTIONS]
    if not asked:
        return ("Guten Tag,\n\nvielen Dank für Ihre Schadenmeldung. Alle nötigen Angaben liegen uns vor. Wir geben die "
                "Meldung an den Versicherer weiter und melden uns bei Ihnen.\n\nMit freundlichen Grüßen")
    lead = "fehlt uns noch eine Angabe" if len(asked) == 1 else "fehlen uns noch wenige Angaben"
    body = asked[0] if len(asked) == 1 else "\n".join(f"{n}. {q}" for n, q in enumerate(asked, start=1))
    return (f"Guten Tag,\n\nvielen Dank für Ihre Schadenmeldung. Damit wir sie an den Versicherer weitergeben können, "
            f"{lead}:\n\n{body}\n\nEine kurze Antwort auf diese E-Mail reicht.\n\nMit freundlichen Grüßen")
