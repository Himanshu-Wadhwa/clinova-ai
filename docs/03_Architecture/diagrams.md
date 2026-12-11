# Diagrams

All diagrams describe Phase 0 as implemented. Nodes that belong to a later phase are
labelled with their phase number and drawn dashed; nothing dashed is reachable from a
Phase 0 request.

## 1. System context

```mermaid
flowchart LR
    U["Clinician / research staff"]
    SRA["Regulatory & medical affairs"]
    subgraph CLINOVA["Clinova AI (Phase 0)"]
        UI["Streamlit UI<br/>app/ui.py"]
        API["FastAPI<br/>app/api.py"]
        SVC["FixtureService<br/>app/service.py"]
        AGENT["Bounded pipeline<br/>app/agent/graph.py"]
        FIX[("Fixture corpus<br/>fixtures/*.json")]
    end
    subgraph DEFERRED["Later phases only"]
        CT["ClinicalTrials.gov v2<br/>Phase 1"]
        FDA["openFDA<br/>Phase 1"]
        PG[("Postgres + pgvector<br/>Phase 1-2")]
        LLM["Groq model<br/>Phase 2"]
    end
    U --> UI
    SRA --> API
    UI --> SVC
    API --> SVC
    SVC --> AGENT
    AGENT --> FIX
    PG -. Phase 1 .-> FIX
    CT -. Phase 1 .-> PG
    FDA -. Phase 1 .-> PG
    LLM -. Phase 2 .-> AGENT
    style CT stroke-dasharray: 5 5
    style FDA stroke-dasharray: 5 5
    style PG stroke-dasharray: 5 5
    style LLM stroke-dasharray: 5 5
```

Phase 0 has **no outbound edge**: the test suite blocks every non-loopback socket, and
`scripts/smoke_test.py` only ever talks to a uvicorn it started itself.

## 2. Phase-0 request flow, including the idempotency branch

```mermaid
sequenceDiagram
    participant C as Client
    participant A as app/api.py
    participant S as FixtureService
    participant G as run_query
    C->>A: POST /v1/chat + Idempotency-Key
    A->>A: ChatRequest validates (<=2000 chars)
    A->>S: chat(session_id, message, top_k, key)
    alt key missing or blank
        S-->>A: MissingIdempotencyKey
        A-->>C: 400 ErrorEnvelope
    else key seen, body hash differs
        S-->>A: IdempotencyConflict
        A-->>C: 409 ErrorEnvelope
    else key seen, body hash matches
        S-->>C: 200 stored answer, replayed=true
    else new key
        S->>G: run_query(corpus, message, top_k)
        G-->>S: AgentOutcome(answer, citations, trace)
        S->>S: ledger[key]=response, usage counters
        S-->>A: ChatResponse(replayed=false)
        A-->>C: 200 + X-Request-Id + X-Clinova-Mode
    end
```

`_hash_request` canonises `(session_id, message, top_k)`, so a retry with the same
intent replays and a different question under the same key is rejected rather than
silently answered twice.

## 3. Retrieval pipeline

```mermaid
flowchart LR
    Q["User query"] --> P["redact_phi"]
    P --> PL["plan: keyword scope<br/>drug_label and/or study"]
    PL --> IDX[("BM25 index<br/>whole corpus")]
    IDX --> BM["bm25 leg"]
    IDX -. "Phase 2" .-> VEC["vector leg<br/>legs_skipped=vector"]
    BM --> RRF["reciprocal rank fusion<br/>k=60"]
    VEC --> RRF
    RRF --> SC["post-filter by source_type"]
    SC --> DK["dedupe chunks,<br/>first chunk per doc_id"]
    DK --> CIT["EvidenceCitation<br/>quote=chunk.text, url=None"]
    CIT --> CTX["build_context<br/>budget 4000 chars"]
    CTX --> EXP["excerpt: best-matching sentence<br/>then forward, <=420 chars"]
    EXP --> ANS["answer + Sources: + disclaimer"]
    style VEC stroke-dasharray: 5 5
```

The ordering of the last two steps matters and is asserted: document frequency is
computed over the **whole** corpus and the source-type filter is applied afterwards.
Scoring inside a 4-chunk scope collapses idf into noise, which is how a "warnings"
question ends up quoting an indications paragraph.

## 4. Agent pipeline and stop conditions

```mermaid
flowchart TD
    A["policy_intake<br/>redact + review_query"] -->|blocked| R["refusal outcome<br/>refused=true, reasons"]
    A -->|ok| B["plan<br/>scopes"]
    B --> C["retrieve<br/>one search per scope"]
    C --> D["fuse<br/>rank, cap max_candidates=24"]
    D --> E["ground<br/>context 4000, citations, compose"]
    E --> F["policy_output<br/>enforce_length 1400 + DISCLAIMER"]
    F --> Z["AgentOutcome"]
    R --> Z
    B -.->|budget spent| X["budget_stop<br/>no answer, states the gap"]
    C -.-> X
    D -.-> X
    E -.-> X
    X --> Z
```

Every edge into a node consumes one of `max_steps=6`; `claim_step()` returns false when
the budget is spent and the run ends as `budget_exhausted` with zero citations.
`guard_node("retrieve:<scope>")` is the cycle guard: the same scope is never searched
twice in one run.

## 5. Session and ledger lifetime

```mermaid
stateDiagram-v2
    [*] --> Created: POST /v1/sessions (201)
    Created --> Answered: POST /v1/chat
    Answered --> Answered: new Idempotency-Key
    Answered --> Replayed: same key + same body
    Replayed --> Answered
    Answered --> Conflict: same key + different body (409)
    Conflict --> Answered
    Answered --> [*]: process exit (memory backend)
```

The `memory` backend is honest about itself: sessions and the ledger die with the
process, `stats()` reports `ledger_backend` as in-process, and `app/data/models.py`
carries the `IdempotencyLedgerRow` that Phase 3 replaces it with.

## 6. Deployment topology (defined, never built in Phase 0)

```mermaid
flowchart TD
    subgraph HOST["Developer laptop"]
        direction LR
        ST["streamlit run app/ui.py"] -->|in-process| SVC["FixtureService"]
        UV["uvicorn app.api:app :8000"] --> SVC
        SVC --> FS["fixtures/*.json"]
    end
    subgraph DOCKER["compose.yaml - Phase 1+"]
        DB[("pgvector/pgvector:pg16<br/>host 54328")]
        API["clinova-api<br/>profile: serve"] --> DB
    end
    FS -. "Phase 1 ingestion" .-> DB
    style DOCKER stroke-dasharray: 5 5
    style DB stroke-dasharray: 5 5
```

Phase 0 verification runs `docker compose config --quiet` only; no image is pulled and
no container is started. The `api` service sits behind the `serve` profile so a plain
`docker compose up` cannot produce a container that implies a live data path exists.
