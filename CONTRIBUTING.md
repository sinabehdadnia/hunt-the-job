# Contributing to Hunt the Job

Thank you for your interest in contributing to **Hunt the Job**!

## Core Principles

1. **Truthfulness & Grounding Are Sacred.** Never weaken the anti-hallucination guarantees in `src/resume_builder.py` or `src/letter.py`. Resumes must always be assembled deterministically from parsed CV blocks, and cover letters must pass both deterministic and LLM verification.
2. **100% Generic & Domain-Agnostic.** Never hardcode personal names, emails, file paths, specific cities/countries, or single-profession assumptions into `src/` or `main.py`. All user-specific settings belong in `data/preferences.yaml` (validated by `src/config.py`).
3. **Local-First & Safe by Default.** Keep the localhost GUI bound to `127.0.0.1` with Host-header validation and per-session token auth. Respect `robots.txt` and SSRF guards (`src/netsafe.py`) in all discovery sources.

## Development Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e . pytest ruff
cp -r data.example data
```

## Running Checks

Before opening a pull request, make sure both linting and the full test suite pass:

```bash
.venv/bin/ruff check .
.venv/bin/python -m pytest -q
```

All tests must run offline with mocked LLMs and temporary isolated databases/directories — never touch real user files in `data/` or `output/`.
