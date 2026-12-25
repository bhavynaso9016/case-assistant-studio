"""Prompt experiments: run several instruction variants over the same test cases and compare them."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from .assistants import AssistantConfig, ConfigError
from .checks import CHECKS, run_check
from .guardrails import GuardrailError
from .providers import Provider, ProviderError
from .service import Runtime, run_assistant


class Variant(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    instructions: str | None = None
    append: str | None = None


class Case(BaseModel):
    input: str = Field(min_length=1)
    checks: list[dict[str, Any]] = Field(min_length=1)


class ExperimentSpec(BaseModel):
    name: str
    assistant: str
    variants: list[Variant] = Field(min_length=1)
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_checks(self) -> ExperimentSpec:
        for case in self.cases:
            for check in case.checks:
                if check.get("type") not in CHECKS:
                    raise ValueError(f"Unknown check type '{check.get('type')}'")
        return self


def load_experiment(path: Path) -> ExperimentSpec:
    try:
        return ExperimentSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError, OSError) as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc


@dataclass
class CaseResult:
    variant: str
    case: int
    passed: int
    total: int
    details: str
    output: str
    output_tokens: int


def _instructions(base: AssistantConfig, variant: Variant) -> str:
    text = variant.instructions or base.instructions
    return f"{text}\n\n{variant.append}" if variant.append else text


def run_experiment(
    spec: ExperimentSpec, assistants: dict[str, AssistantConfig], provider: Provider, runtime: Runtime
) -> dict[str, Any]:
    if spec.assistant not in assistants:
        raise ConfigError(f"Experiment '{spec.name}' uses unknown assistant '{spec.assistant}'")
    base = assistants[spec.assistant]
    rows: list[CaseResult] = []
    for variant in spec.variants:
        for number, case in enumerate(spec.cases, start=1):
            try:
                reply = run_assistant(base, case.input, provider, runtime, instructions=_instructions(base, variant))
                output, tokens = reply.text, reply.output_tokens
                results = [run_check(output, c) for c in case.checks]
            except (ProviderError, GuardrailError) as exc:
                output, tokens = f"ERROR: {exc} ({exc.hint})", 0
                results = [(False, "provider error")] * len(case.checks)
            rows.append(
                CaseResult(
                    variant=variant.name,
                    case=number,
                    passed=sum(ok for ok, _ in results),
                    total=len(results),
                    details="; ".join(
                        f"{'PASS' if ok else 'FAIL'} {c['type']}: {msg}"
                        for (ok, msg), c in zip(results, case.checks, strict=True)
                    ),
                    output=output,
                    output_tokens=tokens,
                )
            )
    summary = []
    for variant in spec.variants:
        mine = [r for r in rows if r.variant == variant.name]
        passed, total = sum(r.passed for r in mine), sum(r.total for r in mine)
        summary.append(
            {
                "variant": variant.name,
                "checks_passed": passed,
                "checks_total": total,
                "pass_rate": round(passed / total, 3) if total else 0.0,
                "avg_output_tokens": round(sum(r.output_tokens for r in mine) / len(mine), 1),
            }
        )
    # Best = highest pass rate; ties go to the shorter output (cheaper and easier to read).
    best = sorted(summary, key=lambda s: (-s["pass_rate"], s["avg_output_tokens"]))[0]["variant"]
    return {
        "experiment": spec.name,
        "assistant": spec.assistant,
        "provider": provider.name,
        "best_variant": best,
        "summary": summary,
        "rows": [r.__dict__ for r in rows],
    }


def write_reports(result: dict[str, Any], reports_dir: Path) -> tuple[Path, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = result["experiment"]
    csv_path, md_path = reports_dir / f"{stem}.csv", reports_dir / f"{stem}.md"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(result["rows"][0].keys()))
        writer.writeheader()
        writer.writerows(result["rows"])
    lines = [
        f"# Experiment: {stem}",
        "",
        f"Assistant: `{result['assistant']}` | provider: `{result['provider']}`",
        f"Best variant: **{result['best_variant']}**",
        "",
        "| Variant | Checks passed | Pass rate | Avg output tokens |",
        "|---|---|---|---|",
    ]
    for s in result["summary"]:
        lines.append(
            f"| {s['variant']} | {s['checks_passed']}/{s['checks_total']} | {s['pass_rate']:.0%} "
            f"| {s['avg_output_tokens']} |"
        )
    lines += ["", "## Case details", ""]
    for r in result["rows"]:
        lines.append(f"- **{r['variant']} / case {r['case']}**: {r['details']}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, md_path
