# ADR-003 — Postgres + pgvector as the single store for Gold evidence

**Status:** Accepted (Phase 0) — **provisioned in Phase 1**
**Date:** 2026-12-12
**Related:** [sources_and_erds.md](../04_Data_Architecture/sources_and_erds.md), [ADR-002](ADR-002_in_repo_bm25_and_rrf_before_any_vector_store.md)

## Context

Phase 1 needs durable, queryable evidence with both lexical and vector access. The options
are a search service beside a database, a managed vector database beside a database, or one
Postgres instance holding relational rows, a lexical index and vectors.

## Decision

One Postgres 16 instance with the pgvector extension is the Gold store. It is defined now
in [compose.yaml](../../compose.yaml) (`pgvector/pgvector:pg16`, host port 54328, healthcheck,
named volume) and in [app/data/models.py](../../app/data/models.py) (sessions, messages,
evidence citations, reports, idempotency ledger). The driver and vector packages are declared
in the `data` extra of `pyproject.toml` and **not installed** in Phase 0; `psycopg` and
`pgvector` are asserted absent by CI and by a safety test.

[app/data/db.py](../../app/data/db.py) keeps the engine lazy and resolves the URL through
`resolve_database_url()`, which raises `PhaseBoundaryError(1, ...)` while `DATABASE_URL` is
empty. Alembic is scaffolded with **zero** revisions: `uv run alembic -c
migrations/alembic.ini history` returning nothing is the expected, documented Phase 0 state.

## Consequences

**Positive**

- Transactions cover the idempotency ledger, session writes and citation rows together —
  a replay cannot half-persist.
- One backup story, one connection pool, one access-control surface.
- Determinism stays testable offline; the CI suite is not gated on a container.
- The schema models are reviewable now, so Phase 1 migrations are confirmations rather than
  discoveries.

**Negative**

- Postgres FTS is not BM25, so the Phase 0 lexical implementation is retained rather than
  replaced — two code paths for ranking until quality data says which wins.
- pgvector at demo scale is fine; at registry scale it needs indexing decisions
  (`ivfflat` vs `hnsw`) and an ANN recall review that this ADR does not pre-commit.
- Declaring-but-not-installing extras invites someone to "just pip install" them. CI fails
  that, deliberately.

## Consequences for later phases

- **Phase 1:** first Alembic revisions, Bronze/Silver/Gold tables, quarantine table. The
  compose `db` service becomes real; `SESSION_BACKEND` still may not lie about being memory.
- **Phase 2:** embeddings + the vector leg; the RRF interface from ADR-002 is unchanged.
- **Phase 3:** durable sessions and ledger replace the in-process dict **keeping the same
  request-hash rule**, so replay/conflict semantics (ADR-006) survive the move.
- **Phase 4:** migration step belongs to the release, with a rehearsed rollback to the
  previous digest.

## Alternatives considered

- **Managed search service (OpenSearch/Elastic) + Postgres.** Rejected for an FDE-scale
  demo: a second system with its own credentials, mapping and sync lag, for recall that
  8–8k rows do not need yet.
- **Dedicated vector DB (Qdrant/pgvector-as-a-service).** Rejected: splits transactional
  guarantees from the evidence that must be cited.
- **SQLite + `sqlite-vec` for the demo.** Genuinely tempting and cheap; rejected because
  the program's deployment target and reviewer expectations assume Postgres, and a
  throwaway store cannot carry the durable ledger in Phase 3.
