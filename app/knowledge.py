"""Very small keyword retrieval over Markdown knowledge files (no vector database needed).

Works for English and German text (umlauts included)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "has",
    "have",
    "in",
    "is",
    "it",
    "its",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "was",
    "we",
    "were",
    "will",
    "with",
    "you",
    "our",
    "their",
    "they",
    "not",
    "but",
    "can",
    "should",
    "what",
    "which",
    "how",
    # German
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "und", "oder", "ist", "sind",
    "ich", "sie", "wir", "es", "er", "mit", "für", "von", "zu", "zum", "zur", "auf", "im", "bei", "nicht",
    "mein", "meine", "meinen", "habe", "hat", "wie", "kann", "bitte", "auch", "noch", "aber", "als", "nach",
    "wenn", "wird", "werden", "uns", "ihr", "ihre", "ihnen", "dass", "so", "am", "aus", "hallo",
}
_WORD = re.compile(r"[^\W_][\w\-]+")


def tokenize(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text) if w.lower() not in _STOPWORDS}


@dataclass(frozen=True)
class Chunk:
    source: str
    heading: str
    text: str


def split_markdown(source: str, content: str) -> list[Chunk]:
    """Split a Markdown file into chunks at '#' headings."""
    chunks: list[Chunk] = []
    heading, lines = source, []
    for line in content.splitlines():
        if line.startswith("#"):
            if "".join(lines).strip():
                chunks.append(Chunk(source, heading, "\n".join(lines).strip()))
            heading, lines = line.lstrip("#").strip() or source, []
        else:
            lines.append(line)
    if "".join(lines).strip():
        chunks.append(Chunk(source, heading, "\n".join(lines).strip()))
    return chunks


class KnowledgeBase:
    def __init__(self, knowledge_dir: Path):
        self.knowledge_dir = knowledge_dir
        self._cache: dict[str, list[Chunk]] = {}

    def chunks_for(self, files: list[str]) -> list[Chunk]:
        result: list[Chunk] = []
        for name in files:
            if name not in self._cache:
                content = (self.knowledge_dir / name).read_text(encoding="utf-8")
                self._cache[name] = split_markdown(name, content)
            result.extend(self._cache[name])
        return result

    def search(self, files: list[str], query: str, top_k: int = 3) -> list[Chunk]:
        """Return the chunks that share the most keywords with the query (ties keep file order)."""
        query_words = tokenize(query)
        scored = []
        for index, chunk in enumerate(self.chunks_for(files)):
            overlap = len(query_words & tokenize(chunk.heading + " " + chunk.text))
            scored.append((overlap, -index, chunk))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        hits = [chunk for score, _, chunk in scored if score > 0][:top_k]
        # Always give the model at least the first chunk (usually the general rules).
        if not hits and scored:
            hits = [self.chunks_for(files)[0]]
        return hits
