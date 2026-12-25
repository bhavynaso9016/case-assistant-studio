"""Contract records from data/contracts.csv (stand-in for the broker's contract system)."""

from __future__ import annotations

import csv
import re
from pathlib import Path

PLATE = re.compile(r"\b[A-ZÄÖÜ]{1,3}-[A-ZÄÖÜ]{1,2} ?\d{1,4}[EH]?\b")


def normal_plate(plate: str) -> str:
    return plate.replace(" ", "").upper()


def load_contracts(data_dir: Path) -> list[dict[str, str]]:
    with (data_dir / "contracts.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def find_contract(text: str, data_dir: Path) -> dict[str, str] | None:
    """The contract named in a text: first by contract number, then by licence plate, then by customer number."""
    contracts = load_contracts(data_dir)
    plates = {normal_plate(p) for p in PLATE.findall(text)}
    for key in ("contract_no", "object", "customer_no"):
        if key == "object":
            hits = [c for c in contracts if normal_plate(c[key]) in plates]
        else:
            hits = [c for c in contracts if re.search(rf"\b{re.escape(c[key])}\b", text)]
        if len(hits) == 1:  # a customer number with several contracts is not a clear answer
            return hits[0]
    return None
