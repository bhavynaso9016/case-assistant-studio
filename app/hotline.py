"""Hotline search: finds the matching passage in the approved guidelines and suggests an answer.

Only guidelines that are approved and currently valid are used. If they do not cover the question,
the search says so and logs the question as a gap instead of guessing an answer."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from .assistants import AssistantConfig
from .guardrails import mask_personal_data
from .guidelines import APPROVED, GuidelineIndex, Passage, match, stems
from .providers import Provider
from .service import Runtime, run_assistant, validate_message
from .textcheck import unsupported_values

ASSISTANT_ID = "hotline-antwort"
MAX_CANDIDATES = 3


@dataclass
class HotlineAnswer:
    question: str
    found: bool
    answer: str
    source: dict | None
    alternatives: list[dict] = field(default_factory=list)  # other passages that may fit
    to_check: list[str] = field(default_factory=list)
    hint: str = ""
    written_by: str = "guideline"  # "guideline" (word for word) or the model name

    def to_dict(self) -> dict:
        return asdict(self)


def _source(p: Passage) -> dict:
    return {"ref": p.ref, "title": p.title, "version": p.version, "valid_from": p.valid_from, "owner": p.owner,
            "passage": p.text}


class Hotline:
    def __init__(self, data_dir: Path, gap_file: Path | None = None, today: date | None = None):
        self.index = GuidelineIndex(data_dir / "guidelines", today)
        self.gap_file = gap_file

    def answer(self, question: str, config: AssistantConfig | None = None, provider: Provider | None = None,
               runtime: Runtime | None = None) -> HotlineAnswer:
        question = validate_message(question)
        hits = self.index.rank(question)[:MAX_CANDIDATES]
        if hits and config and provider and runtime and provider.name != "mock":
            result = self._ask_model(question, [h.passage for h in hits], config, provider, runtime)
            if result:
                return result
        if hits and hits[0].sure:
            best = hits[0].passage
            return HotlineAnswer(question, True, self._sentences(question, best), _source(best),
                                 [_source(h.passage) for h in hits[1:]])
        return self._gap(question, [h.passage for h in hits])

    def _ask_model(self, question: str, passages: list[Passage], config: AssistantConfig, provider: Provider,
                   runtime: Runtime) -> HotlineAnswer | None:
        """The model picks one of the passages and words the answer. None means: use the wording of the guideline."""
        listed = "\n\n".join(f"[{p.ref}]\n{p.text}" for p in passages)
        reply = run_assistant(config, f"Frage: {question}\n\nFreigegebene Passagen:\n{listed}", provider, runtime)
        data = reply.data or {}
        chosen = next((p for p in passages if p.ref == str(data.get("ref") or "").strip("[] ")), None)
        text = str(data.get("answer") or "").strip()
        if not chosen or not text:
            return None
        others = [_source(p) for p in passages if p is not chosen]
        invented = unsupported_values(text, chosen.text)
        if invented:
            return HotlineAnswer(question, True, self._sentences(question, chosen), _source(chosen), others,
                                 [f"KI-Antwort verworfen: „{v}“ steht nicht in der Richtlinie." for v in invented])
        return HotlineAnswer(question, True, text, _source(chosen), others, written_by=reply.model)

    @staticmethod
    def _sentences(question: str, passage: Passage) -> str:
        """The two sentences that fit the question best, word for word and in their original order."""
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ])", passage.text)
        terms = stems(question)
        scored = sorted(range(len(sentences)),
                        key=lambda i: (-sum(match(t, stems(sentences[i])) for t in terms), i))
        return " ".join(sentences[i] for i in sorted(scored[:2]))

    def _gap(self, question: str, candidates: list[Passage]) -> HotlineAnswer:
        hint = "Bitte an die Fachabteilung geben und einen Rückruf anbieten."
        blocked = self.index.rank(question, usable=False)
        if blocked and blocked[0].sure:
            p = blocked[0].passage
            reason = "ist abgelaufen oder noch nicht gültig" if p.status == APPROVED else f"hat den Status „{p.status}“"
            hint = f"{p.guideline_id} „{p.title}“ passt, {reason}. Zuständig: {p.owner}. {hint}"
        elif candidates:
            hint = f"Vielleicht passt eine der Passagen unten. Sonst: {hint}"
        if self.gap_file:
            entry = {"time": datetime.now(UTC).isoformat(timespec="seconds"),
                     "question": mask_personal_data(question).text}
            self.gap_file.parent.mkdir(parents=True, exist_ok=True)
            with self.gap_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return HotlineAnswer(question, False, "Keine sichere Antwort in den freigegebenen Richtlinien.", None,
                             [_source(p) for p in candidates], hint=hint)

    def gaps(self) -> list[dict]:
        if not self.gap_file or not self.gap_file.is_file():
            return []
        return [json.loads(line) for line in self.gap_file.read_text(encoding="utf-8").splitlines() if line.strip()]
