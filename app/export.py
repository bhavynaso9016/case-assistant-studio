"""Exports an assistant as a setup sheet for a ChatGPT custom GPT or a Claude Project."""

from __future__ import annotations

from .assistants import AssistantConfig


def setup_sheet(config: AssistantConfig) -> str:
    starters = "\n".join(f"- {s}" for s in config.conversation_starters) or "- (none)"
    knowledge = "\n".join(f"- knowledge/{k}" for k in config.knowledge) or "- (none)"
    fmt = "JSON with keys " + ", ".join(config.output.json_keys) if config.output.format == "json" else "Markdown"
    return f"""# Setup sheet: {config.name}

Copy these fields into the ChatGPT GPT builder (Configure tab) or into a Claude Project.

## Name
{config.name}

## Description
{config.description}

## Instructions
{config.instructions}

Output format: {fmt}.

## Conversation starters
{starters}

## Knowledge files to upload
{knowledge}

## Before sharing with a case team
- Run the matching experiment in `experiments/` and check the report.
- Confirm that the client data you plan to paste is allowed in the chosen tool.
"""
