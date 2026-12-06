"""Collects consultant feedback on replies and turns poor replies into draft experiment cases."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

_LOCK = threading.Lock()


class FeedbackEntry(BaseModel):
    assistant_id: str
    rating: Literal["up", "down"]
    message: str = Field(min_length=1, max_length=20000)
    reply: str = Field(max_length=40000)
    comment: str = Field(default="", max_length=1000)
    created_at: str = ""


class FeedbackStore:
    """Append-only JSON Lines file, one line per rating."""

    def __init__(self, path: Path):
        self.path = path

    def add(self, entry: FeedbackEntry) -> FeedbackEntry:
        entry.created_at = entry.created_at or datetime.now(UTC).isoformat(timespec="seconds")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, self.path.open("a", encoding="utf-8") as fh:
            fh.write(entry.model_dump_json() + "\n")
        return entry

    def all(self, assistant_id: str | None = None) -> list[FeedbackEntry]:
        if not self.path.is_file():
            return []
        entries = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = FeedbackEntry.model_validate(json.loads(line))
            except (json.JSONDecodeError, ValueError):
                continue  # skip a damaged line instead of failing the whole report
            if assistant_id is None or entry.assistant_id == assistant_id:
                entries.append(entry)
        return entries

    def summary(self) -> list[dict]:
        stats: dict[str, dict] = {}
        for e in self.all():
            s = stats.setdefault(e.assistant_id, {"assistant_id": e.assistant_id, "up": 0, "down": 0})
            s[e.rating] += 1
        for s in stats.values():
            total = s["up"] + s["down"]
            s["satisfaction"] = round(s["up"] / total, 2) if total else 0.0
        return sorted(stats.values(), key=lambda s: s["satisfaction"])

    def draft_cases(self, assistant_id: str) -> str:
        """YAML draft of experiment cases from thumbs-down replies, to be reviewed and given checks."""
        cases = [
            {
                "input": e.message,
                "note": e.comment or "rated down, add a check that captures the problem",
                "checks": [{"type": "max_words", "value": 200}],
            }
            for e in self.all(assistant_id)
            if e.rating == "down"
        ]
        return yaml.safe_dump({"cases": cases}, sort_keys=False, allow_unicode=True)
