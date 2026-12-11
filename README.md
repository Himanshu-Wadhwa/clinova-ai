# Clinova AI

Clinical Research & Drug Intelligence Agent — a retrieval-grounded assistant that
helps clinical and regulatory staff explore therapeutic landscapes, trial
activity and drug-label evidence for a defined indication, with every answer
tied back to a citable source.

**Current state: Phase 0 only.** The repository is a verified, offline-capable
scaffold. It answers questions from a small bundled synthetic corpus; it does
not contact ClinicalTrials.gov, openFDA, or any model provider.

---

## Phase status

| Phase | Scope | State |
|---|---|---|
| **0** | Repo scaffold, typed contracts, fixture transport-neutral service, FastAPI surface, Streamlit UI, labeled T2D fixtures, tests, offline CI, Docker/Compose pgvector definition, docs, ADRs | **Built and verified here** |
| 1 | ClinicalTrials.gov v2 + openFDA adapters, Alembic migrations, idempotent Bronze/Silver/Gold ingestion CLI, quarantine handling | Planned — interfaces and schemas exist, calls raise `PhaseBoundaryError` |
| 2 | Live Groq/LangChain adapter, bounded LangGraph workflow, SQL + hybrid BM25/pgvector RRF retrieval, citation entailment | Planned — BM25 + RRF are real; the vector leg reports `skipped` |
| 3 | Durable Postgres session/report state, durable idempotency ledger, human reviewer approval, RAGAS/golden eval suite, token telemetry, read-only MCP stdio server | Planned — tables modelled, ledger is in-process |
| 4 | Immutable container release, staged deployment, load/quota checks, UAT sign-off, rollback drill | Planned — `Dockerfile`/`compose.yaml` are definitions, never built or run |

No CI status badge, no deployment URL and no live endpoint appears in this file,
because none exists yet.

## Non-goals

- **No patient data or PHI** — nothing here accepts, stores or logs it, and the
  fixture corpus contains none.
- **No personalized medical advice** — refusal patterns for dosing, diagnosis
  and self-triage are enforced in `app/agent/policy.py` and asserted in tests.
- **No fabricated NCT outcomes** — fixture studies use the `MOCK-NCT-`
  namespace, carry `results_provenance: "not_evaluated"` and pin
  `outcome_summary: null`; the contract rejects a record that breaks this.
- **No live external extraction in Phase 0** — the test suite installs a network
  kill-switch, so "offline" is proven rather than asserted.
- **No committed `.env` or secrets.**

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) and a **64-bit** Python 3.12 or 3.13.
On Windows CMD:

```bat
scripts\setup_windows.bat
.venv\Scripts\activate
uv run pytest
uv run uvicorn app.api:app --reload
```

PowerShell, cmd or a POSIX shell:

```bash
sh scripts/setup_unix.sh          # or: bash scripts/setup_unix.sh
uv run pytest
uv run uvicorn app.api:app --reload
uv run streamlit run app/ui.py
```

A second terminal runs the API; the Streamlit UI works with or without it.

## API surface

| Method | Path | Phase 0 behaviour |
|---|---|---|
| GET | `/health/live` | 200 — process is up |
| GET | `/health/ready` | 200 when fixtures and manifest validate, else 503 |
| POST | `/v1/auth/session` | Issues a dev principal. Local convenience, not real auth |
| POST | `/v1/sessions` | 201 — creates an in-memory session |
| GET | `/v1/sessions/{id}` | 200, or 404 with the standard error envelope |
| POST | `/v1/chat` | **Requires `Idempotency-Key`.** 200 replay for an identical body, 409 for a differing body under the same key |
| GET/POST | `/v1/reports`, `/v1/reports/{id}` | 501 — Phase 3 |

Every non-2xx response uses the same `ErrorEnvelope` shape.

## Layout

```text
app/api.py          HTTP surface            app/service.py     transport-neutral service
app/contracts.py    typed spine             app/config.py      APP_MODE + phase boundaries
app/agent/          bounded harness         app/tools/         fixture-backed tool surface
app/retrieval/      chunking, BM25, RRF     app/data/          models, lazy db, loaders
fixtures/           synthetic T2D corpus    evals/             golden set + deterministic checks
scripts/            setup, verify, smoke    migrations/        Alembic scaffold (no revisions)
docs/               architecture, data,     .github/workflows/ offline CI
                    security, ADRs
```

## Data and provenance

`fixtures/manifest.json` describes the corpus and states plainly that it holds
no PHI and no real trial outcomes. Six synthetic T2D study records and two
openFDA-shaped drug-label records (metformin, semaglutide) exist to give the
retrieval, citation and guardrail code something honest to operate on. Treat
every record as scaffolding, never as evidence.

## Verification

```bash
uv run pytest -q                          # unit + contract + safety, network blocked
uv run ruff check . && uv run ruff format --check .
uv run mypy app
uv run python scripts/verify_environment.py
uv run python scripts/smoke_test.py       # real HTTP round-trip on localhost
uv run python evals/run.py                # golden set against the fixture service
```

See `docs/08_Implementation/roadmap_phases_0_to_4.md` for entry and exit
criteria per phase, and `docs/ADRs/` for the reasoning behind each structural
choice. The full map — onboarding, architecture, data, agent engineering,
evaluation, security, deployment, collaboration and the demo script — is in
[`docs/README.md`](docs/README.md).

## License

Apache-2.0. See `LICENSE`.
