"""Checks model output against its source: numbers and identifiers, and word-for-word quotes."""

from __future__ import annotations

import re

_VALUE = re.compile(r"[\w./:,\-]*\d[\w./:,\-]*")


def _normal(token: str) -> str:
    return token.strip(".,:;/-").replace(",", ".").lower()


def unsupported_values(text: str, source: str) -> list[str]:
    """Numbers, dates and identifiers in `text` that do not appear in `source`."""
    known = {_normal(t) for t in _VALUE.findall(source)}
    found = {_normal(t): t.strip(".,:;/") for t in _VALUE.findall(text)}
    return [original for key, original in found.items() if key and key not in known]


def contains_quote(source: str, quote: str) -> bool:
    """True if the quote stands in the source word for word (line breaks and capital letters do not matter)."""
    def flat(text: str) -> str:
        return " ".join(text.split()).lower()

    return bool(quote.strip()) and flat(quote) in flat(source)
