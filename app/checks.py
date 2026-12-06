"""Simple, explainable rule checks used to compare prompt variants."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .prompts import parse_json_reply


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip().strip("*#").strip()
    return ""


def check_max_words(text: str, value: int) -> tuple[bool, str]:
    n = _words(text)
    return n <= value, f"{n} words (max {value})"


def check_headline_max_words(text: str, value: int) -> tuple[bool, str]:
    n = _words(_first_line(text))
    return n <= value, f"headline has {n} words (max {value})"


def check_contains_any(text: str, value: list[str]) -> tuple[bool, str]:
    found = [v for v in value if v.lower() in text.lower()]
    return bool(found), f"found {found}" if found else f"none of {value}"


def check_not_contains(text: str, value: list[str]) -> tuple[bool, str]:
    found = [v for v in value if v.lower() in text.lower()]
    return not found, f"contains {found}" if found else "ok"


def check_has_number(text: str, value: Any = None) -> tuple[bool, str]:
    ok = bool(re.search(r"\d", _first_line(text)))
    return ok, "headline has a number" if ok else "headline has no number"


def check_json_keys(text: str, value: list[str]) -> tuple[bool, str]:
    _, error = parse_json_reply(text, value)
    return error is None, error or "valid JSON with all keys"


CHECKS: dict[str, Callable[[str, Any], tuple[bool, str]]] = {
    "max_words": check_max_words,
    "headline_max_words": check_headline_max_words,
    "contains_any": check_contains_any,
    "not_contains": check_not_contains,
    "has_number": check_has_number,
    "json_keys": check_json_keys,
}


def run_check(text: str, spec: dict[str, Any]) -> tuple[bool, str]:
    kind = spec.get("type")
    if kind not in CHECKS:
        raise ValueError(f"Unknown check type '{kind}'. Available: {', '.join(sorted(CHECKS))}")
    return CHECKS[kind](text, spec.get("value"))
