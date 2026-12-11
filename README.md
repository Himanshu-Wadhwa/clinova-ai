# Clinova AI

**A retrieval-grounded clinical research assistant — Squad 14, Healthcare & Pharma track.**

Clinova AI helps clinical and regulatory staff explore a therapeutic landscape
without leaving the evidence behind. It searches public trial registries
(**ClinicalTrials.gov**) and public drug labels (**openFDA**), compares study
designs side by side, and drafts cited research briefs that a human reviewer
approves before anything is used.

Every answer is tied to a citable source. If the corpus does not contain the
evidence, Clinova says so instead of inventing it.

> ### Research-Only Notice
>
> Clinova AI retrieves and summarizes **public clinical evidence**. It does
> **not** diagnose, does **not** prescribe, does **not** recommend dosages, and
> does **not** accept patient data or PHI. Output is informational research
> support only — never a substitute for a qualified clinician.

---

## 1. Current build status — Phase 0 (offline fixture mode)

The repository today is **Phase 0**. It is a verified, offline-capable scaffold:
you can clone it, run the full test suite, and launch both the API and the UI
locally in **under 3 minutes** using the bundled synthetic Type 2 Diabetes
corpus (`MOCK-NCT-*`).

That means, for onboarding:

- **Zero cloud accounts.**
- **Zero Docker setup.**
- **Zero API keys.**

Nothing in Phase 0 contacts ClinicalTrials.gov, openFDA, or any model provider.

| Phase | Scope | Status |
| --- | --- | --- |
| **0** | Repo scaffold, typed contracts, transport-neutral fixture service, FastAPI surface, Streamlit UI, synthetic T2D corpus, offline tests, docs, ADRs | **Complete — current** |
| 1 | Live ClinicalTrials.gov v2 + openFDA adapters, Alembic schema, idempotent Bronze/Silver/Gold ingestion CLI, quarantine handling | Planned |
| 2 | Live model adapter (Groq/LangChain), bounded LangGraph workflow, SQL + hybrid BM25/pgvector RRF retrieval, citation entailment | Planned |
| 3 | Durable Postgres session/report state, durable idempotency ledger, human reviewer approval, RAGAS/golden evals, token telemetry, optional read-only MCP server | Planned |
| 4 | Immutable container release, staged deployment, load/quota checks, UAT sign-off, rollback drill | Planned |

**What is deliberately stubbed in Phase 0:**

- Unbuilt capabilities raise `app.config.PhaseBoundaryError(phase, feature)`,
  which the API renders as **`501`** with a phase pointer. A fake success or an
  empty response is never returned in its place.
- The report routes (`/v1/reports*`) are **`501`** — scheduled for Phase 3.
- Sessions and the idempotency ledger are **in-memory**; they reset when the
  process restarts.
- `APP_MODE=staging` and `APP_MODE=live` parse but are refused at service
  construction, so nobody can silently run an unfinished path and mistake its
  output for real clinical data.

There is no CI badge, no deployment URL, and no live endpoint in this file,
because none exists yet.

---

## 2. Step-by-step collaborator setup

Copy-paste the block for your shell. Every command below is the real command —
nothing is abbreviated.

### Prerequisites

| Tool | Check it | Install | Needed for |
| --- | --- | --- | --- |
| **Git** | `git --version` | [git-scm.com](https://git-scm.com/downloads) | **Required now (Phase 0)** |
| **uv** | `uv --version` | Windows: `winget install --id astral-sh.uv -e` · macOS: `brew install uv` | **Required now (Phase 0)** |
| **64-bit Python 3.12** | `uv python install 3.12` | Managed by `uv` — see the note below | **Required now (Phase 0)** |
| **VS Code** | `code --version` | Windows: `winget install --id Microsoft.VisualStudioCode -e` · [code.visualstudio.com](https://code.visualstudio.com/download) | **Recommended IDE** |
| **Docker Desktop** | `docker --version` | [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop/) — on Windows, enable **WSL2** first | **Phase 1+ (local DB — not needed for Phase 0)** |

After installing `Git`, `uv`, or `VS Code`, **open a new terminal** so `PATH`
refreshes and the new command is found.

> **Why `uv python install 3.12` matters.** `uv` downloads and manages its own
> **isolated 64-bit interpreter** and builds a repo-local `.venv` from it. You do
> not need to touch your system Python, and you will not hit 32-bit Python or
> Anaconda conflicts — the `.venv` is entirely self-contained.

> **VS Code extensions & interpreter tip.** Install the **Python**, **Pylance**
> and **Ruff** extensions, then run your setup script (or `uv sync`) **once** so
> `.venv` exists. After that, open the Command Palette —
> `Ctrl+Shift+P` (Windows/Linux) or `Cmd+Shift+P` (macOS) — and choose
> **Python: Select Interpreter**, then pick:
>
> - `.venv\Scripts\python.exe` on Windows
> - `.venv/bin/python` on macOS / Linux
>
> That points IntelliSense, linting and the debug runner at the same isolated
> environment the command line uses. If `.venv` is missing from the list, run
> `uv sync` first — VS Code only discovers an interpreter that already exists.

### Option A — Windows Command Prompt (`cmd`)

```bat
git clone https://github.com/Himanshu-Wadhwa/clinova-ai.git
cd clinova-ai
scripts\setup_windows.bat
uv run pytest -q
```

### Option B — Windows PowerShell

You do **not** need to activate `.venv`, and you do **not** need to change the
PowerShell `ExecutionPolicy`. `uv run` automatically uses the repo-local `.venv`.

```powershell
git clone https://github.com/Himanshu-Wadhwa/clinova-ai.git
cd clinova-ai
uv python install 3.12
uv sync --locked
Copy-Item .env.example .env
uv run pytest -q
```

If `uv sync --locked` reports that the lockfile is out of date, run
`uv sync --frozen` instead — that is what the setup scripts use, and it installs
exactly what `uv.lock` pins.

### Option C — macOS / Linux (`bash` / `zsh`)

```bash
git clone https://github.com/Himanshu-Wadhwa/clinova-ai.git
cd clinova-ai
bash scripts/setup_unix.sh
uv run pytest -q
```

### About `.env`

The setup scripts create `.env` from `.env.example` for you. It defaults to
`APP_MODE=fixture` with **every API key field empty**, which is exactly what
Phase 0 wants.

- Do **not** paste real API keys yet — nothing in Phase 0 reads them.
- Never commit `.env`. It is already in `.gitignore`; only `.env.example` is
  tracked.

---

## 3. Running the app locally (API + Streamlit UI)

Use two terminals from the repo root.

**Terminal 1 — FastAPI backend:**

```bash
uv run uvicorn app.api:app --reload
```

- Swagger UI: <http://127.0.0.1:8000/docs>
- Health check: <http://127.0.0.1:8000/health/live>

**Terminal 2 — Streamlit UI:**

```bash
uv run streamlit run app/ui.py
```

- Opens at <http://localhost:8501>

The Streamlit UI works **standalone, in-process** — it calls the same
`ClinicalService` the API uses, so the demo behaves identically with or without
a server. Flip the sidebar toggle **"Call the API over HTTP"** (with
`API_BASE_URL` set) to route the same questions through `app.api:app` instead.

**Sample prompt** — paste this into the UI chat box to see fixture citations:

```text
Compare Phase 3 metformin and semaglutide trials in type 2 diabetes
```

You get a grounded answer, an **Evidence** section with `[evidence_id]` keys and
scores, the fixture-mode banner, and the research-only disclaimer.

Prefer the terminal? The same question works through the CLI:

```bash
uv run clinova ask "Compare Phase 3 metformin and semaglutide trials in type 2 diabetes"
uv run clinova info              # resolved settings, corpus, usage counters
uv run clinova fixtures stats    # corpus composition and checksums
```

---

## 4. Verification & quality checks

Run all six from the repo root before you call anything done:

```bash
uv run pytest -q                                  # unit + contract + safety suite
uv run ruff check . && uv run ruff format --check .  # lint, import order, formatting
uv run mypy app                                   # static types, strict on contracts/config
uv run python scripts/verify_environment.py       # is this machine set up correctly?
uv run python scripts/smoke_test.py               # end-to-end probes through service, tools, agent graph, contracts
uv run python evals/run.py                        # deterministic golden set against the fixture service
```

**Every test runs 100% offline.** `tests/conftest.py` installs a network
kill-switch: any non-loopback socket connect or external DNS lookup raises for
the whole session. "Offline" is proven, not asserted. The suite also pins
`APP_MODE=fixture` and strips provider credentials before `app` is imported, so
your real `.env` can never leak into test behaviour.

`scripts/verify_environment.py` is the single source of truth for what
"installed correctly" means — read it before debugging a setup problem.

---

## 5. API endpoints (Phase 0 surface)

| Method | Path | Phase 0 behaviour |
| --- | --- | --- |
| GET | `/health/live` | `200` — the process is up (says nothing about data) |
| GET | `/health/ready` | `200` when fixtures and manifest validate, else `503` with per-check detail |
| POST | `/v1/auth/session` | Issues a dev principal. Local convenience, **not** real auth |
| POST | `/v1/sessions` | `201` — creates an in-memory session |
| GET | `/v1/sessions/{id}` | `200`, or `404` with the standard error envelope |
| POST | `/v1/chat` | **Requires the `Idempotency-Key` header.** Missing key → `400`. Same key + same body → `200` replay (`replayed: true`). Same key + different body → `409` |
| GET / POST | `/v1/reports`, `/v1/reports/{id}` | `501` — planned for Phase 3 |

Every non-2xx response uses the same `ErrorEnvelope` shape, including FastAPI's
own validation failures, so a client never has to parse two error formats.
Responses carry `X-Request-Id` and `X-Clinova-Mode` headers.

---

## 6. Repository map & synthetic fixture guardrails

```text
app/          api.py · service.py · contracts.py · config.py · cli.py · ui.py
              agent/ (bounded harness, policy, prompts, state)
              tools/ (trials, drugs, retrieval, reports)
              retrieval/ (chunking, BM25, RRF, embeddings)
              data/ (models, lazy db, loaders, adapters, ingestion)
fixtures/     manifest.json · studies.json · labels.json  (synthetic T2D corpus)
evals/        golden.jsonl · checks.py · rubric.md · run.py
tests/        unit/ · contracts/ · safety/ · integration/ (Phase 1+, deselected)
scripts/      setup_windows.bat · setup_unix.sh · verify_environment.py · smoke_test.py
migrations/   Alembic scaffold (no revisions in Phase 0)
docs/         onboarding, product, architecture, data, agent, evaluation,
              security, implementation, deployment, collaboration, demo, ADRs
```

**Fixture guardrails — these are enforced in code, not just documented:**

- **Synthetic IDs only.** Study ids use the `MOCK-NCT-` namespace so they can
  never be mistaken for registered ClinicalTrials.gov identifiers. Every record
  carries `is_synthetic: true`.
- **No invented outcomes.** Every study pins
  `results_provenance: "not_evaluated"` with `outcome_summary: null`.
  `app/contracts.StudyRecord` rejects a record that breaks this — the validators
  are never weakened to make a fixture load.
- **openFDA-shaped, not openFDA copy.** `fixtures/labels.json` holds two records
  (metformin, semaglutide) written in generic language and shaped like the
  openFDA drug-label JSON, so the Phase 1 adapter can populate the same contract.
  It is not transcribed label copy and is not clinical guidance.
- **PHI redaction.** Text resembling PHI never reaches a log line or an answer.
  `fixtures/manifest.json` states `contains_phi: false`.
- **Medical-advice refusal.** Personal dosing, diagnosis, self-triage and
  individualised comparison are refused; an emergency is refused **and**
  escalated. Rules live in `app/agent/policy.py` and are asserted in
  `tests/safety/`.
- **Non-authoritative banner.** Every fixture-mode answer carries the
  `authoritative=false` mode banner, so a demo can never be read as real clinical
  evidence.

Treat every record as scaffolding — never as evidence.

---

## 7. Common setup troubleshooting

| Symptom | Fix |
| --- | --- |
| `git` or `uv` is not recognized after installing | Close and reopen the terminal so `PATH` refreshes, then re-run the check command |
| PowerShell blocks `Activate.ps1` (Execution Policy) | Skip manual activation entirely — prefix commands with `uv run ...`, or use Windows Command Prompt |
| Wrong Python version, 32-bit interpreter, or Anaconda conflict | Run `uv python install 3.12` then `uv sync --locked`; `uv` builds an isolated 64-bit `.venv` regardless of your system Python |
| Port `8000` or `8501` is already in use | `uv run uvicorn app.api:app --port 8001` or `uv run streamlit run app/ui.py --server.port 8502` |
| `503` on `/health/ready`, or the environment check complains about a missing `.env` | Recreate it — `copy .env.example .env` (CMD) or `cp .env.example .env` (Unix) — and confirm `APP_MODE=fixture`. A `503` from `/health/ready` means the fixture corpus or manifest failed validation; the response body names the failing check |

More traps and their fixes: [docs/01_Onboarding/troubleshooting.md](docs/01_Onboarding/troubleshooting.md).

---

## 8. Squad 14 git & PR workflow

Direct pushes to `main` are restricted. Work on a short-lived feature branch:

```bash
git checkout -b feat/short-imperative-subject
```

Before you push, run locally:

```bash
uv run ruff check . && uv run pytest -q
```

Then push your branch and open a **Pull Request** for review. Paste the real
command output in the PR description — a claim is only accepted when it is backed
by runnable code, verified command output, or a test.

**Where to go next:**

| Read | For |
| --- | --- |
| [docs/01_Onboarding/codebase_jumpstart_guide.md](docs/01_Onboarding/codebase_jumpstart_guide.md) | **Start here.** What every file does, how the baseline logic works, and where to plug in Phase 1–4 work |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branch, commit style, and the pre-submit command list |
| [AGENTS.md](AGENTS.md) | Phase boundaries and non-goals that govern every change |
| [docs/README.md](docs/README.md) | The full documentation map |
| [docs/01_Onboarding/](docs/01_Onboarding/windows_cmd.md) | Windows CMD, PowerShell and POSIX onboarding |
| [docs/03_Architecture/diagrams.md](docs/03_Architecture/diagrams.md) | Mermaid component and flow diagrams |
| [docs/08_Implementation/roadmap_phases_0_to_4.md](docs/08_Implementation/roadmap_phases_0_to_4.md) | Entry and exit criteria per phase |
| [docs/ADRs/](docs/ADRs/ADR-001_fixture_first_transport_neutral_service.md) | Seven accepted decisions and their consequences |

---

## License

Apache-2.0. See [LICENSE](LICENSE).
