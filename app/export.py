"""Exports an assistant as a setup sheet for other assistant builders, or as a short user guide
that can be handed out in trainings and workshops."""

from __future__ import annotations

from .assistants import AssistantConfig, SkillConfig, resolve
from .guardrails import Policy


def _format(config: AssistantConfig) -> str:
    return "JSON with keys " + ", ".join(config.output.json_keys) if config.output.format == "json" else "Markdown"


def setup_sheet(config: AssistantConfig, skills: dict[str, SkillConfig] | None = None) -> str:
    used, knowledge, tools = resolve(config, skills or {})
    skill_text = "".join(f"\n\n{s.instructions}" for s in used if s.instructions)
    starters = "\n".join(f"- {s}" for s in config.conversation_starters) or "- (none)"
    files = "\n".join(f"- knowledge/{k}" for k in knowledge) or "- (none)"
    tool_list = "\n".join(f"- {t}" for t in tools) or "- (none)"
    return f"""# Setup sheet: {config.name}

Copy these fields into a custom GPT builder or a similar assistant builder.

## Name
{config.name}

## Description
{config.description}

## Instructions
{config.instructions}{skill_text}

Output format: {_format(config)}.

## Conversation starters
{starters}

## Knowledge files to upload
{files}

## Actions / tools to connect
{tool_list}

## Before sharing with a team
- Run the matching experiment in `experiments/` and check the report.
- Confirm that the data colleagues will paste is allowed in the chosen tool.
"""


def user_guide(config: AssistantConfig, skills: dict[str, SkillConfig], policy: Policy) -> str:
    used, _, tools = resolve(config, skills)
    starters = "\n".join(f"- \"{s}\"" for s in config.conversation_starters) or "- Paste your text and press Send."
    example = f"\n## Example input\n\n```\n{config.example_input.strip()}\n```\n" if config.example_input else ""
    skill_lines = "\n".join(f"- **{s.name}**: {s.description}" for s in used) or "- (none)"
    rules = "\n".join(f"- {r}" for r in policy.usage_rules)
    blocked = ", ".join(f'"{m}"' for m in policy.blocked_markers)
    lookups = (f"\nThis assistant works as an agent: it can look things up itself ({', '.join(tools)}). "
               "The steps it took are listed under the answer.\n") if tools else ""
    masking = ("E-mail addresses, phone numbers, licence plates, IBANs and card numbers are replaced by "
               "placeholders before the text is sent to the AI model and are put back into the answer afterwards.\n"
               if policy.mask_personal_data else "")
    return f"""# User guide: {config.name}

For: {config.department}

## What it does

{config.description}
{lookups}
## How to start

1. Open the studio and pick **{config.name}** on the left.
2. Paste your text. You can start with one of these:
{starters}
3. Press **Send**, read the answer and check it before you use it.
{example}
## Skills it uses

{skill_lines}

## Safe use

{rules}
- Text that contains {blocked or "blocked markers"} is not sent to the AI model.
{masking}
> {policy.reply_notice}

## Feedback

Rate every answer with 👍 or 👎 and write one sentence about what was wrong. Poor answers become
test cases, so the next version of the assistant is checked against them.
"""
