# Case Assistant Studio

A small tool for setting up, testing and sharing **custom AI assistants** (similar to custom GPTs or Claude Projects) for everyday consulting work, such as summarising interview notes, writing slide headlines or turning meeting notes into action items.

Each assistant is a short YAML file. The studio runs it on the **Claude API**, adds relevant knowledge files to the prompt, checks the output format, and makes it available through a **web UI**, a **REST API**, a **CLI** and an **n8n workflow**. Prompt changes can be compared with **prompt experiments** before an assistant is shared with a team.

> Personal project built by Bhavyan Asodariya to practise the work described in BCG's *Working Student – Applied AI* role: configuring AI tools for case teams, prompt optimisation, API integrations, quick prototypes and onboarding non-technical users.

## Features

| Feature | What it does |
|---|---|
| Assistant configs | `assistants/*.yaml`: name, description, instructions, conversation starters, knowledge files, output format (Markdown or JSON with required keys), effort and token limit. Validated on load with clear error messages. |
| Claude provider | Official `anthropic` Python SDK, model `claude-opus-5-5` by default, server-side fallback on refusals, effort setting per assistant, and errors translated into hints a consultant can act on (missing key, rate limit, network). |
| Offline mock provider | Deterministic stand-in used when no API key is set, so the UI, API, experiments and n8n flow can be tried without cost. It reshapes the input, it does not reason. |
| Knowledge retrieval | Markdown files are split at headings and the best-matching sections (keyword overlap) are added to the system prompt. No vector database needed. |
| Output checks | JSON replies are parsed (code fences tolerated) and checked for required keys; the UI shows a warning if the format is off. |
| Prompt experiments | `experiments/*.yaml` runs several instruction variants over the same test cases with rule-based checks (word limits, required words, numbers, JSON keys) and writes a CSV and Markdown report with the best variant. |
| Consultant feedback | Thumbs up/down with an optional comment under every answer, stored in `reports/feedback.jsonl`. `/api/feedback/summary` shows satisfaction per assistant, and `/api/assistants/{id}/feedback/cases` turns poorly rated answers into draft experiment cases, so the next prompt version is tested against real complaints. |
| Setup sheet export | Exports any assistant as a copy-paste sheet for the ChatGPT GPT builder or a Claude Project. |
| Web UI | Plain HTML/CSS/JavaScript page for non-technical users: pick an assistant, paste notes, get the result, export the setup sheet. |
| n8n workflow | `n8n/meeting-notes-to-actions.json`: webhook → HTTP Request to the studio API → JSON response with action items. |

## Tech stack

Python 3.11+, FastAPI, Pydantic, Anthropic Python SDK (Claude API), PyYAML, vanilla JavaScript, n8n, pytest, ruff.

## Installation and running

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # add ANTHROPIC_API_KEY to use Claude, leave empty for offline mode
uvicorn app.main:app --reload      # open http://localhost:8000
```

CLI examples:

```bash
python -m app.cli list
python -m app.cli chat slide-headline-writer "Online share grew from 18% to 31% since 2022."
python -m app.cli chat interview-synthesizer @notes.txt
python -m app.cli experiment experiments/headline-variants.yaml
python -m app.cli export interview-synthesizer > setup-sheet.md
```

API (interactive docs at `/docs`):

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | provider and number of assistants |
| GET | `/api/assistants` | list assistants |
| GET | `/api/assistants/{id}` | full configuration |
| POST | `/api/assistants/{id}/chat` | `{"message": "...", "history": []}` → reply, parsed JSON, sources, token usage |
| GET | `/api/assistants/{id}/export` | setup sheet (Markdown) |
| POST | `/api/assistants/{id}/feedback` | `{"rating": "up"|"down", "message", "reply", "comment"}` |
| GET | `/api/feedback/summary` | thumbs up/down and satisfaction per assistant |
| GET | `/api/assistants/{id}/feedback/cases` | draft experiment cases (YAML) from thumbs-down answers |
| GET | `/api/experiments` | list experiments |
| POST | `/api/experiments/{name}/run` | run an experiment and write reports to `reports/` |

### n8n

1. Start the studio on port 8000.
2. In n8n, import `n8n/meeting-notes-to-actions.json` and publish the workflow. If n8n runs in Docker, change the URL in the *Case Assistant Studio* node to `http://host.docker.internal:8000/...`.
3. Send notes to the webhook:

```bash
curl -X POST http://localhost:5678/webhook/meeting-notes \
  -H "Content-Type: application/json" \
  -d '{"notes": "Lea books the expert call by Monday. We decided to focus on the DACH market."}'
```

### Adding an assistant

Copy one of the files in `assistants/`, change `id` (must match the file name), name, description and instructions, and restart the server. Add Markdown knowledge files to `knowledge/` and list them under `knowledge:`.

## Folder structure

```
case-assistant-studio/
├── app/
│   ├── main.py          FastAPI app and routes
│   ├── cli.py           command line interface
│   ├── config.py        settings from environment variables
│   ├── assistants.py    YAML loading and validation
│   ├── knowledge.py     Markdown chunking and keyword retrieval
│   ├── prompts.py       system prompt builder, JSON reply parser
│   ├── providers.py     Claude provider and offline mock
│   ├── service.py       one assistant turn end to end
│   ├── checks.py        rule-based output checks
│   ├── experiments.py   prompt experiment runner and reports
│   ├── export.py        custom GPT / Claude Project setup sheet
│   ├── feedback.py      consultant ratings and draft test cases
│   └── static/          web UI (HTML, CSS, JavaScript)
├── assistants/          example assistant configs
├── knowledge/           example knowledge files
├── experiments/         example prompt experiment
├── n8n/                 importable n8n workflow
├── docs/ONBOARDING.md   short guide for consultants
├── tests/               pytest suite
├── requirements.txt, requirements-dev.txt, .env.example, pytest.ini, ruff.toml
```

## Testing

```bash
pytest -q        # 39 tests
ruff check .
```

The tests cover config validation, knowledge retrieval, prompt building, JSON parsing, all output checks, the Claude request format (model, effort, fallback beta) and error handling with a fake SDK client, every API route, the experiment runner and the feedback store.

What was checked manually on 2026-12-02 and 2026-12-06: the web UI in headless Chromium (assistant selection, sending, export, empty-input error, feedback buttons, no JavaScript errors), the CLI commands above, and the n8n workflow imported and published in n8n 2.50 and called end to end through its webhook.

**Limitations:** without an API key the studio uses the mock provider, whose replies are placeholders. The Claude integration is tested against a fake SDK client, not against the live API, so the first live run should be checked with a real key. Keyword retrieval is intentionally simple and works best with short, well-structured knowledge files. There is no login, so run it locally or behind company access control.

## Relevance to the BCG Applied AI role

| Job requirement | Where it shows up |
|---|---|
| Set up custom GPTs, prompt optimisation | assistant configs, setup sheet export, prompt experiments |
| Simple API-based integrations | REST API, Claude SDK integration, n8n webhook workflow |
| Build and test prototypes, iterate on feedback | consultant ratings that become experiment cases, experiment reports, offline mode |
| Agent and workflow design, structured experimentation | JSON outputs for downstream automation, variant comparison |
| Operational support and onboarding | web UI for non-technical users, `docs/ONBOARDING.md`, actionable error hints |
| Python, JavaScript, Claude, n8n | backend, frontend, provider and workflow |
