# Data architecture

## Sources

Phase 0 reads exactly one source: `fixtures/` on disk. The two public sources below
are what Phase 1 will ingest; they are named here because the **contracts are already
shaped for them**, which is the whole point of the fixture design.

| Source | Endpoint (Phase 1) | Lands in | Contract already prepared |
|---|---|---|---|
| ClinicalTrials.gov API v2 | `GET https://clinicaltrials.gov/api/v2/studies` | `studies` | `StudyRecord` — `nct_id` → `study_id`, `section.outcome_module` deliberately **not** mapped while results are `not_evaluated` |
| openFDA Drug Label | `GET https://api.fda.gov/drug/label.json` | `labels` | `DrugLabelRecord` — `set_id`, `indications_and_usage`, `warnings`, `mechanism_of_action`, `dosage_form` mirror the openFDA field names 1:1 |

[app/data/adapters.py](../../app/data/adapters.py) already implements the *normalise*
half of both adapters — `_require()` guards the mandatory fields and `normalize()`
returns a typed record — while `fetch()` raises `PhaseBoundaryError(1, ...)`. That
split is deliberate: the schema mapping is reviewable and testable offline today, so
Phase 1 only adds HTTP, paging and rate limits.

## The `studies` / `labels` split

Two record families, one citation type. A study is a registry entry (design,
population, intervention); a label is authoritative product text (indications,
warnings, mechanism). They are indexed together because a real question spans both
("what did the trial of drug X exclude, and what does its label warn about?"), but they
are scoped apart at query time: `SOURCE_TYPES = ("study", "drug_label")` feeds the
`plan` node, and `search(source_types=[...])` filters after scoring.

```mermaid
erDiagram
    STUDY ||--o{ CHUNK : "chunked into"
    LABEL ||--o{ CHUNK : "chunked into"
    CHUNK }o--|| EVIDENCE_CITATION : "quoted by"
    MESSAGE ||--o{ EVIDENCE_CITATION : "cites"
    SESSION ||--o{ MESSAGE : "contains"
    MESSAGE }o--|| IDEMPOTENCY_LEDGER : "replayed from"
    SESSION ||--o{ REPORT : "may produce"

    STUDY {
        string evidence_id "STD-*"
        string study_id "MOCK-NCT-######"
        string title
        string condition
        string intervention
        string phase
        string status
        int start_year
        int completion_year
        string description
        string eligibility
        jsonb tags
        string results_provenance "not_evaluated in Phase 0"
        string outcome_summary "NULL while not_evaluated"
        bool is_synthetic "always true"
    }
    LABEL {
        string evidence_id "LBL-*"
        string set_id "SET-SYN-*"
        string drug_name
        string indication_class
        string indications_and_usage
        string warnings
        string mechanism_of_action
        string dosage_form
        string source "synthetic_openfda_shape"
        bool is_synthetic "always true"
    }
    CHUNK {
        string chunk_id "doc_id#ordinal"
        string doc_id
        int ordinal
        string text "heading-prefixed"
        int char_start
        int char_end
        string source_type
    }
    EVIDENCE_CITATION {
        string evidence_id
        string source_type
        string title
        string locator
        text quote "max 480 chars"
        float score
        string url "NULL until a live adapter supplies it"
    }
    MESSAGE {
        string answer_id
        string session_id
        text prompt
        text reply
        int refused
        int prompt_chars
        int completion_chars
    }
    IDEMPOTENCY_LEDGER {
        string idempotency_key "unique"
        string request_hash "sha256 of canonical body"
        text response_json
        int status_code
    }
    REPORT {
        string report_id
        string status "draft -> reviewed -> approved (Phase 3)"
        jsonb body_json
        string reviewer
        datetime approved_at
    }
```

`CHUNK` is the Phase 0 reality (built in memory from the JSON); `EVIDENCE_CITATION`,
`MESSAGE`, `SESSION`, `REPORT`, `IDEMPOTENCY_LEDGER` are the SQLAlchemy models in
[app/data/models.py](../../app/data/models.py) — declared, imported by nothing in the
request path, and migrated in Phase 1/3.

## Bronze / Silver / Gold

Phase 1 execution (CLI, CI, idempotency, quarantine replay, and layer-by-layer write
behaviour) is documented in
[developer_guide/phase_1_ingestion.md](../developer_guide/phase_1_ingestion.md).

The ingestion ladder Phase 1 runs, expressed with the helpers in code:

| Tier | Schema.table | Contents | Code |
|---|---|---|---|
| Bronze | `bronze.snapshots` | Verbatim provider payload + `fetched_at`, content-hashed | [IngestionPipeline.bronze()](../../app/data/ingestion.py) |
| Silver (extracted) | `silver.extracted_studies`, `silver.extracted_labels` | Flattened fields **before** curated checks | `adapters.extract()` |
| Silver (curated) | `silver.studies`, `silver.labels` | Live contracts after validation | `adapters.normalize_live()` |
| Silver (failures) | `silver.quarantine` | Rejected extracts / curated checks | quarantine path |
| Gold | `gold.chunks` | Heading-prefixed retrieval chunks (+ BM25; pgvector in Phase 2) | `IngestionPipeline.gold()` |

Idempotency is a property of the tier design, not a flag: the Bronze key is the content
hash, the Gold chunk id is `{doc_id}#{ordinal}`, so re-running ingestion over unchanged
input reproduces byte-identical ids. `tests/unit/test_fixture_service.py` asserts chunk
id stability across two loads — that is Phase 1's regression test written in advance.

## Quarantine

A record that fails validation must not be dropped silently, and must not be repaired
by guessing. Phase 0 already encodes the two rules that make quarantine meaningful:

1. **A study id outside `MOCK-NCT-` is only legal once the record is live-sourced.**
   The fixture validator rejects it, so no synthetic record can impersonate a registry id.
2. **`results_provenance="not_evaluated"` forbids `outcome_summary`.** A record that
   carries both is rejected at load time, so a fabricated result cannot enter Gold even
   by hand-editing JSON.

Phase 1 adds the quarantine table (source payload, failure reason, adapter version) and
the CLI flag to replay it; the reason strings come from the same `ValidationError`
messages the fixture loader already produces.

## Provenance in the corpus itself

[fixtures/manifest.json](../../fixtures/manifest.json) is validated by
`FixtureManifest`, whose types make several claims structurally impossible to get wrong:
`corpus_class: Literal["synthetic_curated"]`, `authoritative: Literal[False]`,
`contains_phi: Literal[False]`, `contains_real_trial_outcomes: Literal[False]`. It lists
the evidence ids per file, and `load_fixture_corpus()` fails if the manifest and the
files disagree — so the manifest cannot drift into a lie about its own contents.

## What is never stored

No patient identifiers, no PHI-shaped free text, no credentials. The PHI regexes in
`app/agent/policy.py` exist to *redact on the way past*, not to classify a stored field;
there is no table for it to be stored in, and `GET /health/ready` proves the corpus that
is loaded has no outcome summaries.
