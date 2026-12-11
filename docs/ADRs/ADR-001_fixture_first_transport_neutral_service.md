# ADR-001 — Fixture-first, transport-neutral service

**Status:** Accepted (Phase 0)
**Date:** 2026-12-12
**Deciders:** Clinova AI architecture owner
**Related:** [system_architecture.md](../03_Architecture/system_architecture.md), [ADR-004](ADR-004_langgraph_deferred_bounded_pipeline_now.md)

## Context

The program must show a working clinical evidence agent, but every input that would make
it impressive — ClinicalTrials.gov, openFDA, a hosted LLM, a Postgres instance — needs a
credential, a network, or a quota. A repository built on those dependencies cannot be
verified by a reviewer, cannot be tested in CI without secrets, and produces demos whose
failures are indistinguishable from its features.

## Decision

Introduce a `ClinicalService` Protocol in [app/service.py](../../app/service.py) as the
single seam between transports (FastAPI, CLI, Streamlit, future MCP) and the reasoning
pipeline. Implement exactly one construction-legal provider in Phase 0,
`FixtureService`, backed by JSON on disk. Everything that needs a later phase stays
declared but refuses: `StagingService` raises `PhaseBoundaryError(1, ...)`, `LiveService`
raises `PhaseBoundaryError(2, ...)`, adapters' `fetch()` raises, `/v1/reports*` returns 501.

Corpora are labelled, not assumed: `ModeBanner(app_mode, label, authoritative,
corpus_class)` rides on every answer, and a validator makes `authoritative=True`
unconstructable unless `app_mode == "live"`.

## Consequences

**Positive**

- The whole product surface is exercisable offline: 120 tests, 14 golden cases, a real
  HTTP round-trip in `scripts/smoke_test.py` — no secrets in CI.
- Honest failure is the default. A reviewer sees a 501 with a phase number rather than a
  200 with an empty list.
- Front doors stay thin and interchangeable; the UI works with or without the API because
  neither owns logic.
- Non-authoritative status is enforced by a validator, so it cannot be forgotten in a
  later refactor.

**Negative**

- Two extra abstractions exist before they have a second implementation (Protocol, banner).
- Fixture answers can look "good" in ways the corpus does not support; the docs must keep
  stating that synthetic records are scaffolding.
- The refusal paths are exercised more than the success paths at scale — an acceptable
  trade for a system whose failure mode is clinical misinformation.

## Consequences for later phases

- **Phase 1** must keep `FixtureService` green: the ingestion work adds a service mode, it
  does not replace the fixture path, because the offline suite is the regression baseline.
- **Phase 2** binds to the same Protocol; a live provider must satisfy the identical
  readiness/banner contract rather than inventing a second response shape.
- **Phase 3** replaces the in-memory session store behind the same method signatures.

## Alternatives considered

- **Stub the live calls with canned JSON responses.** Rejected: an untested seam is a
  bug with documentation, and a fake success response is precisely the kind of claim this
  program is auditing itself for.
- **Build Phase 1 first (real data, no scaffold).** Rejected: without contracts and the
  eval harness, every data change becomes an unmeasurable behaviour change.
