# Implementation roadmap — Phases 0 to 4

Each phase has an entry condition, a scope, and an **exit gate that is a command**, not a
description. A phase is not done because its files exist; it is done because its gate
passes and the previous gates still pass.

## Phase 0 — Verified offline scaffold · **built here**

**Entry:** empty repository, no credentials, no cloud account.

**Scope:** packaging (`pyproject.toml`, `uv.lock`, `requirements.txt`, `.python-version`),
typed contracts, fixture corpus + loader, chunking + BM25 + RRF, bounded agent pipeline,
policy/guardrails, transport-neutral `FixtureService`, FastAPI routes (Blueprint §13),
CLI, Streamlit UI, telemetry with PHI-redacting formatter, Alembic scaffold with zero
revisions, `Dockerfile`/`compose.yaml` as definitions, offline CI, tests, golden evals,
docs and ADRs.

**Exit gate:**

```bash
uv lock --check
uv run pytest -q                      # 120 tests, network blocked
uv run ruff check . && uv run ruff format --check .
uv run mypy app                       # 29 source files, no issues
uv run python scripts/verify_environment.py
uv run python scripts/smoke_test.py   # localhost round-trip incl. 400/409 replay and 501
uv run python evals/run.py            # 14/14, deterministic
uv run alembic -c migrations/alembic.ini history   # empty by design
docker compose config --quiet         # schema-valid, no image pulled
git check-ignore -v .env
```

**Also required:** no CI badge, no deployment URL, no live endpoint in `README.md`; no
`psycopg`/`pgvector`/`langgraph`/`langchain-*` installed; no `git commit` without the
maintainer asking.

## Phase 1 — Live data path

**Developer runbook:** [developer_guide/phase_1_ingestion.md](../developer_guide/phase_1_ingestion.md)
(layer-by-layer Bronze → Silver → Gold, CLI, CI, schema, idempotency).

**Entry:** Phase 0 gate green. A Postgres+pgvector instance (`docker compose up -d db`)
and read-only access to ClinicalTrials.gov v2 and openFDA. Rate limits and terms reviewed.

**Scope:**
- `app/data/adapters.py`: real `fetch()` with paging; `extract()` + `normalize_live()` for
  curated live contracts; fixture `normalize()` stays MOCK-only.
- Alembic revision `20261229_0001`: schemas `bronze` / `silver` / `gold` with snapshots,
  extracted_*, curated studies/labels, quarantine, chunks.
- Idempotent ingestion CLI (`clinova ingest`): content-hash Bronze, extracted + curated
  Silver, chunked Gold; re-running the same input reuses Bronze and stable ids.
- Quarantine table + `clinova ingest --replay-quarantine`.
- `APP_MODE=staging` becomes constructible (the PhaseBoundaryError moves to a phase check).

**Exit gate:** `uv run pytest -q -m integration` against the local instance; a
double-ingest run reports zero new rows and zero changed chunk ids; every Gold record
still declares `is_synthetic` or carries a real source URL that was actually fetched;
`/health/ready` reflects row counts rather than fixture counts.

**Non-negotiables:** a study with no posted results keeps `outcome_summary` NULL;
live curated provenance is `live_pending` (fixture default remains `not_evaluated`); no
PHI column appears in any migration.

## Phase 2 — Agent and hybrid retrieval

**Entry:** Phase 1 Gold tables populated; a model provider key in the environment only.

**Scope:** LangGraph workflow bound to the existing `AgentState`; Groq/LangChain adapter
behind `APP_MODE=live`; the pgvector embedding leg fills `legs_skipped`; SQL + BM25 +
vector fused with the same RRF; citation entailment gate; `render_answer` +
`SYSTEM_CONTRACT` become the real prompt stack (`PROMPT_VERSION` bumps on change).

**Exit gate:** the golden set passes with generation on; every generated sentence either
passes entailment against its cited chunk or is dropped, and the trace shows which;
`max_steps`, per-session token and cost ceilings enforced in tests; the offline suite
still passes with the provider packages uninstalled.

## Phase 3 — Trust, durability, review

**Entry:** Phase 2 answers are stable enough to be reviewed by a human.

**Scope:** durable sessions/messages/citations (`app/data/models.py` rows finally used);
durable `IdempotencyLedgerRow` replacing the in-process dict **with the same hash rule**;
report generation plus reviewer approval (`/v1/reports*` stop being 501); RAGAS +
entailment evals wired to the golden cases; token/cost telemetry; optional read-only MCP
stdio server exposing search and citation lookup.

**Exit gate:** a crash-restart test replays an in-flight idempotent request correctly;
evals run in CI against a stored snapshot with results trended; no unreviewed report can
reach `approved`; reviewer identity is recorded.

## Phase 4 — Release

**Entry:** Phase 3 gate green on a long-lived branch.

**Scope:** immutable container build tagged by git SHA, vulnerability scan + SBOM,
Cloud Run (or Streamlit Community Cloud fallback) with staged rollout, load/quota checks,
UAT sign-off, rollback drill.

**Exit gate:** smoke test passes against the deployed URL; `/health/ready` green; a
rollback to the previous tag verified; demo credentials and access policy reviewed;
banner reports `live` with `authoritative` justified by the real corpus class.

## Cross-phase rules

1. A later-phase interface fails loudly (`PhaseBoundaryError`, 501) rather than returning
   an empty-but-successful response.
2. Tests are written for the invariant, not the implementation, so a Phase 1/2 swap does
   not require deleting assertions.
3. Any claim in docs must name the file and command that prove it.
4. `.env`, keys and images stay out of git; the CI secret grep is not to be widened or
   removed.
5. Safety-review files listed in `CONTRIBUTING.md` need a second reviewer.
