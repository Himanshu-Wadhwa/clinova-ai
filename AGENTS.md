# AGENTS.md — working rules for automated agents in this repository

Clinova AI is a clinical research and drug intelligence agent built for the FDE
program. It is demo-scale software held to enterprise discipline: a claim is only
accepted when it is backed by runnable code, a verified command output, or a test.

Read this file before changing anything. When a task here conflicts with a general
habit, this file wins.

## Phase state

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo scaffold, typed contracts, fixture service, FastAPI surface, Streamlit UI, tests, CI, docs | **implemented** |
| 1 | Live ClinicalTrials.gov v2 / openFDA adapters, Alembic schema, Bronze/Silver/Gold ingestion CLI, quarantine | planned |
| 2 | Live model adapter (Groq/LangChain), bounded LangGraph workflow, SQL + hybrid BM25/pgvector RRF retrieval, citation entailment | planned |
| 3 | Durable Postgres session/report state, idempotency ledger, reviewer approval workflow, RAGAS/golden evals, token telemetry, optional read-only MCP server | planned |
| 4 | Immutable container release, staged deployment, load/quota checks, UAT sign-off, rollback drill | planned |

`app.__init__.PHASE` is `0`. Do not advance it to make a feature pass.

## Hard boundaries

1. **Do not implement future-phase work inside Phase 0 paths.** A missing capability
   must raise `app.config.PhaseBoundaryError(phase, feature)`, which the API renders as
   `501` with a phase pointer. Silence, a fake success, or an empty response are all
   worse than `501`.
2. **No patient data, no PHI, no personalized medical advice.** `app/agent/policy.py`
   owns refusal triggers, emergency escalation, and PHI patterns. New sensitive
   categories go there and get a test in `tests/safety/`.
3. **No fabricated clinical outcomes.** `fixtures/studies.json` uses the `MOCK-NCT-`
   namespace and pins `results_provenance="not_evaluated"` with
   `outcome_summary=null`. `app/contracts.StudyRecord` enforces all three. Never
   weaken those validators to make a fixture load.
4. **No invented sources.** `EvidenceCitation.url` is `None` in Phase 0 because we did
   not fetch a URL. Do not populate it with a plausible-looking link.
5. **No live network in tests.** `tests/conftest.py` blocks sockets. Do not add
   `responses`, recording fixtures, or real HTTP calls to the Phase 0 suite.
6. **No secrets in the tree.** `.env` is gitignored; only `.env.example` is tracked.
   Never commit a real `GROQ_API_KEY`, database URL with credentials, or token.
7. **No unverified claims in docs.** No CI status badges, deployment URLs, or live
   endpoints until they genuinely exist. Do not claim an accuracy percentage that an
   eval run did not produce.
8. **Git:** do not commit, amend, push, or open a PR unless the user asks in the
   current message. Do not add a remote without being told to.

## Commands you may run

```bash
uv sync --frozen            # install locked Phase 0 deps
uv run pytest -q            # unit + contract + safety, offline
uv run ruff check . && uv run ruff format --check .
uv run mypy app
uv run python scripts/verify_environment.py
uv run python scripts/smoke_test.py
uv run python evals/run.py
uv run alembic -c migrations/alembic.ini history
```

Before reporting done, run all of them and paste real output.

## Code conventions

- Python 3.12, `from __future__ import annotations`, full type hints.
- `app/contracts.py` is the only place response/request/corpus shapes are declared.
  Everything else imports from it; do not restate shapes in dicts.
- Contracts are frozen and `extra="forbid"`. If a field must change, add a new
  contract rather than unfreezing an old one.
- Keep the service transport-neutral. `app/service.py` talks to the API through the
  `ClinicalService` protocol; `app/api.py` never imports a fixture-specific loader.
- Determinism is a feature. Any new scoring, ordering, or ID generation needs an
  explicit tie-break and a test proving repeat runs match.
- Docstrings explain the *why* and the phase constraint; no narration of obvious code.

## Testing expectations

- `tests/unit/` — behavior of one module in isolation.
- `tests/contracts/` — schema stability, error envelope shape, forbidden-field drift.
- `tests/safety/` — refusals, PHI redaction, mode banners, provenance invariants,
  phase boundaries.
- Every guardrail needs a negative test: assert the bad input is rejected, not only
  that the good input passes.

## Definition of done for a change

1. Tests added or updated for the behavior and its failure mode.
2. Full command block above green, with output shown.
3. Docs touched if the change alters onboarding, routes, contracts, or phase scope.
4. `uv.lock` and `requirements.txt` regenerated if dependencies moved.
