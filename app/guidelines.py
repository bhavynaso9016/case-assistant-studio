"""Index of the approved hotline guidelines (Markdown files with a short header).

Ranking works with German word stems, compounds and keywords. No vector database is needed for a few dozen pages."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from .errors import DataError
from .knowledge import split_markdown, tokenize

APPROVED = "freigegeben"
KEYWORD_LINE = "Suchbegriffe:"  # optional first line of a section, maintained by the guideline owner
MIN_COVERAGE = 0.45  # share of the question (weighted by word rarity) that a passage has to cover
_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})
_ENDINGS = ("ungen", "ung", "ern", "en", "em", "er", "es", "e", "n", "s", "t")
# German function words and phone chatter. They say nothing about the topic of a question.
_CHATTER = set("""
aber alle allem allen aller alles als also am an ander andere anderem anderen anderer anderes auch auf aus bei beim
bekomme bekommen bekommt bin bis bist bitte brauche brauchen braucht da damit danke dann darf das dass dein deine
deinem deinen deiner dem den denn der des die dies diese diesem diesen dieser dieses doch dort du durch dürfen eben
eigentlich ein eine einem einen einer eines einfach einig einige einmal er es etwas euch euer eure frage fragt für
geben gegen gerade gern gerne gewesen geworden gibt gleich hab habe haben habt hallo hat hatte hatten hier hin hinter
ich ihm ihn ihnen ihr ihre ihrem ihren ihrer ihres im in indem ins ist ja jede jedem jeden jeder jedes jetzt kann
kannst kein keine keinem keinen keiner kunde kunden kundin können könnt könnte machen macht mal man manche mein meine
meinem meinen meiner meines mich mir mit muss musste möchte müssen nach nennt neu neue neuen neues nicht nichts noch
nun nur ob oder ohne per reicht sagen sagt schon sehr seid sein seine seinem seinen seiner seines selbst sich sie sind
so solche soll sollen sollte sondern sonst tun um und uns unser unsere unserem unseren unserer unter viel vom von vor
wann war waren warst warum was weg weil weiter weiß welche welchem welchen welcher welches wenn wer werde werden wie
wieder will wir wird wirst wissen wo wollen wollte worden wurde während würde würden zu zum zur zwar zwischen über
""".split())


@dataclass(frozen=True)
class Passage:
    guideline_id: str
    title: str
    heading: str
    text: str
    version: int
    valid_from: str
    owner: str
    status: str
    valid: bool
    keywords: str

    @property
    def ref(self) -> str:
        return f"{self.guideline_id} / {self.heading}"

    @property
    def usable(self) -> bool:
        return self.valid and self.status == APPROVED


@dataclass(frozen=True)
class Hit:
    passage: Passage
    coverage: float
    sure: bool  # covers enough of the question and shares a heading word or search term


def _stem(word: str) -> str:
    word = word.lower().translate(_UMLAUTS)
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def stems(text: str) -> set[str]:
    """Word stems without function words. "Kfz-Vertrag" also counts as "Kfz" and "Vertrag"."""
    words = {part for w in tokenize(text) for part in (w, *w.split("-")) if len(part) > 2}
    return {_stem(w) for w in words - _CHATTER}


def match(term: str, words: set[str]) -> float:
    """1.0 for the same word, 0.7 for a part of a German compound (Schaden / Wasserschaden)."""
    if term in words:
        return 1.0
    return 0.7 if any(len(min(term, w, key=len)) >= 5 and (term in w or w in term) for w in words) else 0.0


def load_guidelines(folder: Path, today: date | None = None) -> list[Passage]:
    today = today or date.today()
    passages: list[Passage] = []
    for path in sorted(folder.glob("*.md")):
        _, _, rest = path.read_text(encoding="utf-8").partition("---\n")
        header, separator, body = rest.partition("\n---\n")
        try:
            meta = yaml.safe_load(header)
            start, end = meta["valid_from"], meta.get("valid_until")
            info = dict(guideline_id=meta["id"], title=meta["title"], version=int(meta["version"]),
                        valid_from=start.isoformat(), owner=meta["owner"], status=meta["status"],
                        valid=start <= today and (end is None or today <= end))
        except (yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError) as exc:
            raise DataError(f"{path.name}: the header is incomplete or invalid ({exc}).") from exc
        if not separator:
            raise DataError(f"{path.name}: the header must end with '---'.")
        for chunk in split_markdown(meta["title"], body):
            lines = chunk.text.splitlines()
            keywords = lines.pop(0).removeprefix(KEYWORD_LINE) if lines[0].startswith(KEYWORD_LINE) else ""
            passages.append(Passage(heading=chunk.heading, text=" ".join(" ".join(lines).split()),
                                    keywords=keywords.strip(), **info))
    return passages


class GuidelineIndex:
    def __init__(self, folder: Path, today: date | None = None):
        self.passages = load_guidelines(folder, today)
        self._words = {p: (stems(f"{p.heading} {p.keywords}"), stems(f"{p.title} {p.text}")) for p in self.passages}

    def _score(self, term: str, passage: Passage) -> float:
        """Heading and search terms count fully, the text itself a little less."""
        topic, text = self._words[passage]
        return max(match(term, topic), 0.8 * match(term, text))

    def rank(self, question: str, usable: bool = True) -> list[Hit]:
        """Passages that share at least one word with the question, best first."""
        terms = stems(question)
        pool = [p for p in self.passages if p.usable == usable]
        weight = {}
        for t in terms:
            found = sum(self._score(t, p) > 0 for p in pool)
            # Words that no guideline knows count half: they may be small talk or the actual topic.
            weight[t] = math.log(1 + len(pool) / found) if found else 0.5 * math.log(1 + len(pool))
        total = sum(weight.values())
        hits = []
        for p in pool:
            coverage = sum(w * self._score(t, p) for t, w in weight.items()) / total if total else 0
            if coverage:
                sure = coverage >= MIN_COVERAGE and bool(terms & self._words[p][0])
                hits.append(Hit(p, round(coverage, 2), sure))
        return sorted(hits, key=lambda h: (-h.sure, -h.coverage))


def evaluate(index: GuidelineIndex, questions_file: Path) -> list[dict]:
    """Runs the test questions. `expected: null` means that the search must not give an answer."""
    rows = []
    for case in yaml.safe_load(questions_file.read_text(encoding="utf-8")):
        hits = index.rank(case["question"])
        got = hits[0].passage.ref if hits and hits[0].sure else None
        shown = [h.passage.ref for h in hits[:3]]
        rows.append({**case, "got": got, "ok": got == case["expected"], "in_top3": case["expected"] in shown,
                     "wrong_answer": got is not None and got != case["expected"]})
    return rows
