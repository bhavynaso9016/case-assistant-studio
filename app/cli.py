"""Command line entry point: python -m app.cli <command> ..."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .assistants import ConfigError, load_all, load_skills
from .claims import ASSISTANT_ID as CLAIMS_ASSISTANT
from .claims import ClaimDesk, ClaimResult
from .config import Settings
from .errors import DataError
from .experiments import load_experiment, run_experiment, write_reports
from .export import setup_sheet, user_guide
from .followups import FollowUps, brief_to_docx, brief_to_markdown, export_xlsx, meeting_brief
from .guardrails import AuditLog, GuardrailError, load_policy
from .guidelines import evaluate
from .hotline import ASSISTANT_ID as HOTLINE_ASSISTANT
from .hotline import Hotline
from .knowledge import KnowledgeBase
from .providers import ProviderError, build_provider
from .service import Runtime, run_assistant


def _print_claim(result: ClaimResult) -> None:
    print(f"{result.claim_id} {result.type_name}".strip())
    for k in result.known:
        print(f"  {k.label}: {k.value}  [{k.source}]")
    print(f"  Es fehlt: {', '.join(result.missing) or 'nichts'}")
    for note in [*result.warnings, *result.rejected]:
        print(f"  Achtung: {note}")
    print(f"\n{result.message}\n\n({result.notice})")


def _followup_command(args: argparse.Namespace, tracker: FollowUps, settings: Settings) -> int:
    if args.command == "followups":
        for r in tracker.overview(settings.today):
            extra = "".join(f" [{w}]" for w in r["warnings"]) + (" [evtl. erledigt]" if r["maybe_done"] else "")
            print(f"{r['id']:3} {r['due_text']:12} {r['text']} ({r['owner'] or '-'}){extra}  <- {r['source']}")
        if args.xlsx:
            print(f"[saved] {export_xlsx(tracker, settings.today, args.xlsx)} rows in {args.xlsx}", file=sys.stderr)
    elif args.command == "close":
        item = tracker.close(args.id, args.note, settings.today)
        print(f"Erledigt: {item.text} ({item.closed_note})")
    else:
        brief = meeting_brief(tracker, settings.today)
        print(brief_to_markdown(brief))
        if args.docx:
            print(f"[saved] {brief_to_docx(brief, args.docx)}", file=sys.stderr)
    return 0


def _evaluate_hotline(hotline: Hotline, data_dir: Path) -> int:
    for name in ("hotline_questions.yaml", "hotline_questions_check.yaml"):
        rows = evaluate(hotline.index, data_dir / name)
        answerable = [r for r in rows if r["expected"]]
        print(f"{name}: {len(answerable)} questions with an approved answer, {len(rows) - len(answerable)} without")
        print(f"  right passage first and sure: {sum(r['ok'] for r in answerable)}/{len(answerable)}")
        print(f"  right passage shown:          {sum(r['in_top3'] for r in answerable)}/{len(answerable)}")
        print(f"  correctly no answer:          {sum(r['ok'] for r in rows if not r['expected'])}"
              f"/{len(rows) - len(answerable)}")
        for r in rows:
            if r["wrong_answer"]:
                print(f"  wrong suggestion: {r['question']} -> {r['got']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Case Assistant Studio")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list assistants")
    p_chat = sub.add_parser("chat", help="send one message to an assistant")
    p_chat.add_argument("assistant")
    p_chat.add_argument("message", help="text, or @path/to/file.txt")
    p_exp = sub.add_parser("experiment", help="run a prompt experiment")
    p_exp.add_argument("file", type=Path)
    sub.add_parser("skills", help="list reusable skills and the assistants that use them")
    for name, text in (("export", "print a setup sheet for an assistant builder"), ("guide", "print a user guide")):
        sub.add_parser(name, help=text).add_argument("assistant")
    sub.add_parser("ask", help="search the approved hotline guidelines").add_argument("question")
    sub.add_parser("eval-hotline", help="run the hotline test questions")
    sub.add_parser("claim", help="read a claim message").add_argument("claim", help="SM-1041, or @path/to/file.txt")
    p_list = sub.add_parser("followups", help="list open follow-ups")
    p_list.add_argument("--xlsx", type=Path, help="also save an Excel list")
    p_close = sub.add_parser("close", help="close a follow-up")
    p_close.add_argument("id", type=int)
    p_close.add_argument("note", help="how it was settled")
    p_brief = sub.add_parser("brief", help="one-page document for the next meeting")
    p_brief.add_argument("--docx", type=Path, help="also save a Word document")
    args = parser.parse_args(argv)

    try:
        settings = Settings.from_env()
        skills = load_skills(settings.skills_dir, settings.knowledge_dir)
        assistants = load_all(settings.assistants_dir, settings.knowledge_dir, skills)
        policy = load_policy(settings.policy_file)
        if args.command in {"followups", "close", "brief"}:
            return _followup_command(args, FollowUps(settings.data_dir), settings)
        if args.command == "list":
            for a in assistants.values():
                print(f"{a.id:24} [{a.department}] {a.name} - skills: {', '.join(a.skills) or '-'}")
            return 0
        if args.command == "skills":
            for s in skills.values():
                users = [a.id for a in assistants.values() if s.id in a.skills]
                print(f"{s.id:24} v{s.version} tools: {', '.join(s.tools) or '-'}; used by: {', '.join(users) or '-'}")
            return 0
        if args.command in {"chat", "export", "guide"} and args.assistant not in assistants:
            print(f"Unknown assistant '{args.assistant}'. Try: {', '.join(assistants)}", file=sys.stderr)
            return 2
        if args.command == "export":
            print(setup_sheet(assistants[args.assistant], skills))
            return 0
        if args.command == "guide":
            print(user_guide(assistants[args.assistant], skills, policy))
            return 0
        provider = build_provider(settings)
        runtime = Runtime(KnowledgeBase(settings.knowledge_dir), skills, settings.data_dir, policy,
                          AuditLog(settings.reports_dir / "audit.jsonl"))
        if args.command in {"ask", "eval-hotline"}:
            hotline = Hotline(settings.data_dir, settings.reports_dir / "hotline_gaps.jsonl", settings.today)
            if args.command == "eval-hotline":
                return _evaluate_hotline(hotline, settings.data_dir)
            answer = hotline.answer(args.question, assistants[HOTLINE_ASSISTANT], provider, runtime)
            print(answer.answer)
            if answer.source:
                print(f"\nQuelle: {answer.source['ref']}, Version {answer.source['version']}")
            for note in [answer.hint, *answer.to_check]:
                print(note) if note else None
            for other in answer.alternatives:
                print(f"Weitere Passage: {other['ref']}")
            return 0
        if args.command == "claim":
            desk = ClaimDesk(settings.data_dir)
            from_file = args.claim.startswith("@")
            text = Path(args.claim[1:]).read_text(encoding="utf-8") if from_file else desk.text(args.claim)
            _print_claim(desk.process(text, "" if from_file else args.claim, settings.today,
                                      assistants[CLAIMS_ASSISTANT], provider, runtime))
            return 0
        if args.command == "chat":
            message = args.message
            if message.startswith("@"):
                message = Path(message[1:]).read_text(encoding="utf-8")
            reply = run_assistant(assistants[args.assistant], message, provider, runtime)
            print(json.dumps(reply.data, indent=2, ensure_ascii=False) if reply.data else reply.text)
            if not reply.format_ok:
                print(f"\n[warning] {reply.format_error}", file=sys.stderr)
            for step in reply.steps:
                status = "ok" if step["ok"] else "error"
                print(f"[tool] {step['tool']} {step['arguments']} -> {status}", file=sys.stderr)
            print(f"\n[{reply.provider}/{reply.model}] sources: {', '.join(reply.sources) or '-'}; "
                  f"masked: {reply.masked or '-'}", file=sys.stderr)
            return 0
        result = run_experiment(load_experiment(args.file), assistants, provider, runtime)
        _, md_path = write_reports(result, settings.reports_dir)
        print(md_path.read_text(encoding="utf-8"))
        return 0
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except GuardrailError as exc:
        print(f"Blocked: {exc}\nWhat to do: {exc.hint}", file=sys.stderr)
        return 4
    except ProviderError as exc:
        print(f"Provider error: {exc}\nWhat to do: {exc.hint}", file=sys.stderr)
        return 3
    except DataError as exc:
        print(f"Data error: {exc}", file=sys.stderr)
        return 5
    except (ValueError, OSError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
