"""Safe use of AI: mask personal data before it reaches the model, block confidential input,
and keep an audit log that records what happened without storing the text itself."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from .assistants import ConfigError

_LOCK = threading.Lock()

_PATTERNS: dict[str, re.Pattern[str]] = {
    "EMAIL": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"),
    "CARD": re.compile(r"\b\d(?:[ -]?\d){12,18}\b"),
    "PLATE": re.compile(r"\b[A-ZÄÖÜ]{1,3}-[A-ZÄÖÜ]{1,2} ?\d{1,4}[EH]?\b"),
    "PHONE": re.compile(r"(?<![\w+])(?:\+\d{1,3}|0)[\d /-]{6,}\d(?!\d)"),
}


class GuardrailError(Exception):
    """The input was not sent to the model. `hint` says what the user can do instead."""

    def __init__(self, message: str, hint: str):
        super().__init__(message)
        self.hint = hint


class Policy(BaseModel):
    mask_personal_data: bool = True
    blocked_markers: list[str] = Field(default_factory=list)
    reply_notice: str = "AI-generated draft. Please check it before you use it."
    usage_rules: list[str] = Field(default_factory=list)


def load_policy(path: Path) -> Policy:
    if not path.is_file():
        return Policy()
    try:
        return Policy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc


def _luhn(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        n = int(ch)
        if i % 2 == parity:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


@dataclass
class Masked:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)  # placeholder -> original value

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for placeholder in self.mapping:
            kind = placeholder.strip("[]").rsplit("_", 1)[0]
            result[kind] = result.get(kind, 0) + 1
        return result


def mask_personal_data(text: str, masked: Masked | None = None) -> Masked:
    """Replace e-mail addresses, IBANs, card numbers, licence plates and phone numbers with placeholders like [EMAIL_1].
    The same value always gets the same placeholder, so the model can still refer to it."""
    result = masked or Masked(text)
    reverse = {v: k for k, v in result.mapping.items()}
    current = text
    for kind, pattern in _PATTERNS.items():

        def _replace(match: re.Match[str], kind: str = kind) -> str:
            value = match.group(0)
            digits = re.sub(r"\D", "", value)
            if kind == "CARD" and not _luhn(digits):
                return value
            if kind == "PHONE" and len(digits) < 8:
                return value
            if value not in reverse:
                number = sum(1 for p in result.mapping if p.startswith(f"[{kind}_")) + 1
                placeholder = f"[{kind}_{number}]"
                result.mapping[placeholder] = value
                reverse[value] = placeholder
            return reverse[value]

        current = pattern.sub(_replace, current)
    result.text = current
    return result


def unmask(text: str, masked: Masked) -> str:
    """Put the original values back into the reply, so the user gets a usable draft."""
    for placeholder, value in masked.mapping.items():
        text = text.replace(placeholder, value)
    return text


def check_blocked(text: str, policy: Policy) -> None:
    lowered = text.lower()
    hits = [m for m in policy.blocked_markers if m.lower() in lowered]
    if hits:
        raise GuardrailError(
            f"Input contains blocked content ({', '.join(hits)}) and was not sent to the AI model.",
            "Remove confidential parts or passwords, or ask IT whether an approved internal model can be used.",
        )


class AuditLog:
    """JSON Lines file with one entry per request: who, which skills and tools, what was masked. No text."""

    def __init__(self, path: Path):
        self.path = path

    def write(self, **entry: Any) -> None:
        entry = {"time": datetime.now(UTC).isoformat(timespec="seconds"), **entry}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in lines if line.strip()]
