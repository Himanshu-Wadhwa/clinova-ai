# Phase 1 execution — live data ingestion

This is the developer runbook for **Phase 1: Live data path**. It describes how
ingestion actually runs today: public-source fetch → Bronze → Silver (extracted +
curated + quarantine) → Gold chunks, including idempotency, CLI, CI, and the
Postgres schemas involved.

Phase 0 still serves answers from bundled fixtures (`APP_MODE=fixture`). Phase 1
adds the **write path** that lands real ClinicalTrials.gov and openFDA payloads into
Postgres. Retrieval against Gold for the chat path remains a Phase 2 concern.

**Primary code:**

| Concern | File |
|---|---|
| Orchestration | [`app/data/ingestion.py`](../../app/data/ingestion.py) — `IngestionPipeline` |
| HTTP + extract + normalize | [`app/data/adapters.py`](../../app/data/adapters.py) |
| Ontology helpers | [`app/data/ontology.py`](../../app/data/ontology.py) |
| ORM / schemas | [`app/data/models.py`](../../app/data/models.py) |
| Engine / sessions | [`app/data/db.py`](../../app/data/db.py) |
| Operator CLI | [`app/cli.py`](../../app/cli.py) — `clinova ingest` |
| Migration | [`migrations/versions/20261229_0001_medallion_schemas.py`](../../migrations/versions/20261229_0001_medallion_schemas.py) |
| Scheduled / on-demand CI | [`.github/workflows/ingest.yml`](../../.github/workflows/ingest.yml) |
| Chunking | [`app/retrieval/chunking.py`](../../app/retrieval/chunking.py) |
| Live contracts | [`app/contracts.py`](../../app/contracts.py) — `LiveStudyRecord`, `LiveDrugLabelRecord` |

---

## 1. What Phase 1 delivers

| Capability | Behaviour |
|---|---|
| Real `fetch()` | ClinicalTrials.gov API v2 paging; openFDA drug-label search |
| Medallion schemas | Dedicated Postgres schemas `bronze`, `silver`, `gold` |
| Idempotent ingest | Content-hash Bronze; skip Silver/Gold when hash already extracted |
| Quarantine | Failed extract or curated validation kept, never silently dropped |
| Replay | `clinova ingest --replay-quarantine` re-runs quarantine payloads |
| Provenance | Live rows: `is_synthetic=false`, real `source_url`; `outcome_summary` always `NULL` |

**Non-negotiables (also in the roadmap exit gate):**

1. A study with no evaluated results keeps `outcome_summary` NULL.
2. `results_provenance` for live curated studies is `live_pending` (not fabricated outcomes).
3. No PHI column appears in any migration.
4. Fixture `normalize()` still refuses real NCT ids; live rows use `normalize_live()` only.

---

## 2. Prerequisites

```bash
# 1. Data extras (psycopg / pgvector bindings)
uv sync --extra data

# 2. Postgres 16 + pgvector (local compose host port 54328)
docker compose up -d db

# 3. DATABASE_URL in .env (never commit real credentials)
# Local example:
# DATABASE_URL=postgresql+psycopg://clinova:clinova@localhost:54328/clinova

# 4. Apply medallion migration
uv run alembic -c migrations/alembic.ini upgrade head

# 5. Run ingest
uv run clinova ingest --source all
# or machine-readable:
uv run clinova ingest --source all --json
```

Bounded caps (defaults match `.env.example` and the ingest workflow):

| Env var | Setting field | Default | Role |
|---|---|---|---|
| `INGEST_CT_PAGE_SIZE` | `ingest_ct_page_size` | `10` | CT.gov `pageSize` |
| `INGEST_CT_MAX_PAGES` | `ingest_ct_max_pages` | `2` | Max CT.gov pages per run |
| `INGEST_FDA_LIMIT` | `ingest_fda_limit` | `5` | openFDA `limit` per drug query |
| `INGEST_SSL_VERIFY` | `ingest_ssl_verify` | `true` | TLS verify for fetches; keep `true` in CI |

Without `DATABASE_URL`, `resolve_database_url()` raises `PhaseBoundaryError(1, ...)`.

---

## 3. End-to-end flow

```mermaid
flowchart TD
  CLI["clinova ingest"] --> SRC{source}
  SRC -->|clinicaltrials_gov_v2| CT["ClinicalTrialsGovV2Adapter.fetch"]
  SRC -->|openfda_labels| FDA["OpenFdaAdapter.fetch x drug seeds"]
  SRC -->|--replay-quarantine| Q["Load + delete silver.quarantine"]

  CT --> RUN["IngestionPipeline.run(fetched)"]
  FDA --> RUN
  Q --> RUN

  RUN --> HASH["Canonical JSON + content_sha256"]
  HASH --> SKIP{"bronze exists AND extracted_* rows exist for hash?"}
  SKIP -->|yes| REPORT_REUSE["IngestReport bronze_reused=true"]
  SKIP -->|no| BRONZE["bronze(): bronze.snapshots"]
  BRONZE --> SILVER["silver(): extract → extracted_* → normalize_live"]
  SILVER --> CURATED["curated rows"]
  SILVER --> QUAR["failures → silver.quarantine"]
  CURATED --> GOLD["gold(): silver.studies/labels + gold.chunks"]
  GOLD --> REPORT["IngestReport counts"]
```

**CLI source selection** ([`app/cli.py`](../../app/cli.py)):

| `--source` | What runs |
|---|---|
| `all` (default) | Both adapters, sequentially |
| `clinicaltrials_gov_v2` | CT.gov only — query `"Type 2 Diabetes Mellitus"` |
| `openfda_labels` | openFDA only — seed drugs `metformin`, `semaglutide` |

`--replay-quarantine` skips fetch: loads every `silver.quarantine` row for that source,
deletes those rows, then `run(payloads)` on the stored provider items.

---

## 4. Layer-by-layer detail

### 4.1 Fetch (before Bronze)

Adapters own HTTP. The pipeline never calls the network itself; the CLI fetches, then
passes the in-memory payload to `IngestionPipeline.run()`.

#### ClinicalTrials.gov v2 — `ClinicalTrialsGovV2Adapter`

- **Endpoint:** `GET https://clinicaltrials.gov/api/v2/studies`
- **Params:** `query.cond`, `pageSize`, `format=json`, optional `pageToken`
- **Paging:** loops until `nextPageToken` is absent or `ingest_ct_max_pages` is hit
- **Return:** `list[dict]` of raw study objects (each typically has `protocolSection`)

#### openFDA labels — `OpenFdaAdapter`

- **Endpoint:** `GET https://api.fda.gov/drug/label.json`
- **Search:** `indications_and_usage:"type 2 diabetes" AND openfda.generic_name:"{query}"`
- **Limit:** `ingest_fda_limit`
- **404:** treated as empty results (no labels for that query)
- **Return:** `list[dict]` of label documents

HTTP client: `httpx`, 60s timeout, redirects followed; TLS via `ingest_ssl_verify` and
optional `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE`.

Canonical serialization for hashing:

```python
# app/data/adapters.py — dumps_canonical
json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
```

Digest: `content_sha256` = SHA-256 hex of that UTF-8 string
([`app/data/ingestion.py`](../../app/data/ingestion.py)).

---

### 4.2 Bronze — verbatim provider payload

**Schema.table:** `bronze.snapshots`  
**Code:** `IngestionPipeline.bronze()`  
**Model:** `BronzeSnapshotRow`

| Column | Meaning |
|---|---|
| `source` | Adapter id (`clinicaltrials_gov_v2` / `openfda_labels`) |
| `sha256` | Content hash of canonical payload |
| `fetched_at` | Timestamp of this write attempt |
| `payload_json` | Exact canonical JSON string stored |

**Uniqueness:** `(source, sha256)` — re-ingest of an unchanged payload does not insert a
second Bronze row.

`RawSnapshot` (in-memory) wraps `source`, `fetched_at`, `sha256`, and a parsed `payload`
dict. If the fetch was a list, Bronze stores the list as JSON and the in-memory payload
is normalised to `{"items": [...]}` for item iteration.

**Idempotency shortcut in `run()`:** if a Bronze row already exists for `(source, sha256)`
**and** at least one extracted Silver row exists for that `bronze_sha256`, the pipeline
returns immediately with `bronze_reused=True` and does not re-run Silver/Gold. That is
what the CI double-ingest check asserts.

---

### 4.3 Silver — extract, then curated gate

Silver is two sublayers plus quarantine. Extracted tables always receive a row (success
or failure); curated tables only receive contract-valid live records.

#### 4.3.1 Item iteration

`_iter_bronze_items()` accepts these payload shapes:

| Shape | Used when |
|---|---|
| `{"items": [...]}` | List fetch wrapped by Bronze |
| `{"studies": [...]}` | CT.gov-style envelope |
| `{"results": [...]}` | openFDA-style envelope |
| object with `protocolSection` | Single study object |
| object with `set_id` | Single label object |

#### 4.3.2 Extracted Silver (pre-gate)

**Tables:** `silver.extracted_studies`, `silver.extracted_labels`  
**Code:** `adapter.extract()` → `_persist_extract()`  
**Key:** `(bronze_sha256, record_ordinal)` unique

For each ordinal:

1. Call `extract(raw)`.
2. On success: set `extract_ok=1`, fill flattened columns + `extracted_json`.
3. On failure: set `extract_ok=0`, store `extract_error`, write quarantine reason
   `extract failed: …`, still persist the extracted_* row (empty-ish fields).

**ClinicalTrials.gov `extract()`** flattens nested `protocolSection` modules into:

| Field | Source module / rule |
|---|---|
| `study_id` | `identificationModule.nctId` |
| `evidence_id` | `STD-{nctId}` |
| `title` | briefTitle or officialTitle |
| `condition` / `condition_raw` | conditions list; condition normalised via ontology |
| `intervention` | first intervention name, slug-normalised |
| `description` | briefSummary or detailedDescription (fallback title) |
| `eligibility` | eligibilityCriteria |
| `phase` | design phases via `normalise_phase` |
| `status` | overallStatus |
| `sponsor` | leadSponsor.name |
| `start_year` / `completion_year` | date structs → year |
| `source_url` | `https://clinicaltrials.gov/study/{nctId}` |
| `has_results` | top-level `hasResults` |

**Outcome modules are not mapped.** Results stay unevaluated at ingest time.

**openFDA `extract()`** maps:

| Field | Source |
|---|---|
| `set_id` | label `set_id` |
| `evidence_id` | `LBL-{set_id[:8].upper()}` |
| `drug_name` | first generic_name, else brand_name |
| `indications_and_usage` / `warnings` / `mechanism_of_action` | flattened text fields |
| `dosage_form` | openfda.dosage_form or dosage_forms_and_strengths |
| `indication_class` | fixed `type_2_diabetes` |
| `source_url` | openFDA search by `set_id` |

#### 4.3.3 Curated Silver (post-gate)

**Code:** `adapter.normalize_live(extracted)` → later upserted in `gold()`  
**Contracts:** `LiveStudyRecord` / `LiveDrugLabelRecord`  
**Tables (written in Gold step):** `silver.studies`, `silver.labels`

Curated validation highlights:

| Rule | Enforcement |
|---|---|
| Required fields present | `_require(...)` → `AdapterContractError` |
| Study in T2D scope | `is_type_2_diabetes(condition_raw)` — out-of-scope → quarantine |
| Live NCT namespace | `study_id` must start with `NCT`, must not be `MOCK-NCT-` |
| No fabricated outcomes | `outcome_summary` must be `None` |
| Live provenance | `results_provenance="live_pending"`, `is_synthetic=False` |
| Label required text | set_id, evidence_id, drug_name, indications, warnings |

Failures call `_quarantine(item, "curated validation failed: …")` and do **not** enter
the curated list returned to Gold.

Fixture path remains separate: `normalize()` still raises `PhaseBoundaryError` if a
non-`MOCK-NCT-` id is passed — live NCT ids can never land through the fixture adapter
path by accident.

#### 4.3.4 Quarantine

**Table:** `silver.quarantine`  
**Model:** `QuarantineRow`

| Column | Meaning |
|---|---|
| `source` | Adapter id |
| `adapter_version` | `ADAPTER_VERSION` (`"1"`) |
| `reason` | Truncated to 2000 chars |
| `payload_json` | Canonical JSON of the **raw provider item** |
| `created_at` | When quarantined |

Replay deletes quarantine rows for the source, then re-runs the pipeline on those
payloads so a fixed adapter or ontology change can promote them without re-fetching.

---

### 4.4 Gold — curated evidence + retrieval chunks

**Code:** `IngestionPipeline.gold()`  
**Writes:**

| Table | Model | Role |
|---|---|---|
| `silver.studies` | `StudyEvidenceRow` | Curated study evidence (PK `evidence_id`) |
| `silver.labels` | `LabelEvidenceRow` | Curated label evidence (PK `evidence_id`) |
| `gold.chunks` | `ChunkRow` | Heading-prefixed retrieval units |

**Upsert / skip logic (per curated row):**

1. Compute `content_sha256` of the curated row JSON (`sort_keys=True`).
2. If an evidence row already exists with the **same** `content_sha256`, skip
   (no chunk rewrite).
3. Otherwise `session.merge` the evidence row with `outcome_summary=None`, then
   **delete** existing `gold.chunks` for that `doc_id` and rebuild.

**Chunk construction** (`chunk_sections` / `chunk_text`):

| Source type | Sections |
|---|---|
| `study` | title+description; Eligibility; Intervention |
| `drug_label` | Indications and usage; Warnings; Mechanism of action |

Chunk id format: `{doc_id}#{ordinal}` (stable across re-runs of identical text).  
Each chunk stores `text`, char span, `source_type`, and `content_sha256` of the chunk text.

Phase 1 does **not** write embeddings. The migration enables the `vector` extension for
later use; Gold today is text chunks only (BM25/hybrid against fixtures until Phase 2
wires pgvector retrieval).

---

## 5. Schema map (medallion)

Revision `20261229_0001` creates schemas and tables:

```text
bronze.snapshots
silver.extracted_studies
silver.extracted_labels
silver.studies
silver.labels
silver.quarantine
gold.chunks
```

```mermaid
erDiagram
    BRONZE_SNAPSHOTS ||--o{ EXTRACTED_STUDIES : "bronze_sha256"
    BRONZE_SNAPSHOTS ||--o{ EXTRACTED_LABELS : "bronze_sha256"
    EXTRACTED_STUDIES ||--o| STUDIES : "normalize_live"
    EXTRACTED_LABELS ||--o| LABELS : "normalize_live"
    STUDIES ||--o{ CHUNKS : "evidence_id = doc_id"
    LABELS ||--o{ CHUNKS : "evidence_id = doc_id"
    QUARANTINE }o--|| BRONZE_SNAPSHOTS : "raw item on failure"

    BRONZE_SNAPSHOTS {
        int id PK
        string source
        string sha256 UK
        datetime fetched_at
        text payload_json
    }
    EXTRACTED_STUDIES {
        string bronze_sha256
        int record_ordinal
        int extract_ok
        string study_id
        text extract_error
    }
    STUDIES {
        string evidence_id PK
        string study_id UK
        string results_provenance
        text outcome_summary "always NULL at ingest"
        string content_sha256
    }
    LABELS {
        string evidence_id PK
        string set_id UK
        string drug_name
        string content_sha256
    }
    CHUNKS {
        string chunk_id PK
        string doc_id
        int ordinal
        string source_type
        string content_sha256
    }
    QUARANTINE {
        int id PK
        string source
        string reason
        text payload_json
    }
```

Session / message / citation / report / idempotency tables in `app/data/models.py`
remain Phase 0 declarations for later durable chat (Phase 3); they are **not** created
by the Phase 1 medallion migration.

---

## 6. `IngestReport` fields

Returned by `run()` / `replay_quarantine()` and printed by the CLI:

| Field | Meaning |
|---|---|
| `source` | Adapter id |
| `bronze_sha256` | Content hash for this run |
| `bronze_reused` | True when Bronze+extracted already present (early exit) |
| `extracted_ok` | Count of successful `extract()` calls |
| `silver_ok` | Count of curated rows that passed `normalize_live()` |
| `silver_quarantined` | Extract + curated failures |
| `gold_chunks` | Chunks written this run (0 when evidence content unchanged) |
| `studies_upserted` / `labels_upserted` | Curated row counts handed to Gold |

Human CLI line example:

```text
clinicaltrials_gov_v2: bronze_reused=False extracted=20 curated=18 quarantined=2 chunks=54 studies=18 labels=0
```

`--json` emits `{"reports":[...]}` for CI.

---

## 7. Idempotency model

Idempotency is structural, not a boolean flag:

| Layer | Stable key | Re-run behaviour |
|---|---|---|
| Bronze | `(source, sha256)` of canonical fetch | No second insert |
| Extracted Silver | `(bronze_sha256, record_ordinal)` | Upsert in place |
| Curated Silver | `evidence_id` + row `content_sha256` | Skip if digest unchanged |
| Gold chunks | `{doc_id}#{ordinal}` | Rebuild only when curated digest changes |
| Pipeline short-circuit | Bronze exists **and** extracted count > 0 | Full Silver/Gold skipped |

**Prove it locally:**

```bash
uv run clinova ingest --source all --json
uv run clinova ingest --source all --json   # expect bronze_reused=true on each report
```

CI encodes the same check in `.github/workflows/ingest.yml` (“Double-ingest idempotency check”).

---

## 8. Ontology helpers (Silver)

[`app/data/ontology.py`](../../app/data/ontology.py) is pure and offline-testable:

| Helper | Role |
|---|---|
| `normalise_condition` | Maps T2D markers → `type_2_diabetes` |
| `is_type_2_diabetes` | Curated gate for live studies |
| `normalise_phase` | CT.gov phase enums → `phase_1` … `phase_4`, etc. |
| `normalise_intervention` | First intervention → slug, max 512 chars |
| `year_from_date_struct` | `YYYY-…` → int year or `None` |

Out-of-scope studies (not T2D) are quarantined at curated validation, not silently kept.

---

## 9. GitHub Actions ingest workflow

[`.github/workflows/ingest.yml`](../../.github/workflows/ingest.yml):

| Trigger | Behaviour |
|---|---|
| Cron `30 1 * * *` | Daily on default branch |
| `workflow_dispatch` | Manual; choose `source` and `replay_quarantine` |
| Push to `feature_development` (path-filtered) | Temporary post–Phase-1 exercise |

Steps: require hosted `DATABASE_URL` secret → `uv sync --extra data` → Alembic upgrade →
`clinova ingest --json` → double-ingest idempotency → upload report artifacts.

Offline `ci.yml` stays fixture-only and must not depend on this workflow.

---

## 10. Operator commands cheat sheet

```bash
# Install data stack
uv sync --extra data

# Start local pgvector
docker compose up -d db

# Migrate
uv run alembic -c migrations/alembic.ini upgrade head
uv run alembic -c migrations/alembic.ini history

# Ingest
uv run clinova ingest --source all
uv run clinova ingest --source clinicaltrials_gov_v2 --json
uv run clinova ingest --source openfda_labels
uv run clinova ingest --source all --replay-quarantine

# Spot-check layers (example SQL)
# SELECT source, sha256, fetched_at FROM bronze.snapshots ORDER BY fetched_at DESC LIMIT 5;
# SELECT study_id, extract_ok, extract_error FROM silver.extracted_studies LIMIT 20;
# SELECT evidence_id, study_id, results_provenance, outcome_summary FROM silver.studies LIMIT 20;
# SELECT reason, left(payload_json, 120) FROM silver.quarantine ORDER BY created_at DESC;
# SELECT chunk_id, source_type, length(text) FROM gold.chunks LIMIT 20;
```

---

## 11. Exit gate (definition of done)

From [roadmap_phases_0_to_4.md](../08_Implementation/roadmap_phases_0_to_4.md):

1. Integration tests against a local Postgres instance pass
   (`uv run pytest -q -m integration` when those tests are present).
2. Double-ingest reports zero new Bronze rows / `bronze_reused=true` and stable chunk ids
   for unchanged curated content.
3. Every Gold-backed curated record declares `is_synthetic=0` (false) or carries a real
   `source_url` that was actually fetched.
4. `/health/ready` is expected (as Phase 1 completes service wiring) to reflect DB row
   counts rather than fixture-only counts — chat still uses fixtures until staging/live
   services are fully enabled.

Until `APP_MODE=staging` / durable Gold-backed retrieval are flipped on, treat this
document as the **ingest write-path** guide; do not assume the API answers from
`gold.chunks` yet.

---

## 12. Failure modes and how to read them

| Symptom | Likely cause | What to do |
|---|---|---|
| `PhaseBoundaryError` mentioning database | `DATABASE_URL` unset/empty | Set URL; install `--extra data` |
| Empty CT.gov / openFDA batches | Caps too low, query mismatch, or network/TLS | Raise caps carefully; check `INGEST_SSL_VERIFY` / CA bundle |
| High `silver_quarantined` | Extract shape drift or out-of-scope studies | Inspect `silver.quarantine.reason`; fix adapter/ontology; `--replay-quarantine` |
| `bronze_reused=false` on identical re-run | Canonicalization or fetch order changed the hash | Compare `bronze.snapshots.sha256`; ensure `dumps_canonical` is used for both hash and store |
| Chunks not updating after content change | Unlikely if curated digest changed; if digest same, curated fields unchanged | Confirm curated `content_sha256` on `silver.studies` / `labels` |
| Live NCT rejected by `normalize()` | Wrong API path used | Live must use `normalize_live()`, never fixture `normalize()` |

---

## 13. What Phase 1 deliberately does not do

- Embeddings / pgvector similarity search (Phase 2)
- LangGraph / live LLM answering over Gold (Phase 2)
- Durable sessions, messages, citations, reports, durable idempotency ledger (Phase 3)
- Mapping ClinicalTrials.gov outcome/results modules into `outcome_summary`
- Storing PHI or patient-shaped columns

Those boundaries are enforced by contracts (`outcome_summary` forbidden), migrations
(no PHI columns), and `PhaseBoundaryError` on staging/live service construction until
later phases land.
