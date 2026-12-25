# Case Assistant Studio

A small internal AI platform for building, testing and sharing AI assistants. This edition is designed for an
**insurance broker**: it finds approved answers for hotline calls, reads claim messages and keeps track of open
points for the management.

All guidelines, customers, contracts and insurers in the example data are fictional. The guidelines are sample
texts and not insurance advice.

![Claims assistant](docs/screenshot.png)

## Features

| Feature | What it does |
|---|---|
| Hotline search | Finds the matching passage in the guidelines and suggests a short answer with source, version and owner. Only approved guidelines that are currently valid are used. If nothing fits, it says so, shows similar passages and logs the question as a gap. |
| Claims assistant | Takes over what the customer has already written (date, place, plate, police reference) and what the contract record says. It then drafts one message that asks only for the missing details. |
| Checks for claims | Warns when the damage date lies outside the contract period, when the contract belongs to another branch, or when water is still running. The message never says that a claim is insured. |
| Follow-up tracker | Collects open points, missing figures and pending decisions from meeting notes, e-mails and claims. Every entry keeps its source, and a person closes it with a short note. |
| Meeting sheet | One page in Word for the next management meeting: what to decide, which figures are missing, what is overdue. The full list can be exported to Excel. |
| Office agent | Answers questions about open points, guidelines and contracts with tool calling. |
| Safe use of AI | E-mail addresses, phone numbers, licence plates, IBANs and card numbers are masked before anything reaches the model. An audit log records requests without their text. |
| Checks on model output | A figure that is not in the guideline, or a claim detail without a word-for-word quote, is rejected. |

Without an API key the studio runs offline with its own rules. With a key, the model picks and words the hotline
answer, fills in claim details the rules did not find, and runs the office agent.

## Tech stack

Python 3.11+, FastAPI, Pydantic, SQLite, OpenAI Python SDK (any OpenAI-compatible endpoint), python-docx,
openpyxl, PyYAML, vanilla JavaScript, pytest, ruff.

## Installation and running

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # set OPENAI_API_KEY and OPENAI_MODEL, or leave empty for offline mode
uvicorn app.main:app --reload      # open http://localhost:8000
```

The same functions on the command line:

```bash
python -m app.cli ask "Kann ich meine neue IBAN am Telefon durchgeben?"
python -m app.cli claim SM-1041            # or @path/to/message.txt
python -m app.cli followups --xlsx reports/wiedervorlage.xlsx
python -m app.cli close 2 "Zahl liegt vor: 41"
python -m app.cli brief --docx reports/besprechung.docx
python -m app.cli eval-hotline
```

`.env.example` sets the date to 2026-12-28 because the sample notes are from December 2026. Leave `STUDIO_TODAY`
empty for daily use. Delete `data/followups.db` to reset the follow-up list. API documentation: `/docs`.

## Folder structure

```
case-assistant-studio/
├── app/
│   ├── guidelines.py, hotline.py   search in approved guidelines, answers, gaps
│   ├── claims.py, contracts.py     claim details, checks, message to the customer
│   ├── followups.py                follow-up tracker, meeting sheet, Excel list
│   ├── textcheck.py, guardrails.py checks on model output, masking, audit log
│   ├── service.py, tools.py        one assistant turn, agent tools
│   ├── main.py, cli.py             REST API and command line
│   ├── assistants.py, prompts.py, providers.py, knowledge.py, export.py
│   ├── experiments.py, checks.py, feedback.py
│   └── static/                     web page (German)
├── assistants/, skills/            YAML configuration
├── data/                           guidelines, claims, contracts, notes, claim types, test questions
├── experiments/, docs/, tests/
└── policy.yaml, requirements.txt, requirements-dev.txt, .env.example
```

## Testing

```bash
pytest -q        # 46 tests
ruff check .
```

`python -m app.cli eval-hotline` measures the offline word search:

| Question set | Right passage first and sure | Right passage shown | Correctly no answer |
|---|---|---|---|
| Used while building (29 questions) | 19 of 22 | 21 of 22 | 7 of 7 |
| Written afterwards (12 questions) | 4 of 9 | 8 of 9 | 3 of 3 |

The second row is the more realistic result. One of its questions got a wrong suggestion. The word search depends on the
search terms that each guideline owner maintains, so the page always shows the full passage and further matches.

## Limitations

- Not yet run with a live model. The model path is tested with prepared replies only.
- Masking works with patterns and does not recognise names.
- Claims and contracts are text and CSV files, not a connection to a mailbox or a broker system.
- There is no login. Run it locally, not on a public server.


