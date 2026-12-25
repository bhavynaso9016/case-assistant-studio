"""Follow-up tracker ("Wiedervorlage"): open points from notes, e-mails and claims, always with their source.

Points come from marked lines in the notes (data/notes/*.md) or are added by hand. A line such as
"Erledigt: ..." only suggests that a point is done; a person closes it."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Font

from .errors import DataError
from .guidelines import match, stems

KINDS = {"Zu entscheiden": "entscheidung", "Zahl fehlt": "zahl", "Offen": "offen"}
LABELS = {"entscheidung": "Zu entscheiden", "zahl": "Fehlende Zahlen", "offen": "Offene Rückmeldungen"}
MAX_BRIEF_ITEMS = 10  # keeps the meeting document on one page
_LINE = re.compile(r"^(?:[-*] )?(Offen|Zahl fehlt|Zu entscheiden|Entscheidung|Erledigt):\s*(.+)$")
_SCHEMA = """CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, owner TEXT NOT NULL,
    due TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'offen', closed_on TEXT, closed_note TEXT)"""


@dataclass(frozen=True)
class Item:
    id: int
    kind: str
    text: str
    owner: str
    due: str  # ISO date or ""
    source: str
    status: str
    closed_on: str | None = None
    closed_note: str | None = None


@dataclass(frozen=True)
class NoteLine:
    marker: str
    text: str
    owner: str
    due: str
    source: str


def german_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y") if iso else "kein Termin"


def _iso(value: str, where: str) -> str:
    try:
        return date.fromisoformat(value).isoformat() if value else ""
    except ValueError as exc:
        raise DataError(f"{where}: '{value}' is not a date (expected YYYY-MM-DD).") from exc


def read_notes(folder: Path) -> list[NoteLine]:
    lines = []
    for path in sorted(folder.glob("*.md")):
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            hit = _LINE.match(raw.strip())
            if not hit:
                continue
            text, *extras = [part.strip() for part in hit[2].split("|")]
            values = {k.strip().lower(): v.strip() for k, _, v in (e.partition(":") for e in extras)}
            source = f"{path.name}, Zeile {number}"
            lines.append(NoteLine(hit[1], text, values.get("wer", ""), _iso(values.get("bis", ""), source), source))
    return lines


class FollowUps:
    def __init__(self, data_dir: Path):
        self.notes_dir = data_dir / "notes"
        self.db = data_dir / "followups.db"
        with closing(self._connect()) as con, con:
            con.execute(_SCHEMA)
        self.sync()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def sync(self) -> int:
        """Adds new points from the notes. Running it again changes nothing."""
        return sum(self._insert(KINDS[n.marker], n.text, n.owner, n.due, n.source)
                   for n in read_notes(self.notes_dir) if n.marker in KINDS)

    def _insert(self, kind: str, text: str, owner: str, due: str, source: str) -> bool:
        # The line number may move when a note is edited, so it is not part of the key.
        key = hashlib.sha256(f"{source.split(',')[0]}|{kind}|{text}".encode()).hexdigest()
        with closing(self._connect()) as con, con:
            cursor = con.execute("INSERT OR IGNORE INTO followups (key, kind, text, owner, due, source) "
                                 "VALUES (?, ?, ?, ?, ?, ?)", (key, kind, text, owner, due, source))
            return cursor.rowcount == 1

    def add(self, text: str, source: str, owner: str = "", due: str = "", kind: str = "offen") -> bool:
        text, source = text.strip(), source.strip()
        if not text or not source:
            raise DataError("A follow-up needs a text and a source.")
        if kind not in LABELS:
            raise DataError(f"Unknown kind '{kind}'. Use one of: {', '.join(LABELS)}.")
        return self._insert(kind, text, owner.strip(), _iso(due.strip(), "due"), source)

    def items(self, status: str = "offen") -> list[Item]:
        with closing(self._connect()) as con:
            rows = con.execute("SELECT id, kind, text, owner, due, source, status, closed_on, closed_note "
                               "FROM followups WHERE status = ? ORDER BY due = '', due, id", (status,)).fetchall()
        return [Item(**dict(r)) for r in rows]

    def close(self, item_id: int, note: str, today: date) -> Item:
        note = note.strip()
        if not note:
            raise DataError("Please say how the point was settled. The note is kept as proof.")
        with closing(self._connect()) as con, con:
            changed = con.execute("UPDATE followups SET status = 'erledigt', closed_on = ?, closed_note = ? "
                                  "WHERE id = ? AND status = 'offen'", (today.isoformat(), note, item_id)).rowcount
        if not changed:
            raise DataError(f"Open follow-up {item_id} not found.", not_found=True)
        return next(i for i in self.items("erledigt") if i.id == item_id)

    def suggestions(self) -> dict[int, str]:
        """Open points that a later "Erledigt:" line probably settles, with the source of that line."""
        done = [n for n in read_notes(self.notes_dir) if n.marker == "Erledigt"]
        result = {}
        for item in self.items():
            words = stems(item.text)
            for note in done:
                if words and sum(match(w, stems(note.text)) for w in words) / len(words) >= 0.6:
                    result[item.id] = f"{note.text} ({note.source})"
        return result

    def overview(self, today: date) -> list[dict]:
        hints = self.suggestions()
        rows = []
        for item in self.items():
            warnings = [text for text, wrong in (("überfällig", bool(item.due) and item.due < today.isoformat()),
                                                 ("ohne Termin", not item.due), ("ohne Zuständige", not item.owner))
                        if wrong]
            rows.append({**asdict(item), "due_text": german_date(item.due), "warnings": warnings,
                         "maybe_done": hints.get(item.id, "")})
        return rows


def meeting_brief(tracker: FollowUps, today: date) -> dict:
    """The one-page meeting document: what to decide, which figures are missing, what is overdue or due soon."""
    soon = (today + timedelta(days=14)).isoformat()
    rows = [r for r in tracker.overview(today) if not r["due"] or r["due"] <= soon or r["kind"] == "entscheidung"]
    order = {"entscheidung": 0, "zahl": 1, "offen": 2}
    rows.sort(key=lambda r: (order[r["kind"]], r["due"] == "", r["due"]))
    shown = rows[:MAX_BRIEF_ITEMS]
    decided = [f"{n.text} ({n.source})" for n in read_notes(tracker.notes_dir) if n.marker == "Entscheidung"][-3:]
    total = len(tracker.items())
    return {
        "date": german_date(today.isoformat()),
        "sections": [{"title": title, "rows": [r for r in shown if r["kind"] == kind]}
                     for kind, title in LABELS.items()],
        "decided": decided,
        "left_out": total - len(shown),
        "total": total,
    }


def _row_text(row: dict) -> str:
    warnings = f" [{', '.join(row['warnings'])}]" if row["warnings"] else ""
    done = " Laut Notiz erledigt, bitte bestätigen." if row["maybe_done"] else ""
    return f"{row['text']} ({row['owner'] or 'offen'}, {row['due_text']}){warnings}{done}"


def brief_to_markdown(brief: dict) -> str:
    lines = [f"# Besprechung Geschäftsleitung, {brief['date']}"]
    for section in brief["sections"]:
        lines += ["", f"## {section['title']}", ""]
        lines += [f"- {_row_text(r)}  \n  Quelle: {r['source']}" for r in section["rows"]] or ["- nichts offen"]
    lines += ["", "## Zuletzt entschieden", "", *([f"- {d}" for d in brief["decided"]] or ["- keine Einträge"])]
    if brief["left_out"]:
        lines += ["", f"{brief['left_out']} weitere offene Punkte stehen in der Liste."]
    return "\n".join(lines) + "\n"


def brief_to_docx(brief: dict, path: Path) -> Path:
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2)
    page.top_margin = page.bottom_margin = Cm(1.6)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.paragraph_format.space_after = Pt(2)
    doc.core_properties.title = f"Besprechung Geschäftsleitung, {brief['date']}"
    doc.core_properties.author = doc.core_properties.comments = ""
    doc.add_heading(doc.core_properties.title, level=1)
    for section in brief["sections"]:
        doc.add_heading(section["title"], level=2)
        for row in section["rows"]:
            paragraph = doc.add_paragraph(style="List Bullet")
            run = paragraph.add_run(_row_text(row))
            if "überfällig" in row["warnings"]:
                run.font.color.rgb = RGBColor(0xB0, 0x3A, 0x2E)
            source = paragraph.add_run(f"\nQuelle: {row['source']}")
            source.font.size = Pt(8.5)
            source.font.color.rgb = RGBColor(0x5B, 0x66, 0x73)
        if not section["rows"]:
            doc.add_paragraph("nichts offen")
    doc.add_heading("Zuletzt entschieden", level=2)
    for text in brief["decided"] or ["keine Einträge"]:
        doc.add_paragraph(text, style="List Bullet")
    if brief["left_out"]:
        doc.add_paragraph(f"{brief['left_out']} weitere offene Punkte stehen in der Liste.")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def export_xlsx(tracker: FollowUps, today: date, path: Path) -> int:
    book = Workbook()
    sheet = book.active
    sheet.title = "Wiedervorlage"
    sheet.append(["Nr.", "Art", "Thema", "Zuständig", "Termin", "Hinweis", "Quelle"])
    rows = tracker.overview(today)
    for r in rows:
        due = date.fromisoformat(r["due"]) if r["due"] else ""
        sheet.append([r["id"], LABELS[r["kind"]], r["text"], r["owner"], due, ", ".join(r["warnings"]), r["source"]])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for cell in sheet["E"][1:]:
        cell.number_format = "DD.MM.YYYY"
    for column, width in zip("ABCDEFG", (6, 20, 60, 26, 12, 24, 36), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes, sheet.auto_filter.ref = "A2", sheet.dimensions
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return len(rows)
