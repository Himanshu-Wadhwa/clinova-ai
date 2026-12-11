# System architecture (Phase 0)

One sentence: a transport-neutral service that turns a question into a **bounded,
deterministic, extractive** answer over a local fixture corpus, exposed through
FastAPI, a CLI and Streamlit — with every later-phase dependency represented as a
named refusal rather than a stub that pretends to work.

## Layers and dependency direction

Dependencies point downward only. `app/contracts.py` imports nothing from inside the
project except itself, which is what makes it the spine.

```
app/ui.py ─┐
app/cli.py ─┼─▶ app/api.py ─▶ app/service.py ─▶ app/agent/graph.py ─▶ app/tools/* ─▶ app/data/ingestion.py
            │        │             │                   │                                  │
            │        ▼             ▼                   ▼                                  ▼
            │   app/auth.py   app/telemetry.py    app/agent/{policy,context,prompts,state}  app/contracts.py
            │                                     app/retrieval/{chunking,hybrid} ─────────▶ app/contracts.py
            └── (optional HTTP hop to api.py when API_BASE_URL is set)
app/config.py  ← read by every layer above; imports only app/__init__.py
app/data/{models,db,adapters}.py  ← declared, not reachable from any Phase 0 request path
```

| Layer | Files | Responsibility | What it must not do |
|---|---|---|---|
| Contracts | [app/contracts.py](../../app/contracts.py) | Frozen/closed Pydantic models, the single `ErrorEnvelope`, `MAX_QUOTE_CHARS=480`, `MAX_MESSAGE_CHARS=2000` | Hold business logic or I/O |
| Config | [app/config.py](../../app/config.py) | `Settings` from env, `APP_MODE`, `ClinovaError`/`PhaseBoundaryError`, memoised `get_settings()` | Read secrets that Phase 0 needs |
| Data | [app/data/ingestion.py](../../app/data/ingestion.py) | `load_fixture_corpus()` → validated records, chunks, BM25 index, `manifest.files` id sets | Open a network or DB connection |
| Data (deferred) | [app/data/models.py](../../app/data/models.py), [db.py](../../app/data/db.py), [adapters.py](../../app/data/adapters.py) | SQLAlchemy tables, lazy engine, registry/label adapters | Serve a Phase 0 request — `fetch()` and `resolve_database_url()` raise `PhaseBoundaryError(1, ...)` |
| Retrieval | [app/retrieval/chunking.py](../../app/retrieval/chunking.py), [hybrid.py](../../app/retrieval/hybrid.py) | Sentence-exact chunks with stable ids; Okapi BM25 (k1=1.5, b=0.75) + RRF (k=60) | Use a vector store (the leg is reported `skipped`) |
| Tools | [app/tools/retrieval.py](../../app/tools/retrieval.py), [drugs.py](../../app/tools/drugs.py), [trials.py](../../app/tools/trials.py), [reports.py](../../app/tools/reports.py) | The only place retrieval results become `EvidenceCitation`s and `ToolResult`s | Emit a citation whose id is not in the corpus |
| Agent | [app/agent/graph.py](../../app/agent/graph.py) + `policy/context/prompts/state` | Six-node bounded pipeline, refusal policy, context budget, extractive composer | Call a model |
| Service | [app/service.py](../../app/service.py) | `ClinicalService` Protocol; sessions, idempotency ledger, readiness, usage counters | Let transport concerns leak into logic |
| API | [app/api.py](../../app/api.py) | Blueprint §13 routes, unified error envelope, `X-Request-Id`/`X-Clinova-Mode` | Invent a route Phase 0 cannot serve (hence 501) |
| Telemetry | [app/telemetry.py](../../app/telemetry.py) | JSON log formatter that PHI-redacts nested fields, `RequestTimer`, `UsageCounter` | Log a raw user message unredacted |
| UI | [app/ui.py](../../app/ui.py), [app/cli.py](../../app/cli.py) | Two thin front doors over the same service | Re-implement retrieval or policy locally |

## The request path

`POST /v1/chat` with an `Idempotency-Key`:

1. Middleware assigns `request_id`, times the call, adds response headers.
2. `ChatRequest` validates the body (`message` non-blank, ≤2000 chars, `top_k` bounded).
3. `FixtureService.chat` requires a non-blank key, then hashes
   `(session_id, message, top_k)` canonically:
   - key seen, same hash → **200 replay** of the stored `ChatResponse` with `replayed: true`;
   - key seen, different hash → **409 `IdempotencyConflict`**;
   - key new → run the pipeline.
4. `run_query` executes the six nodes with a `max_steps=6` budget and a cycle guard.
5. The response is frozen, written to the ledger, and counted in `UsageCounter`.

Anything raised from `ClinovaError` becomes an `ErrorEnvelope` with its own
`http_status`; FastAPI's `RequestValidationError` is rewritten to 400 and a
`ValidationError` (our contract failing to serialise) to 500, both in the same shape.

## What is deliberately absent

| Absent | Why | Where it lands |
|---|---|---|
| Any model provider | A live loop cannot be verified offline, and faking one would make the central claim unprovable | Phase 2, `app/agent/live.py` + `langchain-groq` extra |
| Vector leg | `pgvector` is not installed; `hybrid_search` reports `legs_skipped=["vector"]` | Phase 2 |
| Database writes | `SESSION_BACKEND=memory`; tables exist as models only | Phase 3 |
| Report generation | Route returns 501 with `phase: 3` | Phase 3 |
| Live registry calls | Adapters validate payloads but refuse to fetch | Phase 1 |

## Readiness and the failure posture

`GET /health/ready` re-loads and re-validates the corpus on every call and runs four
checks — `manifest`, `records`, `provenance` (no study carries an outcome summary),
`synthetic_marking` (every record declares `is_synthetic`) — returning 503 with the
failing check names if any is false. A corrupt fixture is therefore a deploy-time
signal, not a silent empty answer.

See [diagrams.md](diagrams.md) for the visual forms of the context, request flow,
retrieval pipeline and deployment topology.
