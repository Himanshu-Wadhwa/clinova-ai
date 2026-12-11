# ADR-002 — In-repo BM25 and Reciprocal Rank Fusion before any vector store

**Status:** Accepted (Phase 0)
**Date:** 2026-12-12
**Related:** [harness_and_tools.md](../05_Agent_Engineering/harness_and_tools.md), [ADR-003](ADR-003_postgres_pgvector_as_the_single_store_for_gold_evidence.md)

## Context

Hybrid retrieval is the product's core mechanism, and the fastest way to "have" it is to
install a vector database and an embedding model. That would make the claim unfalsifiable
offline: results would depend on a provider, a quota and an embedding version nobody in
review can reproduce.

## Decision

Implement lexical retrieval directly in [app/retrieval/hybrid.py](../../app/retrieval/hybrid.py):
Okapi BM25 (`k1=1.5`, `b=0.75`, `idf = ln(1 + (N - df + 0.5) / (df + 0.5))`) over
deterministic chunks, plus Reciprocal Rank Fusion (`RRF_K = 60`) that accepts a dict of
legs and therefore already supports a second leg. The vector leg is passed as `None` in
Phase 0 and the outcome **reports** `legs_used=["bm25"]`, `legs_skipped=["vector"]`.

Scoring uses whole-corpus statistics; the `source_types` filter is applied afterwards in
[app/tools/retrieval.py](../../app/tools/retrieval.py), with the candidate pool deliberately
wider than `top_k` (`max(top_k * 6, 24)`).

## Consequences

**Positive**

- Ranking is reproducible byte-for-byte: no provider, no float-order surprises, ties
  broken by `(-score, chunk_id)`. `evals/run.py` can assert determinism and it passes.
- The fusion interface is already the Phase 2 interface, so adding a leg is additive.
- A skipped leg is visible in the trace, the API response and the eval output. Nothing
  silently degrades.
- The scoped-idf decision is testable and was: it is what makes golden case `g1` answer a
  warnings question with the warnings section.

**Negative**

- We own the ranking code — no upstream bug fixes, and correctness is on us (mitigated:
  54 unit tests, including offsets, idf behaviour and RRF summation).
- BM25 alone over 8 records will look impressive in ways a real corpus will not. The docs
  say so.
- No embeddings exist yet, so semantic paraphrase recall is genuinely absent in Phase 0 —
  reported, not hidden.

## Consequences for later phases

- **Phase 2** supplies `vector_ranking` to the same `hybrid_search`; `legs_skipped` should
  become empty, and a non-empty value becomes a readiness warning rather than normal state.
- **Phase 3** evals measure whether the vector leg earns its cost using the same case ids.

## Alternatives considered

- **`rank_bm25` / `rapidfuzz` dependency.** Rejected: the from-scratch version is ~120 lines,
  is asserted by tests, and keeps the dependency surface small enough to audit.
- **Postgres FTS (`tsvector`) now.** Rejected: it makes offline CI depend on a server, and
  BM25 is not what Postgres implements, so the port would not be a like-for-like swap.
- **Fake the vector leg with random embeddings.** Rejected outright: it would make the
  reported `legs_used` a lie, which is the failure mode this whole repository is organised
  to avoid.
