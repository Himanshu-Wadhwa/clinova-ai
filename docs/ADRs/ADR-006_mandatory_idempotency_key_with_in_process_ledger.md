# ADR-006 — Mandatory `Idempotency-Key` on `POST /v1/chat`, in-process ledger in Phase 0

**Status:** Accepted (Phase 0) — **durable ledger in Phase 3**
**Date:** 2026-12-12
**Related:** [system_architecture.md](../03_Architecture/system_architecture.md), [ADR-003](ADR-003_postgres_pgvector_as_the_single_store_for_gold_evidence.md)

## Context

An agent endpoint is expensive, slow and side-effecting: it consumes a request budget, may
later call a paid model, and writes a message into a session. HTTP clients retry. Without an
idempotency contract, a flaky network silently doubles a clinical answer in the transcript —
and in Phase 2, doubles its cost. Blueprint §13 therefore specifies the header as required.

## Decision

`POST /v1/chat` requires an `Idempotency-Key` header. `FixtureService.chat` canonises
`(session_id, message, top_k)` into a sha256 request hash and consults a ledger:

| Case | Result |
|---|---|
| Header absent or blank | `MissingIdempotencyKey` → **400** `ErrorEnvelope` |
| Key seen, hash matches | stored `ChatResponse` with `replayed: true` → **200** |
| Key seen, hash differs | `IdempotencyConflict` → **409**, counters increment |
| Key new | pipeline runs once, response frozen into the ledger |

In Phase 0 the ledger is a process-local dict and `stats()` reports it as such
(`ledger_backend` names the in-process backend). The durable counterpart,
`IdempotencyLedgerRow` with a unique constraint on `idempotency_key`, already exists as a
model.

## Consequences

**Positive**

- Retries are safe by contract, and the distinction between a replay and a *different*
  request under the same key is explicit rather than undefined behaviour.
- Clients get a stable `answer_id` for a replayed request, which makes transcripts auditable.
- The semantics are testable today without a database: `test_identical_request_replays`,
  `test_same_key_different_body_is_a_conflict`, `test_chat_requires_an_idempotency_key`, and
  the `chat` probe in `scripts/smoke_test.py` over real HTTP.
- Phase 3 becomes a storage swap, not a protocol change: the header, the hash rule and the
  200/409 contract are already public.

**Negative**

- Callers must supply a key, so the friendliest possible `curl` needs a header. Accepted: a
  CLI convenience generates one, and the UI generates `new_id("ui")`.
- An in-process ledger does not survive a restart. Stated in the route table in
  `README.md` and in `stats()` output rather than glossed over.
- The hash covers `top_k`, so a client that varies `top_k` on retry gets a 409 rather than a
  replay. That is intended — different retrieval depth is a different request.
- No cross-process guarantee exists yet; two workers can each answer the same key once until
  Phase 3.

## Consequences for later phases

- **Phase 2:** idempotency becomes a cost control, not just a correctness one — a replay must
  never re-invoke the model. The ledger check stays upstream of the graph.
- **Phase 3:** move the ledger into Postgres inside the same transaction as the session and
  citation writes; add a TTL/compaction policy. The 409 rule must not be weakened to "last
  writer wins".
- **Phase 4:** load tests must include retry storms; the expectation is one answer per key.

## Alternatives considered

- **Optional header, best-effort dedupe.** Rejected: an optional safety mechanism is absent
  in practice, and "best effort" cannot be asserted in a test.
- **Client-provided `answer_id` instead of a key.** Rejected: it conflates resource identity
  with request deduplication and gives no conflict signal for a reused id.
- **Defer the whole mechanism to Phase 3 with the model provider's own retry handling.**
  Rejected: the transport contract would change under existing clients.
