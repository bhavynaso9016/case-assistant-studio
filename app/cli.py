"""Command line entry point: python -m app.cli <command> ..."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .assistants import ConfigError, load_all
from .config import Settings
from .experiments import load_experiment, run_experiment, write_reports
from .export import setup_sheet
from .knowledge import KnowledgeBase
from .providers import ProviderError, build_provider
from .service import run_assistant


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Case Assistant Studio")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list assistants")
    p_chat = sub.add_parser("chat", help="send one message to an assistant")
    p_chat.add_argument("assistant")
    p_chat.add_argument("message", help="text, or @path/to/file.txt")
    p_exp = sub.add_parser("experiment", help="run a prompt experiment")
    p_exp.add_argument("file", type=Path)
    p_export = sub.add_parser("export", help="print a custom GPT / Claude Project setup sheet")
    p_export.add_argument("assistant")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    try:
        assistants = load_all(settings.assistants_dir, settings.knowledge_dir)
        if args.command == "list":
            for a in assistants.values():
                print(f"{a.id:24} {a.name} - {a.description}")
            return 0
        if args.command in {"chat", "export"} and args.assistant not in assistants:
            print(f"Unknown assistant '{args.assistant}'. Try: {', '.join(assistants)}", file=sys.stderr)
            return 2
        if args.command == "export":
            print(setup_sheet(assistants[args.assistant]))
            return 0
        provider, knowledge = build_provider(settings), KnowledgeBase(settings.knowledge_dir)
        if args.command == "chat":
            message = args.message
            if message.startswith("@"):
                message = Path(message[1:]).read_text(encoding="utf-8")
            reply = run_assistant(assistants[args.assistant], message, provider, knowledge)
            print(json.dumps(reply.data, indent=2, ensure_ascii=False) if reply.data else reply.text)
            if not reply.format_ok:
                print(f"\n[warning] {reply.format_error}", file=sys.stderr)
            print(f"\n[{reply.provider}/{reply.model}] sources: {', '.join(reply.sources) or '-'}", file=sys.stderr)
            return 0
        result = run_experiment(load_experiment(args.file), assistants, provider, knowledge)
        _, md_path = write_reports(result, settings.reports_dir)
        print(md_path.read_text(encoding="utf-8"))
        return 0
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except ProviderError as exc:
        print(f"Provider error: {exc}\nWhat to do: {exc.hint}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
