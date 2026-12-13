# Hunt the Job

> **AI came to take your job — so I used AI to build a tool that uses AI to help you get a job.**

[![CI](https://github.com/sinabehdadnia/hunt-the-job/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)

**Hunt the Job** is a **local-first, anti-hallucination** job-hunting workstation for Linux and macOS. It discovers roles across global job boards and company ATS feeds, scores them against your real CV and preferences, tailors **fact-checked ATS resumes & cover letters**, tracks your applications through **Applied → Interviewing → Offer**, and even helps fill out ATS forms with optional safety-gated **Auto-Apply**.

---

## Screenshots

| Find Jobs — Global Review Inbox & 1-Click Clipper | Saved Jobs — Verified Resume & Cover Letter Studio |
|---|---|
| ![Find Jobs Inbox](docs/screenshots/01-find-jobs-inbox.png) | ![Saved Jobs Studio](docs/screenshots/02-saved-jobs-studio.png) |

<p align="center">
  <img src="docs/screenshots/03-settings-providers-dark.png" alt="Setup & Settings — Local & Cloud OAuth Providers (Dark Mode)" width="85%" />
  <br />
  <em>Setup &amp; Settings (Dark Mode) — 4 first-class providers with live dynamic model discovery &amp; 1-click OAuth</em>
</p>

---

## Why Hunt the Job Exists

Most AI job tools take your resume, sprinkle in ten buzzwords you have never touched, and call it "tailoring." When a hiring manager asks about it in an interview, good luck.

Hunt the Job treats **truthfulness as a hard invariant**:

- **Zero Resume Fiction:** Resumes are assembled deterministically from parsed blocks of your `master_resume.md`. Every rephrased bullet passes deterministic + LLM fact-checking and falls back verbatim to your real CV if anything is invented.
- **4-Stage Verified Cover Letters:** Analyze posting → Map real CV evidence → Draft → Deterministic + LLM Fact-Check & Revise. Gaps are framed honestly instead of fabricated.
- **Prompt-Injection Defense:** Every scraped or pasted job description is wrapped in `<untrusted_job_posting>` delimiters so hostile postings cannot hijack your resume or scores.
- **Local-First & Private:** Your CV, SQLite database, OAuth tokens (`0600`), and generated PDFs stay on your machine. Run 100% locally with `llama.cpp` or `Strata`, or connect Google Cloud Vertex AI / OpenRouter with OAuth.

---

## Feature Highlights

- **Global Review Inbox (Triage):** Discover roles from zero-key worldwide remote boards, company ATS feeds (Greenhouse, Lever, Ashby, Personio, Recruitee, SmartRecruiters), custom career pages, and optional multi-country aggregators (Jooble, Adzuna). Approve or skip with keyboard shortcuts (`j` / `k` / `a` / `x`).
- **1-Click Browser Clipper:** Drag a private, token-authenticated bookmarklet onto your bookmarks bar and send any posting from **LinkedIn, Indeed, Glassdoor**, or any company career site straight into your local app — even under strict CSP/COOP headers.
- **Grounded Resume & Cover Letter Studio:** Inline Markdown editing, live HTML preview, smart hint chips from your saved facts, and one-click PDF re-rendering via Playwright Chromium.
- **Optional LLM-Assisted Auto-Apply:** Safety-gated Playwright form assistant with **Dry-Run Preview**, **Guided Auto-Fill** (opens visible browser so you review before submitting), and opt-in **Auto-Submit** — never submits on login-walled major boards and stops cleanly on CAPTCHAs or unanswered required fields.
- **Local RAG Memory & Style Learning:** Save confirmed facts (notice period, visa status, project metrics) and writing style samples that improve future tailoring without polluting your master CV.
- **Application Tracker:** Track every role across **Saved → Applied → Interviewing → Offer** with interview dates, stages, offer amounts, deadlines, outreach drafts, and full status history.
- **4 First-Class LLM Providers with 100% Dynamic Model Discovery:** Zero hardcoded model lists — models are discovered live from your local server/disk or cloud APIs.

---

## Architecture

```mermaid
flowchart LR
    A[Global Boards / ATS / Clipper] --> B[Normalize, Dedupe & Safety Gates]
    B --> C[(Local SQLite DB)]
    C --> D[Review Inbox Triage]
    D --> E[Multi-Dimensional Evaluator]
    E --> F[Deterministic CV-Block Resume Builder]
    E --> G[4-Stage Verified Cover Letter Pipeline]
    F --> H[Playwright PDF Engine]
    G --> H
    H --> I[Optional Guided / Auto-Apply]
    J[Local RAG Memory & Strengths] -.-> F
    J -.-> G
    K[LLM Layer: llama.cpp / Strata / Vertex / OpenRouter] -.-> E
    K -.-> F
    K -.-> G
    K -.-> I
```

---

## 60-Second Quick Start (Linux & macOS)

### One-Line Install (Recommended)

```bash
curl -fsSL https://raw.githubusercontent.com/sinabehdadnia/hunt-the-job/main/install.sh | bash
```

Then launch from any terminal:

```bash
hunt-the-job              # opens the local Web GUI (http://127.0.0.1:8765)
hunt-the-job --update     # pulls the latest release without touching data/
```

### Manual Install

```bash
git clone https://github.com/sinabehdadnia/hunt-the-job.git
cd hunt-the-job
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium
python main.py --gui
```

Open `http://127.0.0.1:8765` — the **2-minute Setup & Onboarding Wizard** will guide you through:
1. Uploading or pasting your Master CV (PDF, DOCX, or Markdown)
2. Setting target roles, locations, salary floor, and dealbreakers
3. Picking your LLM provider & live model (local or cloud OAuth)
4. Dragging the **1-Click Browser Clipper** to your bookmarks bar

*(Prefer CLI config? Run `cp -r data.example data` and edit `data/master_resume.md` and `data/preferences.yaml`.)*

---

## LLM Providers & OAuth Setup

Hunt the Job ships with **4 first-class providers** wired into the Top Bar and Settings **Provider + Dynamic Model** dropdowns. No model names are ever hardcoded — every provider fetches available models dynamically at runtime (with a custom model ID input fallback if offline).

| Provider | Type | Model Discovery | Authentication |
|---|---|---|---|
| **`llamacpp`** | Local managed `llama-server` | Live `GET /v1/models` + local `.gguf` files (`~/.cache/llama.cpp` or `model_path`) | Local API key |
| **`strata`** | Local managed `strata serve` | Live `GET /v1/models` + installed profile JSONs (`~/.local/share/strata/install/`, auto-sets `STRATA_PROFILE`) | Local API key |
| **`openrouter`** | Cloud | Live `GET https://openrouter.ai/api/v1/models` (with context length & pricing metadata) | **1-Click OAuth PKCE** in Settings, manual API key, or `OPENROUTER_API_KEY` |
| **`vertex`** | Google Cloud Vertex AI | Live `publishers/{publisher}/models` across Google & MaaS publishers | **Sign in with Google** (Desktop OAuth loopback) or `gcloud auth application-default login` (ADC) |

### Cloud Sign-In Notes
- **OpenRouter (1-Click OAuth PKCE):** Select `OpenRouter` in **Setup & Settings → AI Model Connection** and click **Sign in with OpenRouter**. Your key is exchanged via PKCE and stored locally in `data/.oauth_tokens.json` (`0600` permissions, gitignored).
- **Google Cloud Vertex AI:** Either run `gcloud auth application-default login` (detected automatically via ADC) **or** configure a Google Desktop OAuth Client ID in Settings and click **Sign in with Google**. Tokens refresh automatically and can be disconnected anytime.

---

## Global Job Sources

- **Global & Remote (no API key):** `himalayas`, `jobicy`, `weworkremotely`, `themuse`, `remotive`, `remoteok`
- **Company ATS & Career Pages:** `ats_boards` (Greenhouse, Lever, Ashby, Personio, Recruitee, SmartRecruiters), `career_pages` (schema.org `JobPosting` JSON-LD + Playwright fallback)
- **Multi-Country Aggregators (optional free API key):** `jooble` (60+ countries), `adzuna` (16+ countries)
- **Major Login-Walled Boards:** Never scraped against ToS — browse via the Quick-Search bar (**LinkedIn, Indeed, Glassdoor**) and import any role in one click with the **Browser Clipper**.

---

## CLI Reference

```bash
# Launch the local Web GUI (recommended)
python main.py --gui [--port 8765] [--no-browser]

# End-to-end hunt: discover -> evaluate -> tailor -> ranked digest
python main.py --hunt [--limit 20] [--sources himalayas ats_boards] [--min-score 75]

# Search global boards only
python main.py --search [--query "Backend Engineer"] [--location Remote] [--limit 20]

# Import a single posting URL or pasted text
python main.py --discover https://boards.greenhouse.io/company/jobs/12345
python main.py --paste --go
python main.py --add-text posting.txt --title "Senior Engineer" --company "Acme"

# Evaluate, tailor, track, and draft outreach
python main.py --evaluate [--force]
python main.py --tailor [--force]
python main.py --status
python main.py --track 12 interviewing --note "Technical round on Thursday"
python main.py --outreach 12 --kind followup
```

---

## Contributing & Issues

Contributions of all kinds are warmly welcome! Whether you want to:

- Report a bug or edge case ([Bug Report](.github/ISSUE_TEMPLATE/bug_report.md))
- Suggest a feature or UX improvement ([Feature Request](.github/ISSUE_TEMPLATE/feature_request.md))
- Add a new global job board or ATS adapter in `src/sources/`
- Improve Auto-Apply form detection or Web UI polish

Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR, and verify that both linting and the offline test suite pass cleanly:

```bash
.venv/bin/ruff check .
.venv/bin/python -m pytest -q
```

## License

[MIT](LICENSE)
