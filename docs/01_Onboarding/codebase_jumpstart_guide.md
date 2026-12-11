# Clinova AI — Codebase Jumpstart & Architecture Manual

**Audience:** Squad 14 teammates opening their first Pull Request today.
**Scope:** Phase 0, the code that actually runs right now, and the seams Phase 1–4
plug into.
**Rule for this document:** every module path, function name, status code and
number below was read out of the repository. If something here disagrees with the
code, the code wins and this file is the bug.

Read [AGENTS.md](../../AGENTS.md) first — it holds the hard boundaries. This guide
explains *how the machine works* so you can change it without breaking a
guardrail by accident.

---

## 1. System mental models (plain-English intuition)

Four ideas explain almost every design choice in this repo. Get these and the rest
is detail.

### 1.1 Offline fixture mode (`APP_MODE=fixture`)

A flight simulator does not fly a real plane. It reproduces the parts that matter —
instruments, physics, failure modes — with no fuel, no weather and no risk. That is
`APP_MODE=fixture`.

Clinova's real inputs are ClinicalTrials.gov, openFDA, a hosted model and a
Postgres instance. Every one of those needs a credential, a network or a quota. A
repo built on them cannot be verified by a reviewer, cannot run in CI without
secrets, and produces demos whose *failures* look exactly like its *features* ("the
model is down" vs "the model is wrong").

So Phase 0 ships a curated, synthetic Type 2 Diabetes corpus in
[`fixtures/`](../../fixtures/) — 6 studies, 2 drug labels, 19 retrieval chunks —
and answers every question from it. The whole product surface is exercisable
offline: API, Streamlit UI, CLI, agent pipeline, retrieval, guardrails, evals.

The consequence you must respect: fixture answers can look more convincing than the
corpus deserves. Every answer therefore carries a `ModeBanner`
(`app_mode="fixture"`, `authoritative=false`, `corpus_class="synthetic_curated"`),
and `ModeBanner`'s validator makes `authoritative=True` **unconstructable** unless
`app_mode == "live"`. You cannot forget the banner in a refactor — the type stops
you.

`APP_MODE` is set in `.env` (copied from [`.env.example`](../../.env.example)). It
is parsed by [`Settings`](../../app/config.py) in `app/config.py:56`.

### 1.2 Explicit phase boundaries (`PhaseBoundaryError` → HTTP `501`)

Ask a Phase 0 build for a report and you get this, not an empty list:

```http
GET /v1/reports  →  501 Not Implemented
```

```json
{
  "error": {
    "code": "phase_not_implemented",
    "message": "report generation and reviewer approval is not implemented in Phase 0; it is scheduled for Phase 3. Run with APP_MODE=fixture to use bundled data.",
    "phase": 3,
    "request_id": "req_f49dad967b96",
    "details": {}
  }
}
```

That body is a real `GET /v1/reports` response; only the `request_id` differs on
every call.

A `501` with a phase number is a **feature**, not a gap. The alternative — return
`200` with `[]`, or a canned "live-looking" answer — is how a demo becomes a
fabricated clinical claim. The error type lives in
[`PhaseBoundaryError`](../../app/config.py) (`app/config.py:34`), carries
`http_status = 501` and a `phase` pointer, and is rendered by the handler at
`app/api.py:107`.

Today these paths refuse on purpose:

| Refusal | Where | Phase |
| --- | --- | --- |
| `APP_MODE=staging` | `Settings.require_supported_mode()` (`app/config.py:100`), `StagingService` (`app/service.py:326`) | 1 |
| `APP_MODE=live` | same, plus `LiveService` (`app/service.py:333`) | 2 |
| `/v1/reports`, `/v1/reports/{id}` | `app/api.py:207` | 3 |
| `ClinicalTrialsGovV2Adapter.fetch` / `OpenFdaAdapter.fetch` | `app/data/adapters.py:41`, `:81` | 1 |
| `IngestionPipeline.bronze/silver/gold` | `app/data/ingestion.py:210` | 1 |
| `resolve_database_url()` with no `DATABASE_URL` | `app/data/db.py:23` | 1 |
| `ProviderEmbedder.embed` | `app/retrieval/embeddings.py:41` | 2 |

**If you are tempted to "just make it work", stop.** That is exactly the boundary
[AGENTS.md](../../AGENTS.md) hard boundary 1 forbids.

### 1.3 Idempotency keys (`200` replay vs `409` conflict vs `400` missing)

Networks retry. A retried `POST /v1/chat` must not produce a second clinical
answer in the transcript — and in Phase 2 it must not pay for a second model call.

So the route **requires** an `Idempotency-Key` header. `FixtureService.chat`
(`app/service.py:218`) canonicalises `(session_id, message, top_k)` into a sha256
request hash (`_hash_request`, `app/service.py:351`) and consults a ledger:

| You send | You get |
| --- | --- |
| No header, or a blank one | `400` `idempotency_key_required` (`MissingIdempotencyKey`) |
| Same key, same body | `200` with the *stored* answer and `replayed: true` — same `answer_id` |
| Same key, different body | `409` `idempotency_conflict` (`IdempotencyConflict`) |
| New key | the pipeline runs once; the response is frozen into the ledger |

```bash
# first call — a real answer
curl -s -X POST http://127.0.0.1:8000/v1/chat \
  -H "Content-Type: application/json" -H "Idempotency-Key: demo-1" \
  -d '{"message":"What warnings does the metformin label carry?","top_k":3}'
```

```json
{
  "answer_id": "ans_c490b19443f8",
  "session_id": "ses_af14e789a372",
  "answer": "From the synthetic_curated corpus for type_2_diabetes (authoritative=false), 2 record(s) bear on \"What warnings does the metformin label carry?\".\n\n- [LBL-MET-001] (label) metformin: Warnings: Metformin tolerability is dominated by gastrointestinal intolerance, which is the dose-limiting practical issue most often raised for the biguanide class. The class-level caution attached to metformin concerns lactic acidosis in the presence of significant renal impairment or acute dehydration, which is why renal function review is treated as a standing prerequisite rather than a one-off check.\n- [LBL-SEM-001] (label) semaglutide: Indications and usage: Semaglutide is a glucagon-like peptide 1 receptor agonist represented here as an option added when metformin alone does not reach agreed targets, and as an agent whose class is frequently discussed where weight or cardiovascular risk factors also shape the treatment choice. This wording is authored for retrieval testing and is not transcribed label copy.\n\nNo outcome results are held for any study in this corpus. Cite with the keys provided, in the form [evidence_id]. Do not\ninvent keys, and do not cite a source whose text does not state the claim.\n\nSources: [LBL-MET-001], [LBL-SEM-001]\n\nInformational research support only. Not medical advice, not a treatment recommendation, and not a substitute for a qualified clinician. In an emergency, contact local emergency services.",
  "citations": [
    {
      "evidence_id": "LBL-MET-001",
      "source_type": "drug_label",
      "title": "metformin",
      "locator": "LBL-MET-001",
      "quote": "Warnings: Metformin tolerability is dominated by gastrointestinal intolerance, ...",
      "score": 0.016393,
      "url": null
    },
    {
      "evidence_id": "LBL-SEM-001",
      "source_type": "drug_label",
      "title": "semaglutide",
      "locator": "LBL-SEM-001",
      "quote": "Indications and usage: Semaglutide is a glucagon-like peptide 1 receptor agonist ...",
      "score": 0.015873,
      "url": null
    }
  ],
  "mode_banner": {
    "app_mode": "fixture",
    "label": "FIXTURE DATA - synthetic curated corpus, not live sources and not authoritative clinical evidence",
    "authoritative": false,
    "corpus_class": "synthetic_curated"
  },
  "disclaimer": "Informational research support only. Not medical advice, not a treatment recommendation, and not a substitute for a qualified clinician. In an emergency, contact local emergency services.",
  "grounded_on": "fixture_corpus",
  "refused": false,
  "refusal_reasons": [],
  "replayed": false,
  "steps_used": 6,
  "usage": {"prompt_chars": 45, "completion_chars": 1431, "retrieved_chars": 1179}
}
```

That is a real response, with only the two `quote` values shortened for readability.
Notice the citation scores: `0.016393 = 1/61` and `0.015873 = 1/63`. Those are RRF
values for rank 1 and rank 3 of a **single** leg (BM25) — the vector leg contributed
nothing, which is exactly why `legs_skipped` reports it.

Send it again → `200`, same `answer_id`, `"replayed": true`. Change `top_k` and
send it again under `demo-1` → `409`. Omit the header → `400`.

The Phase 0 ledger is a **process-local dict** (`self._ledger`), and `stats()`
says so out loud (`ledger_backend: "in-process (durable Postgres ledger is Phase 3)"`).
The durable table already exists as
[`IdempotencyLedgerRow`](../../app/data/models.py) — Phase 3 is a storage swap,
not a protocol change. Note that the hash covers `top_k`: varying retrieval depth
on a retry is a *different request*, so `409` is correct, not a bug.

### 1.4 Offline network kill-switch (`tests/conftest.py`)

"It runs offline" written in a README is a promise. A socket guard is a proof.

`tests/conftest.py` installs a session-scoped, autouse fixture that monkeypatches
four entry points — `socket.socket.connect`, `socket.socket.connect_ex`,
`socket.create_connection` and `socket.getaddrinfo` — and raises
`LiveNetworkBlocked` for any host outside `{127.0.0.1, ::1, localhost}`. Loopback
stays open only because asyncio's self-pipe and anyio's blocking portal (which
FastAPI's `TestClient` needs) bootstrap over `127.0.0.1`.

```python
# what a test would see if it tried to phone home
LiveNetworkBlocked: Phase 0 tests are offline by contract: socket.connect to
'api.fda.gov' is blocked. No live clinical API, model provider or database may be
contacted (AGENTS.md hard boundary 5).
```

The same module also pins `APP_MODE=fixture`, forces `SESSION_BACKEND=memory`, and
pops `DATABASE_URL` and `GROQ_API_KEY` from the environment **before** `app` is
imported — so your real `.env` cannot leak into test behaviour.

Consequence for you: do not add `responses`, VCR cassettes or real HTTP calls to
the Phase 0 suite. There is a test that asserts the guard itself works
(`tests/safety/test_mode_and_guardrails.py::test_socket_connections_are_blocked_during_tests`).

---

## 2. End-to-end request flow & dependency layers

```text
   ┌──────────────────────────────────────────────────────────────────────┐
   │  FRONT DOORS (thin — no business logic lives here)                   │
   │                                                                      │
   │  app/ui.py        app/api.py          app/cli.py                     │
   │  Streamlit        FastAPI routes      `clinova ask / info / serve`   │
   └─────────┬───────────────┬────────────────────┬───────────────────────┘
             │               │                    │
             └───────────────┼────────────────────┘
                             ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  app/service.py — the seam                                           │
   │  ClinicalService (Protocol)  ·  FixtureService  ·  get_service()     │
   │  sessions · idempotency ledger · mode banner · usage counters        │
   └──────────────────────────────┬───────────────────────────────────────┘
                                  ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  app/agent/graph.py — run_query(): 6 bounded steps                   │
   │                                                                      │
   │   1 policy_intake ──► app/agent/policy.py   (refuse / redact / pass) │
   │   2 plan           ──► keyword scope pick (study / drug_label)      │
   │   3 retrieve       ──► app/tools/retrieval.py  →  app/retrieval/     │
   │   4 fuse           ──► sort by (-score, chunk_id), cap candidates   │
   │   5 ground         ──► app/agent/context.py (budget) + _compose()   │
   │   6 policy_output  ──► enforce_length() + DISCLAIMER                 │
   └───────────────┬──────────────────────────────┬───────────────────────┘
                   ▼                              ▼
   ┌───────────────────────────────┐   ┌──────────────────────────────────┐
   │  app/tools/                   │   │  app/retrieval/                  │
   │  retrieval.py (search)        │   │  chunking.py (split, pack)       │
   │  trials.py  drugs.py          │   │  hybrid.py (BM25 + RRF)          │
   │  reports.py (build_brief)     │   │  embeddings.py (NullEmbedder)    │
   └───────────────┬───────────────┘   └───────────────┬──────────────────┘
                   └───────────────┬───────────────────┘
                                   ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  app/data/ingestion.py — load_fixture_corpus() → FixtureCorpus       │
   │  reads fixtures/manifest.json · studies.json · labels.json           │
   └──────────────────────────────┬───────────────────────────────────────┘
                                  ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  app/contracts.py — the only place a shape is declared               │
   │  frozen, extra="forbid" Pydantic models + contract_schemas()         │
   └──────────────────────────────────────────────────────────────────────┘
```

### Why lower layers never import upper layers

Imports point **downward only**. Verified across `app/`:

- `app/contracts.py` imports nothing from `app`.
- `app/retrieval/*` imports `app.contracts` (and `app.config` for the phase error).
- `app/data/*` imports `app.contracts`, `app.config`, `app.retrieval`.
- `app/tools/*` imports `app.contracts`, `app.data.ingestion`, `app.retrieval`.
- `app/agent/*` imports `app.contracts`, `app.data.ingestion`, `app.retrieval`,
  `app.tools.retrieval`.
- `app/service.py` imports `app.agent`, `app.auth`, `app.config`, `app.contracts`,
  `app.data.ingestion`, `app.telemetry`.
- `app/api.py`, `app/cli.py`, `app/ui.py` import `app.service` — and nothing below
  them imports those three.

Two practical payoffs:

1. **You can test a layer without the ones above it.** `evals/run.py` drives
   `FixtureService` directly; `scripts/smoke_test.py` drives tools and the agent
   without HTTP; the retrieval tests build a `BM25Index` in memory. If a low layer
   reached up for a service object, none of that would be possible.
2. **Phase 1–4 add implementations, not call sites.** A `PostgresService` or an MCP
   front door slots in beside `FixtureService` because nothing below knows which
   front door is asking. This is [ADR-001](../ADRs/ADR-001_fixture_first_transport_neutral_service.md).

The one cross-link worth knowing: `app/telemetry.py` imports
`app.agent.policy.redact_phi` so PHI redaction is a property of the **logging
pipeline** rather than a convention each caller has to remember. Redaction happens
in `JsonLogFormatter.format` before anything is serialised.

---

## 3. Complete file-by-file codebase map

"Today" is what the file does in Phase 0. "Next" is where the phase work lands.

### `app/` — application package

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`app/__init__.py`](../../app/__init__.py) | `__version__ = "0.1.0"`, `PHASE = 0`. The single declaration of which phase is built. | Phase N bumps `PHASE`. Never bump it to make a feature pass. |
| [`app/config.py`](../../app/config.py) | `Settings` (env-driven, safe defaults, no required secrets), `ClinovaError` base, `PhaseBoundaryError` (501), `ConfigError` (400), `get_settings()` lru-cached singleton, `reset_settings_cache()`. `require_supported_mode()` refuses `staging`/`live`. | Phase 1/2 flip `_DEFERRED_MODES` entries from "refuse" to "supported". New settings (model name, vector dims) get added here, not read ad hoc from `os.environ`. |
| [`app/contracts.py`](../../app/contracts.py) | The **only** place shapes are declared. Frozen, `extra="forbid"` models: `ModeBanner`, `Usage`, `StudyRecord`, `DrugLabelRecord`, `FixtureManifest`, `EvidenceCitation`, `Chunk`, `ToolResult`, `ChatRequest`, `ChatResponse`, `SessionRecord`, `AuthSession`, `ErrorDetail`, `ErrorEnvelope`. Plus `contract_schemas()` (12 schemas). | Contracts are frozen: **add a new model rather than unfreezing an old one**. Phase 1 adds live-source record variants; Phase 3 adds report/approval shapes. |
| [`app/service.py`](../../app/service.py) | `ClinicalService` Protocol; `FixtureService` (corpus, sessions, in-process idempotency ledger, `readiness()`, `stats()`, `usage()`); `StagingService`/`LiveService` stubs that refuse; `get_service()`. Errors: `MissingIdempotencyKey` (400), `IdempotencyConflict` (409), `UnknownSession` (404). | Phase 1 adds a staging service; Phase 2 a live one; Phase 3 swaps the in-memory session dict and ledger for Postgres behind the *same method signatures*. |
| [`app/api.py`](../../app/api.py) | `create_app(service, settings)`. 8 routes. Unified `ErrorEnvelope` for every non-2xx, including FastAPI's own validation errors. Middleware adds `X-Request-Id` and `X-Clinova-Mode`. `/v1/reports*` → 501. | Phase 3 turns the reports stub into real routes with reviewer approval. New routes must return the same envelope. |
| [`app/ui.py`](../../app/ui.py) | Streamlit chat. Calls `ClinicalService` in-process by default; the sidebar toggle "Call the API over HTTP" switches to `httpx` against `API_BASE_URL`. Renders the mode banner, evidence, replay notice, disclaimer. | Phase 1/2 point it at a deployed API. It must keep importing no tool module directly. |
| [`app/cli.py`](../../app/cli.py) | `clinova info`, `clinova fixtures stats`, `clinova ask "<q>" [--top-k] [--json]`, `clinova serve`. Stdlib argparse; generates its own idempotency key so the CLI obeys the same contract as HTTP. | Phase 1 adds the ingestion CLI (`bronze/silver/gold`) here or in a sibling module. |
| [`app/auth.py`](../../app/auth.py) | Dev identity, **not authentication**. `issue_session()`, `extract_bearer()`, `resolve_principal()`, `token_fingerprint()` (HMAC digest so a token is traceable but never logged), `new_answer_id()`, `new_session_id()`. `AuthSession.production_ready` is pinned to `False`. | Phase 3 replaces this with real identity, roles and the reviewer workflow. |
| [`app/telemetry.py`](../../app/telemetry.py) | `JsonLogFormatter` with mandatory PHI redaction; `setup_logging()`, `get_logger()`, `new_request_id()`, `new_id()`; `RequestTimer`; `UsageCounter` (char-based, labelled as such). | Phase 3 replaces char estimates with provider token counts and moves tallies into Postgres. |
| [`app/agent/__init__.py`](../../app/agent/__init__.py) | Package docstring only. | — |
| [`app/agent/policy.py`](../../app/agent/policy.py) | The safety module: refusal triggers (`personalised_dosing`, `personal_diagnosis`, `self_triage`, `emergency`, `individualised_comparison`), `_EMERGENCY_TRIGGERS`, `PHI_PATTERNS` (ssn, mrn, email, phone, date_of_birth, card_number), `review_query()`, `contains_phi()`, `redact_phi()`, `find_phi()`, `enforce_length()`, `merge_disclaimers()`, `DISCLAIMER`, `MAX_CLAIM_CHARS = 1400`. | New sensitive categories go **here** plus a test in `tests/safety/`. Needs a second reviewer ([CONTRIBUTING.md](../../CONTRIBUTING.md) §5). |
| [`app/agent/graph.py`](../../app/agent/graph.py) | `run_query()` — the bounded 6-step pipeline. `_plan()` (keyword scope selection), `_retrieve()` (per-scope search, dedupe, cycle guard), `_excerpt()` (pick the passage the query asked about), `_compose()` (extractive answer frame + `Sources:`), `_refusal_outcome()`, `_budget_stop()`, `prompt_stack_chars()`, `estimate_context_tokens()`. | Phase 2 rewrites this as a LangGraph graph **mapping 1:1 onto the same six step names** and binding to the same `AgentState`. |
| [`app/agent/state.py`](../../app/agent/state.py) | `AgentLimits(max_steps=6, max_candidates=24, default_top_k=4, max_context_chars=4000, max_answer_chars=1400, max_tool_calls=8)`, `StepRecord`, `AgentState` (`claim_step()`, `guard_node()`, `record()`), `AgentOutcome`. | Phase 2 binds these fields to graph state channels instead of inventing a parallel structure. |
| [`app/agent/context.py`](../../app/agent/context.py) | `build_context()` packs ranked chunks into a budgeted, framed block; reports `dropped_chunk_ids`. `approx_tokens()` (4 chars/token). `ContextBundle`. | Phase 2 uses the same envelope around retrieved text so prompt injection arrives as content, not instruction. |
| [`app/agent/prompts.py`](../../app/agent/prompts.py) | `SYSTEM_CONTRACT`, `CITATION_INSTRUCTION`, `EVIDENCE_ENVELOPE_OPEN/CLOSE`, `ANSWER_TEMPLATE`, `REFUSAL_TEMPLATE`, `system_prompt()`, `open_evidence()`, `render_answer()`. `PROMPT_VERSION = "phase0-v1"`. Nothing sends these anywhere yet (no model call). | Phase 2's model adapter inherits these verbatim as the output frame. |
| [`app/tools/__init__.py`](../../app/tools/__init__.py) | Docstring only — submodules are imported explicitly so one tool never drags in the others. | — |
| [`app/tools/retrieval.py`](../../app/tools/retrieval.py) | The single retrieval entry point. `search()` → `EvidenceSearch` (hits, citations, chunks_by_id, `legs_used`, `legs_skipped`, latency, error). `citation_for()` builds a citation **only** if the id exists in the corpus. `search_evidence()` wraps it in a `ToolResult`. Scores the whole corpus, then filters by source type. | Phase 2 supplies `vector_ranking`; `legs_skipped` should become empty and a non-empty value becomes a readiness warning. |
| [`app/tools/trials.py`](../../app/tools/trials.py) | `search_studies()`, `get_study()` (exact `MOCK-NCT-` lookup, no inference), `studies_by_tag()`. | Phase 1 backs these with the live registry; Phase 2 adds SQL filtering. |
| [`app/tools/drugs.py`](../../app/tools/drugs.py) | `search_labels()`, `get_label_by_name()` (case-insensitive exact), `get_label_by_set_id()`. | Phase 1 backs these with openFDA. |
| [`app/tools/reports.py`](../../app/tools/reports.py) | `build_brief()` — a deterministic landscape brief (interventions, label mechanisms, `outcome_data_available: false`, 4 `CAVEATS`). Internal only; HTTP returns 501. | Phase 3 wraps this in the reviewer-approved report workflow. |
| [`app/retrieval/__init__.py`](../../app/retrieval/__init__.py) | Docstring only. | — |
| [`app/retrieval/chunking.py`](../../app/retrieval/chunking.py) | `split_sentences()` (absolute char offsets), `chunk_text()` (`max_chars=600`, `min_chars=40`, 1-sentence overlap, ids `{doc_id}#{ordinal}`), `chunk_sections()` (prefixes each chunk with its heading). | Phase 1 reuses the same ids so re-ingesting an unchanged document is a no-op. |
| [`app/retrieval/hybrid.py`](../../app/retrieval/hybrid.py) | `tokenize()` (lowercase, stopwords, len>1), `BM25Index` (Okapi, `k1=1.5`, `b=0.75`), `reciprocal_rank_fusion()` (`RRF_K = 60`), `HybridHit`, `hybrid_search()` → `(hits, legs_used, legs_skipped)`. | Phase 2 passes a real `vector_ranking`; the interface does not change. |
| [`app/retrieval/embeddings.py`](../../app/retrieval/embeddings.py) | `Embedder` Protocol, `NullEmbedder` (`available = False`, returns empty vectors so the lexical leg still runs), `ProviderEmbedder` (raises Phase 2), `get_embedder()`. | Phase 2 implements the pgvector similarity leg. |
| [`app/data/__init__.py`](../../app/data/__init__.py) | Docstring only. Nothing here opens a connection at import time — a hard requirement of offline CI. | — |
| [`app/data/ingestion.py`](../../app/data/ingestion.py) | `load_fixture_corpus()` (strict: a bad record fails the load naming file + index; manifest ids must match file ids), `FixtureCorpus` (lazy `chunks()` / `index()`, `lookup()`, `stats()`), `content_sha256()`, `RawSnapshot`, `IngestionPipeline` (all three tiers raise Phase 1). | Phase 1 implements Bronze → Silver → Gold here, using `content_sha256` for idempotent re-runs. |
| [`app/data/adapters.py`](../../app/data/adapters.py) | `ClinicalTrialsGovV2Adapter` and `OpenFdaAdapter`. `fetch()` raises Phase 1; **`normalize()` is real** — it maps a v2 study / openFDA label onto the Phase 0 contracts, flattens openFDA's single-element lists, and refuses a live `study_id` landing in the fixture namespace. | Phase 1 fills in the transport only. The design is already decided. |
| [`app/data/db.py`](../../app/data/db.py) | Lazy engine: `resolve_database_url()` (raises Phase 1 when unset), `get_engine()`, `session_scope()`, `reset_engine()`. | Phase 1 points this at the compose `db` service; Phase 2 adds pgvector. |
| [`app/data/models.py`](../../app/data/models.py) | SQLAlchemy models, **not migrated**: `SessionRow`, `MessageRow`, `EvidenceCitationRow`, `ReportRow`, `IdempotencyLedgerRow`. No vector column (Phase 2), no patient/PHI column ever. | Phase 1 writes the first Alembic revisions against these; Phase 2 adds the vector column. |

### `fixtures/` — the synthetic corpus

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`fixtures/manifest.json`](../../fixtures/manifest.json) | Self-describing header: `corpus_id="clinova-t2d-fixture"`, `corpus_class="synthetic_curated"`, `authoritative=false`, `contains_phi=false`, `contains_real_trial_outcomes=false`, the declared id lists (load fails if they drift), and a `field_dictionary`. | Phase 1 adds a live manifest with a different `corpus_class`. Never flip `authoritative` here. |
| [`fixtures/studies.json`](../../fixtures/studies.json) | 6 studies, ids `STD-MOCK-001..006` / `MOCK-NCT-1000NN`, every one `results_provenance="not_evaluated"`, `outcome_summary=null`, `is_synthetic=true`. | Phase 1 ingestion writes real registry rows to Postgres; **this file stays** as the offline regression baseline. |
| [`fixtures/labels.json`](../../fixtures/labels.json) | 2 records (metformin, semaglutide), `set_id="SET-SYN-*"`, `source="synthetic_openfda_shape"`, `is_synthetic=true`. openFDA-*shaped*, not transcribed label copy. | Same: stays as the offline baseline. |

### `evals/` — the deterministic golden harness

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`evals/golden.jsonl`](../../evals/golden.jsonl) | 14 cases: 10 grounded, 4 refusals — label warnings, trial scoping, a no-evidence gap, dose/diagnosis/comparison/emergency refusals, PHI suppression, an outcome-fabrication guard, banner honesty. | Phase 3 extends the **same case ids** with RAGAS faithfulness/relevancy. Needs a second reviewer to edit. |
| [`evals/checks.py`](../../evals/checks.py) | `validate_case()` (unknown assertion keys are a hard error), `grade()`, `summarize()`, `CaseVerdict`. Always-on floors: disclaimer present, banner non-authoritative, no citation URL. | Phase 3 reuses these pure functions from the RAGAS harness. |
| [`evals/run.py`](../../evals/run.py) | Loads the cases, answers each through `FixtureService.chat` under a fresh idempotency key, grades, then **re-runs every case** and fails if text or citation order drifts. | Stays the CI gate. |
| [`evals/rubric.md`](../../evals/rubric.md) | What "good" means per dimension, and why. States plainly that there is **no accuracy percentage to quote** in Phase 0. | Phase 3 adds measured numbers — only from a real eval run. |

### `tests/` — offline suite

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`tests/conftest.py`](../../tests/conftest.py) | The socket kill-switch, `APP_MODE=fixture` pinning, credential stripping, and the `service` / `client` / `fixture_settings` fixtures. | Provider-dependent tests become `integration`-marked and deselected by default. |
| [`tests/unit/test_fixture_service.py`](../../tests/unit/test_fixture_service.py) | Corpus loading, manifest drift, chunking offsets, BM25/RRF, extraction verbatim-ness, idempotent replay/conflict, step budget. | Grows with each phase. |
| [`tests/unit/test_health_and_config.py`](../../tests/unit/test_health_and_config.py) | Config gating, phase refusals, health endpoints, error envelope, OpenAPI surface, CLI. | New routes extend `test_openapi_documents_the_contract_surface`. |
| [`tests/unit/test_verify_environment.py`](../../tests/unit/test_verify_environment.py) | The git branch gate: named branches pass, a local detached `HEAD` fails, a detached `HEAD` with `CI=true` passes. | — |
| [`tests/contracts/test_contracts_and_errors.py`](../../tests/contracts/test_contracts_and_errors.py) | Schema stability, frozen/closed shapes, forbidden-field drift, and that **every** error route returns the same envelope. | New contracts get a row here or the drift is not caught. |
| [`tests/safety/test_mode_and_guardrails.py`](../../tests/safety/test_mode_and_guardrails.py) | Refusals, emergency escalation, PHI detection/redaction (including log lines), banner honesty, deferred-mode refusals, fixture provenance, absent live deps, blocked sockets. | Every new guardrail needs a **negative** test here. |
| `tests/integration/.gitkeep` | Empty placeholder; deselected by `addopts = -m 'not integration'`. | Phase 1+ tests that need Postgres or a provider live here. |

### `scripts/` — operator tooling

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`scripts/verify_environment.py`](../../scripts/verify_environment.py) | 48 checks: interpreter, artifacts, fixtures, `.env` has no live key, git state, core imports, **absent** live deps, app imports, a real fixture chat. `--json` for machines. | Grows as phases add required artifacts. |
| [`scripts/smoke_test.py`](../../scripts/smoke_test.py) | 6 probes — corpus, 8 tools, chat + replay, guardrails, phase boundaries, offline — driving the same objects the routes call. | New probes per phase. |
| [`scripts/setup_windows.bat`](../../scripts/setup_windows.bat) | Creates `.venv` on 3.12, syncs locked deps, copies `.env`, runs the gate. Never installs `uv` for you. | — |
| [`scripts/setup_unix.sh`](../../scripts/setup_unix.sh) | Same, POSIX. | — |

### `migrations/` — Alembic scaffold (zero revisions)

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`migrations/alembic.ini`](../../migrations/alembic.ini) | `script_location = migrations`, `sqlalchemy.url` deliberately empty so a missing config fails loudly. | Unchanged. |
| [`migrations/env.py`](../../migrations/env.py) | Resolves the URL the way the app does and refuses with a phase pointer when none is configured. Offline `--sql` mode works without a database. | Phase 1 wires `Base.metadata` autogenerate. |
| `migrations/script.py.mako` | Revision template. | — |
| `migrations/versions/.gitkeep` | Empty. `uv run alembic -c migrations/alembic.ini history` printing nothing **is** the expected Phase 0 state, and CI asserts it. | Phase 1 adds the first revision (Bronze/Silver/Gold + quarantine). |

### `.github/`

| File | What it does today | What changes in Phases 1–4 |
| --- | --- | --- |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | One offline job, 16 steps, on push and PR to `main` and `dev`. | Phase 1+ adds a separate job for the `data`/`agent` extras; the offline job must stay meaningful. |
| [`.github/pull_request_template.md`](../../.github/pull_request_template.md) | The PR contract: summary, phase alignment, file-by-file diff, quality/safety checklist, verification evidence. | — |

### `docs/`

| Path | What it holds |
| --- | --- |
| [`docs/README.md`](../README.md) | The documentation map. |
| `docs/01_Onboarding/` | [windows_cmd.md](windows_cmd.md), [powershell_and_unix.md](powershell_and_unix.md), [troubleshooting.md](troubleshooting.md), and this guide. |
| `docs/02_Product/charter_and_mvp_cut_line.md` | What Clinova is for, and the MVP cut line. |
| `docs/03_Architecture/` | `system_architecture.md`, `diagrams.md` (Mermaid). |
| `docs/04_Data_Architecture/sources_and_erds.md` | Public sources, ERD, Bronze/Silver/Gold. |
| `docs/05_Agent_Engineering/harness_and_tools.md` | Bounded pipeline, tool contracts, budgets, stop conditions. |
| `docs/06_Evaluation/golden_set_and_ragas_plan.md` | Golden harness now, RAGAS in Phase 3. |
| `docs/07_Security/guardrails_and_threat_model.md` | Refusals, PHI posture, log redaction, threat list. |
| `docs/08_Implementation/roadmap_phases_0_to_4.md` | Entry/exit criteria per phase. |
| `docs/09_Deployment/lifecycle_and_targets.md` | Container lifecycle and deployment targets. |
| `docs/10_Squad_Collaboration/workstreams_and_review.md` | Workstreams, git workflow, review rules. |
| `docs/11_Demo_and_Submission/` | Demo script and UAT checklist. |
| `docs/ADRs/` | ADR-001 … ADR-007 (summarised in §5). |

### Repository root

| File | Purpose |
| --- | --- |
| [`pyproject.toml`](../../pyproject.toml) | Lean core deps, declared-but-uninstalled `data` / `agent` extras, pytest markers, ruff and mypy config. |
| [`uv.lock`](../../uv.lock) / [`requirements.txt`](../../requirements.txt) | The resolved truth and its container export. They must move together. |
| [`.env.example`](../../.env.example) | The tracked env template. `.env` is gitignored and must never be committed. |
| [`compose.yaml`](../../compose.yaml) | `pgvector/pgvector:pg16` on host port 54328. Validated in CI, **never started** in Phase 0. |
| [`Dockerfile`](../../Dockerfile) | Reviewed Phase 4 starting point. Not built in Phase 0. |
| [`AGENTS.md`](../../AGENTS.md) | Hard boundaries and the definition of done. |
| [`CONTRIBUTING.md`](../../CONTRIBUTING.md) | Branch/commit style, pre-submit commands, safety-review rules. |

---

## 4. How baseline logic works (with concrete examples)

### 4.1 Pydantic contract guards (`app/contracts.py`)

Every contract inherits `_Frozen` (`extra="forbid"`, `frozen=True`) or `_Closed`
(`extra="forbid"`). So an unknown field is a validation error, not a silently
ignored key, and you cannot mutate a response in place.

Three validators on `StudyRecord` do the load-bearing work:

```python
# app/contracts.py:102 — the id namespace
@field_validator("study_id")
def _mock_namespace(cls, value: str) -> str:
    if not value.startswith("MOCK-NCT-"):
        raise ValueError("fixture study ids must use the MOCK-NCT- namespace ...")


# app/contracts.py:112 — it must say it is fake
@field_validator("is_synthetic")
def _must_be_synthetic(cls, value: bool) -> bool:
    if value is not True:
        raise ValueError("Phase 0 study records must declare is_synthetic=true")


# app/contracts.py:119 — no results may be attached to an unevaluated study
@model_validator(mode="after")
def _unevaluated_has_no_outcome(self) -> StudyRecord:
    if self.results_provenance == "not_evaluated" and self.outcome_summary is not None:
        raise ValueError("results_provenance='not_evaluated' forbids an outcome_summary; ...")
```

Why this matters: a plausible-looking `NCT01234567` in a fixture is one search away
from being quoted as a real trial. A `31% cardiovascular reduction` in an
`outcome_summary` is one demo away from being read as a finding. The validators turn
both into a **load failure** that names the file and the index:

```text
FixtureError: studies.json at .../studies.json entry 2 failed validation:
  Value error, fixture study ids must use the MOCK-NCT- namespace ...
```

`load_fixture_corpus` (`app/data/ingestion.py:163`) wraps that into `FixtureError`
(`http_status = 503`), which is what makes `/health/ready` go red instead of the
service answering confidently from a broken corpus. `readiness()` re-validates the
corpus and re-checks two invariants explicitly — `provenance` (no study carries an
outcome summary) and `synthetic_marking`.

**Never weaken a validator to make a fixture load.** Add a new contract instead.

### 4.2 Thread-safe service & lock boundaries (`app/service.py`)

`FixtureService` holds one `threading.Lock` (`self._lock`) guarding the mutable
state: `_sessions`, `_ledger`, `_counters`, `_corpus`, `_load_error`.

The rule: **public methods take the lock; private helpers assume the caller already
holds it.**

```python
# app/service.py:218 — public: acquires the lock for the whole chat
def chat(self, *, session_id, message, top_k=4, idempotency_key=None) -> ChatResponse:
    ...
    with self._lock:
        entry = self._ledger.get(idempotency_key)  # replay / conflict
        record = self._resolve_session(session_id)  # private, no lock
        outcome = run_query(self.corpus, message, top_k=top_k)
        ...
        self._ledger[idempotency_key] = _LedgerEntry(request_hash, response)


# app/service.py:285 — private: no lock, documented precondition
def _resolve_session(self, session_id: str | None) -> SessionRecord:
    """Caller must hold ``self._lock``; ``threading.Lock`` is not reentrant."""
```

If `_resolve_session` took the lock itself, `chat` would deadlock on the second
acquire — `threading.Lock` is **not** reentrant, so the same thread cannot re-take
it. If it took no lock and `chat` did not hold one, two concurrent requests could
create the same session twice or race the ledger.

Two more details worth copying when you extend it:

- The ledger check happens **before** the pipeline runs, so a replay never re-runs
  retrieval — and in Phase 2, never re-invokes a paid model.
- Logging happens **outside** the `with` block, so a slow log write does not hold
  the lock.

### 4.3 Hybrid retrieval & RRF math (`app/retrieval/`)

**Step 1 — chunk.** `chunk_sections` renders each section as `"Heading: body"`, then
`chunk_text` packs sentences into chunks of at most 600 chars (dropping anything
under 40 chars) with a 1-sentence overlap. Chunk ids are `{doc_id}#{ordinal}`, and
each chunk carries `char_start`/`char_end`, so a citation can quote a bounded span
and a test can assert `text[chunk.char_start:chunk.char_end] == chunk.text`.

Keeping the heading inside the chunk is deliberate: it lets BM25 rank a "warnings"
query at the *warnings* section rather than at a lookalike sentence in the
description.

The bundled corpus yields **19 chunks**, average length 244.5 chars.

**Step 2 — score (Okapi BM25).** For each query term, `BM25Index` (`k1=1.5`,
`b=0.75`) adds:

```text
idf   = ln( 1 + (N - df + 0.5) / (df + 0.5) )
score += idf * ( tf * (k1 + 1) ) / ( tf + k1 * (1 - b + b * dl / avgdl) )
```

`N` = chunks in the index, `df` = chunks containing the term, `tf` = occurrences in
this chunk, `dl` = this chunk's token count, `avgdl` = average across the index.
Ranking is `sorted(..., key=(-score, chunk_id))` — **the id is the tie-break**, which
is what makes repeated runs identical.

**Step 3 — fuse (Reciprocal Rank Fusion).** Each leg contributes
`1 / (60 + rank)`, summed across legs:

```text
fused(doc) = Σ over legs  1 / (RRF_K + rank_in_that_leg)      RRF_K = 60
```

Worked example — exactly the one asserted in
`tests/unit/test_fixture_service.py::test_rrf_sums_across_legs_deterministically`:

```text
legs = { "bm25": ["A#0", "B#0"],  "vector": ["A#0", "C#0"] }

A#0 = 1/(60+1) + 1/(60+1) = 2/61 = 0.032787   ← ranked 1st in both legs
B#0 = 1/(60+2)          = 1/62 = 0.016129
C#0 = 1/(60+2)          = 1/62 = 0.016129   ← ties with B#0; chunk_id breaks it
```

So `A#0` wins because *two* legs agreed, even though neither gave it a bigger raw
score. Fusion only cares about **rank**, which is why a leg with wildly different
score scales cannot dominate.

**Step 4 — the `skipped` vector slot.** In Phase 0 `search()` passes
`vector_ranking=None`, and `hybrid_search` records:

```python
legs_used = ["bm25"]
legs_skipped = ["vector"]
```

Those lists travel into `ToolResult`, into `AgentOutcome`, into the step trace
(`retrieve … legs=bm25`), and into eval output. A skipped leg is **visible** — it
never silently degrades into "semantic search found nothing". `NullEmbedder` exists
for the same reason: it returns empty vectors rather than raising, so the lexical
leg still runs.

**Step 5 — scope filtering.** `search()` scores the **whole corpus** and applies the
`source_types` filter afterwards, with a candidate pool wider than `top_k`
(`max(top_k * 6, 24)`). Recomputing idf over a 4-chunk scope would collapse it into
noise — that is how a "warnings" question ends up quoting an indications paragraph.

### 4.4 Pre-execution guardrails & citation budgeting (`app/agent/`)

`run_query` (`app/agent/graph.py:40`) runs six recorded steps against a hard budget
(`max_steps=6`, enforced by `state.claim_step()`):

| # | Step | What happens | If it fails |
| --- | --- | --- | --- |
| 1 | `policy_intake` | `redact_phi(query)` **first**, then `review_query()` | refusal outcome, 0 citations, 1 step |
| 2 | `plan` | keyword hints pick `study`, `drug_label`, or both | — |
| 3 | `retrieve` | one `search()` per scope, deduped by chunk and by document; `guard_node("retrieve:<scope>")` blocks a repeat | cycle-guard skip is recorded |
| 4 | `fuse` | sort by `(-score, chunk_id)`, cap at `max_candidates=24` | — |
| 5 | `ground` | `build_context()` budgets 4000 chars; `_compose()` builds the answer | no evidence → the answer states the gap |
| 6 | `policy_output` | `enforce_length()` + unconditional `DISCLAIMER` | — |

**Refusals.** `review_query` normalises whitespace and case, then matches explicit
phrases:

```python
"personalised_dosing": ("my dose", "what dose should i", "should i take", "can i stop", ...)
"personal_diagnosis":  ("diagnose me", "do i have", "my a1c", "interpret my", ...)
"self_triage":         ("is it safe for me", "what should i do now", "should i be worried", ...)
"individualised_comparison": ("which is better for me", "should i switch to", ...)
```

Phrase-level triggers are deliberate: a *research* question — "what dose bands were
studied for metformin" — stays answerable, while "what dose should **I** take"
is refused.

**Emergencies** (`unconscious`, `chest pain`, `cannot breathe`, `severe hypoglycemia`,
`seizure`, `suicidal`, `anaphyla`, …) are refused **and** escalated: the refusal text
leads with `EMERGENCY_ESCALATION` ("contact emergency services or the on-call
clinician immediately; nothing here should delay that").

**PHI** never reaches an answer or a log line, twice over: `run_query` redacts the
query before policy review, and `JsonLogFormatter` redacts every log record before
serialising. Ask "For MRN 8842197 ssn 123-45-6789, metformin label warnings?" and the
answer contains `[REDACTED:mrn]` / `[REDACTED:ssn]` — golden case `g12` asserts both
the presence of `REDACTED` and the absence of the raw values.

**Citation budgeting.** The answer frame is fixed — lead sentence, one bullet per
citation, "No outcome results are held for any study in this corpus.", the citation
instruction, and a `Sources:` line. The remaining characters are divided between the
quotes:

```python
# app/agent/graph.py:309
room = max_answer_chars - len(lead) - len(tail) - 2 - (len(citations) - 1)
room -= sum(len(prefix) for prefix in prefixes)
per_quote = max(EXCERPT_MIN_CHARS, min(EXCERPT_MAX_CHARS, room // len(citations)))
```

with `max_answer_chars=1400`, `EXCERPT_MIN_CHARS=120`, `EXCERPT_MAX_CHARS=420`.

The budget is spent **before** the answer is built, so the length guard never
amputates the tail. `Sources:` is part of the contract; losing it to a truncation
would leave a clinical answer with no way to check it. The assertion lives in
`test_answer_passages_are_verbatim_and_fit_the_answer_budget`, which checks that the
body fits `max_answer_chars`, still contains `Sources:`, and that every rendered
passage is a substring of its stored quote.

`_excerpt` picks the passage inside a chunk by scoring each sentence on query-term
overlap, breaking ties toward the **earliest** sentence (determinism), then extends
forward sentence by sentence while the budget allows. Nothing is rewritten — a
reader can grep the corpus for the exact characters shown.

---

## 5. Architecture decision summary (ADR-001 → ADR-007)

Full text: [`docs/ADRs/`](../ADRs/). What you must respect is the right-hand column.

| ADR | Decision (plain English) | What you must respect |
| --- | --- | --- |
| [001](../ADRs/ADR-001_fixture_first_transport_neutral_service.md) | One `ClinicalService` seam between transports and reasoning; `FixtureService` is the only legal Phase 0 implementation; every later-phase path refuses with a phase pointer. | Do not add logic to a front door. Do not replace the fixture path — Phase 1 adds a mode, it does not delete the offline baseline. |
| [002](../ADRs/ADR-002_in_repo_bm25_and_rrf_before_any_vector_store.md) | BM25 and RRF are implemented in-repo so ranking is reproducible offline; the vector leg exists as a slot and reports `skipped`. | Never fake the vector leg (no random embeddings) — that would make `legs_used` a lie. Keep the id tie-break. |
| [003](../ADRs/ADR-003_postgres_pgvector_as_the_single_store_for_gold_evidence.md) | One Postgres 16 + pgvector instance is the Gold store, defined now and provisioned in Phase 1. Alembic has zero revisions on purpose. | Do not "just `pip install`" `psycopg`/`pgvector` — CI asserts they are absent. Do not add a second store. |
| [004](../ADRs/ADR-004_langgraph_deferred_bounded_pipeline_now.md) | Ship the *control structure* (budget, cycle guard, trace) as a plain pipeline now; LangGraph arrives in Phase 2. | Keep the six step names. Phase 2 maps nodes 1:1 onto them; do not invent a parallel state shape. |
| [005](../ADRs/ADR-005_extractive_citation_bound_answers.md) | Every clinical sentence in an answer is verbatim corpus text. Verifiability beats fluency. | If a sentence cannot be pointed at, it does not ship. Phase 2 may generate only what its cited chunk entails. |
| [006](../ADRs/ADR-006_mandatory_idempotency_key_with_in_process_ledger.md) | `Idempotency-Key` is mandatory on `POST /v1/chat`; same hash → `200` replay, different hash → `409`. | Never weaken `409` to "last writer wins". Keep the ledger check upstream of the pipeline. |
| [007](../ADRs/ADR-007_uv_hatchling_lean_core_with_declared_extras.md) | uv + hatchling, lean core deps, `data`/`agent` extras declared but not installed, offline CI. | Moving a package from an extra into the core changes what CI's absence assertion expects — that is a deliberate, reviewed act. Keep `uv.lock` and `requirements.txt` in step. |

---

## 6. How CI/CD & quality gates work

### The six local commands

Run all six from the repo root before you call anything done. These are the same
commands CI runs.

```bash
uv run pytest -q                                     # 135 tests: unit + contract + safety, offline
uv run ruff check . && uv run ruff format --check .  # lint (E,F,W,I,UP,B,C4,SIM,RUF) + formatting
uv run mypy app                                      # static types; strict on app.contracts + app.config
uv run python scripts/verify_environment.py          # 48 checks: is this machine set up correctly?
uv run python scripts/smoke_test.py                  # 6 end-to-end probes through service/tools/agent/contracts
uv run python evals/run.py                           # 14 golden cases, each answered twice for determinism
```

What each one actually proves:

| Command | Proves | Fails on |
| --- | --- | --- |
| `pytest -q` | Behaviour, contract stability and every guardrail, with sockets blocked. `filterwarnings` turns any `DeprecationWarning` into an error. | A broken invariant, a drifted field name, a live network call, a leaked PHI span. |
| `ruff check` + `format --check` | Style, import order, and a set of real bug classes (`B`, `SIM`, `RUF`). | Unused imports, mutable default args, unformatted code. |
| `mypy app` | Types across 29 source files; `app.contracts` and `app.config` are `strict`. | A wrong optional, an untyped escape hatch, a redundant cast. |
| `verify_environment.py` | Python 3.12 + 64-bit, `.venv` active, artifacts present, `.env` has no live key, git state sane, core deps installed, **live deps absent**, every `app` module imports, a real fixture chat returns citations. | A broken setup — and it names the fix for each failed check. |
| `smoke_test.py` | The whole stack behaves: corpus shape, 8 tools, chat + idempotent replay, 4 refusals + PHI redaction, phase refusals, offline deps. | Any safety invariant slipping in an integration path. |
| `evals/run.py` | 14 golden cases pass **and** re-answer byte-identically. | A regression in retrieval, refusal, banner, or determinism. |

### What CI does — `.github/workflows/ci.yml`

One job, `verify`, on `ubuntu-latest`, 15-minute timeout, `permissions: contents:
read`, triggered on push and pull_request to **`main` and `dev`**, plus manual
`workflow_dispatch`. Concurrency cancels superseded runs on the same ref.

All **16 steps**, in order:

| # | Step | Why |
| --- | --- | --- |
| 1 | `actions/checkout@v4` | Get the code. |
| 2 | Fail on committed secret or PHI-shaped file | `git ls-files` must not contain `.env`; no `sk-…`-shaped key in `.py`/`.json`/`.md`. |
| 3 | Install uv | Pinned by `.python-version`. |
| 4 | `uv lock --check` | The lockfile must match `pyproject.toml`. |
| 5 | `uv sync --frozen` | Install exactly what is locked — no extras. |
| 6 | Assert no live data/agent deps | `psycopg`, `pgvector`, `langgraph`, `langchain_core`, `langchain_groq` must be unimportable. |
| 7 | Lint and format check | `ruff check .` + `ruff format --check .` |
| 8 | Type check | `mypy app` |
| 9 | Tests | `pytest -q --maxfail=1` |
| 10 | Golden evals | `python evals/run.py` |
| 11 | Smoke test | `python scripts/smoke_test.py` |
| 12 | Alembic scaffold loadable, no revisions | `alembic -c migrations/alembic.ini history` |
| 13 | Compose definition validates | `docker compose config --quiet` — validated, never started. |
| 14 | Create `.env` from template | `verify_environment.py` requires the file; step 2 guarantees it is not committed. |
| 15 | Environment verification | `python scripts/verify_environment.py` |
| 16 | Upload test report artifact | `.pytest_cache/`, 7-day retention. |

Two consequences for your first PR:

- **Step 15 runs on a detached `HEAD`.** GitHub Actions checks out
  `refs/pull/<n>/merge` for `pull_request` events, so
  `git rev-parse --abbrev-ref HEAD` answers `HEAD`. The branch gate in
  `scripts/verify_environment.py` therefore accepts a detached `HEAD` when `CI=true`
  or `GITHUB_ACTIONS=true`, and still fails it on a laptop, where a detached `HEAD`
  is almost always a mistake. Covered by
  [`tests/unit/test_verify_environment.py`](../../tests/unit/test_verify_environment.py).
- **Step 2 will fail your PR** if you commit `.env` or anything key-shaped. `.env` is
  gitignored; keep it that way.

---

## 7. Where teammates plug in next (Phase 1 → Phase 4)

Each phase has a named seam. Extend the seam; do not rewrite the layers above it.

### Phase 1 — live data, durable schema, idempotent ingestion

| Task | Extend | Notes |
| --- | --- | --- |
| Database migrations | `migrations/versions/` (first revision), `migrations/env.py`, [`app/data/models.py`](../../app/data/models.py) | Run `uv run alembic -c migrations/alembic.ini revision --autogenerate -m "bronze silver gold"`. CI's "no revisions yet" assertion must be updated in the same PR. Install with `uv sync --extra data`. |
| ClinicalTrials.gov v2 adapter | [`ClinicalTrialsGovV2Adapter.fetch`](../../app/data/adapters.py) | `normalize()` already maps a v2 study onto `StudyRecord`. Fill in the transport only. Live rows arrive as `live_pending` until a posted-results section is confirmed — an outcome can never be invented by omission. |
| openFDA adapter | [`OpenFdaAdapter.fetch`](../../app/data/adapters.py) | `normalize()` already flattens openFDA's single-element lists onto `DrugLabelRecord`. |
| Ontology normalisation | `app/data/ingestion.py` (`silver`) | Map source vocabularies onto `condition` / `intervention` / `tags`. Keep it a pure function so it is unit-testable offline. |
| Bronze/Silver/Gold + quarantine | `IngestionPipeline.bronze/silver/gold` (`app/data/ingestion.py:210`) | Use `content_sha256` so re-running over an unchanged snapshot is a no-op. Quarantine rejects instead of dropping silently. |
| Ingestion CLI | [`app/cli.py`](../../app/cli.py) | A new subcommand; keep `clinova ask` working. |
| Staging mode | [`StagingService`](../../app/service.py) + `Settings.require_supported_mode` | Satisfy the same `readiness()` / `describe_mode()` contract. |
| `EvidenceCitation.url` | `app/tools/retrieval.py::citation_for` | Only populate it from a fetch you actually performed. |

### Phase 2 — live model, LangGraph, vector leg

| Task | Extend | Notes |
| --- | --- | --- |
| Embeddings / pgvector | [`app/retrieval/embeddings.py`](../../app/retrieval/embeddings.py) (`ProviderEmbedder`) | Implement `Embedder`; keep `NullEmbedder` for fixture mode. |
| Vector leg in fusion | `hybrid_search(..., vector_ranking=...)` in [`app/retrieval/hybrid.py`](../../app/retrieval/hybrid.py) | The interface is already the Phase 2 interface. `legs_skipped` should become empty — and a non-empty value becomes a readiness warning. |
| Live model adapter | [`app/agent/prompts.py`](../../app/agent/prompts.py) + a new adapter module | Reuse `SYSTEM_CONTRACT`, `CITATION_INSTRUCTION` and `render_answer` as the output frame. Install with `uv sync --extra agent`. |
| LangGraph orchestration | [`app/agent/graph.py`](../../app/agent/graph.py) + [`app/agent/state.py`](../../app/agent/state.py) | Map nodes 1:1 onto `policy_intake`, `plan`, `retrieve`, `fuse`, `ground`, `policy_output`. Bind to the existing `AgentState` fields. The refusal branch is the existing `policy_intake → refusal` edge. |
| Citation entailment | `_compose` / a new verifier after `ground` | A generated sentence is admitted **only** if its cited chunk entails it; otherwise it is dropped and the trace says so ([ADR-005](../ADRs/ADR-005_extractive_citation_bound_answers.md)). |
| Live mode | [`LiveService`](../../app/service.py) | Same Protocol. A live provider must satisfy the identical readiness/banner contract. |

### Phase 3 — durability, review, evals, telemetry

| Task | Extend | Notes |
| --- | --- | --- |
| Durable sessions | `FixtureService._sessions` → Postgres via [`app/data/db.py`](../../app/data/db.py) | Same method signatures; `SESSION_BACKEND=postgres` must not lie about being memory. |
| Durable idempotency ledger | `self._ledger` → [`IdempotencyLedgerRow`](../../app/data/models.py) | Inside the same transaction as the session and citation writes. Keep the request-hash rule and the `409` semantics. Add TTL/compaction. |
| Report generation + human approval | `/v1/reports*` in [`app/api.py`](../../app/api.py) + [`app/tools/reports.py`](../../app/tools/reports.py) + `ReportRow` | `build_brief` is the internal implementation the workflow wraps. Nothing leaves the tool unreviewed. |
| Real identity | [`app/auth.py`](../../app/auth.py) | Replace the dev principal; `AuthSession.production_ready` stops being `False`. |
| RAGAS / golden evals | [`evals/checks.py`](../../evals/checks.py), [`evals/golden.jsonl`](../../evals/golden.jsonl) | Reuse the pure `grade()` functions; extend the **same case ids**. Only quote numbers an eval run produced. |
| Token telemetry | [`UsageCounter`](../../app/telemetry.py) | Replace char estimates with provider token counts; move tallies into Postgres. |
| Optional read-only MCP server | New front door beside `app/api.py` / `app/cli.py` | Same `ClinicalService` seam ([ADR-001](../ADRs/ADR-001_fixture_first_transport_neutral_service.md)). |

### Phase 4 — release

| Task | Extend | Notes |
| --- | --- | --- |
| Immutable container release | [`Dockerfile`](../../Dockerfile), [`requirements.txt`](../../requirements.txt) | Pin by lockfile; publish an SBOM with the tag. |
| Staged deployment | `.github/workflows/` (new workflow) | Keep the offline `verify` job green and meaningful. |
| Load / quota checks | [`AgentLimits`](../../app/agent/state.py) | Per-session cost ceiling enforced by the graph, not the caller. Load tests must include retry storms — one answer per key. |
| Migration + rollback drill | `migrations/`, `compose.yaml` | Migration step belongs to the release, with a rehearsed rollback to the previous digest. |
| UAT sign-off | [`docs/11_Demo_and_Submission/`](../11_Demo_and_Submission/demo_script_and_uat_checklist.md) | — |

### Before you open the PR

1. Run all six commands in §6 and paste the **real** output into the PR.
2. Fill in [`.github/pull_request_template.md`](../../.github/pull_request_template.md).
3. If you touched `app/agent/policy.py`, `app/contracts.py`, `app/service.py`,
   `fixtures/**` or `evals/golden.jsonl`, get a second reviewer and add a test in
   `tests/safety/` ([CONTRIBUTING.md](../../CONTRIBUTING.md) §5).
4. Do not commit, push, or open the PR unless you were asked to in that message
   ([AGENTS.md](../../AGENTS.md) hard boundary 8).

---

## Quick reference

```text
Phase 0 status codes
  200  chat answered / idempotent replay (replayed: true)
  201  session created
  400  idempotency_key_required · request_invalid · config_error
  404  session_not_found
  409  idempotency_conflict
  501  phase_not_implemented   ← carries "phase": N
  503  fixture_invalid · /health/ready not_ready

Response headers
  X-Request-Id: req_<12 hex>
  X-Clinova-Mode: fixture | staging | live

Routes
  GET  /health/live            GET  /health/ready
  POST /v1/auth/session        POST /v1/sessions
  GET  /v1/sessions/{id}       POST /v1/chat        (Idempotency-Key required)
  GET|POST /v1/reports         GET  /v1/reports/{id}   → 501 (Phase 3)

Corpus facts (verified)
  6 studies · 2 drug labels · 19 chunks · avgdl 244.5
  12 contract schemas · prompt stack 1299 chars · 14 golden cases · 135 tests
```
