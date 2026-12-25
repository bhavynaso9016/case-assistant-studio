"""Tools that agent assistants may call. Each tool is small, read-only and validated."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import find_contract
from .errors import DataError
from .followups import FollowUps
from .guidelines import GuidelineIndex
from .knowledge import KnowledgeBase

MAX_ARG_CHARS = 300


@dataclass
class ToolContext:
    knowledge: KnowledgeBase
    knowledge_files: list[str]
    data_dir: Path


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    run: Callable[[dict[str, Any], ToolContext], str]

    def spec(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                  "parameters": self.parameters}}


def _query_schema(description: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"query": {"type": "string", "description": description}},
        "required": ["query"],
        "additionalProperties": False,
    }


def search_guidelines(args: dict[str, Any], ctx: ToolContext) -> str:
    hits = GuidelineIndex(ctx.data_dir / "guidelines").rank(args["query"])[:3]
    if not hits:
        return "No approved guideline covers this question."
    return "\n\n".join(f"[{p.ref}, version {p.version}]\n{p.text}" for p in (h.passage for h in hits))


def lookup_contract(args: dict[str, Any], ctx: ToolContext) -> str:
    contract = find_contract(args["query"], ctx.data_dir)
    return json.dumps(contract, ensure_ascii=False) if contract else f"No contract found for '{args['query']}'."


def list_followups(args: dict[str, Any], ctx: ToolContext) -> str:
    query = args["query"].lower()
    items = FollowUps(ctx.data_dir).items()
    hits = [i for i in items if query in f"{i.text} {i.owner} {i.kind}".lower()] or items
    return json.dumps([{"text": i.text, "owner": i.owner, "due": i.due, "source": i.source} for i in hits[:15]],
                      ensure_ascii=False)


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool("search_guidelines", "Search the approved hotline guidelines. Returns passages with their source.",
             _query_schema("The question in German"), search_guidelines),
        Tool("lookup_contract", "Read one contract by contract number, customer number or licence plate.",
             _query_schema("For example V-204815, K-3107 or C-AB 1234"), lookup_contract),
        Tool("list_followups", "List open follow-ups with owner, due date and source.",
             _query_schema("Person, department or topic; anything else lists all"), list_followups),
    ]
}


def specs(names: list[str]) -> list[dict[str, Any]]:
    return [TOOLS[n].spec() for n in names]


def execute(name: str, raw_arguments: str, allowed: list[str], ctx: ToolContext) -> tuple[str, bool]:
    """Run one tool call. Problems are returned as text for the model instead of crashing the turn."""
    if name not in allowed:
        return f"ERROR: tool '{name}' is not available to this assistant.", False
    try:
        args = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError:
        return "ERROR: arguments are not valid JSON.", False
    if not isinstance(args, dict):
        return "ERROR: arguments must be a JSON object.", False
    tool = TOOLS[name]
    for param in tool.parameters.get("required", []):
        value = args.get(param)
        if not isinstance(value, str) or not value.strip():
            return f"ERROR: '{param}' must be a non-empty string.", False
        args[param] = value.strip()[:MAX_ARG_CHARS]
    try:
        return tool.run(args, ctx), True
    except (OSError, KeyError, DataError, sqlite3.Error) as exc:
        return f"ERROR: {name} failed ({exc}).", False
