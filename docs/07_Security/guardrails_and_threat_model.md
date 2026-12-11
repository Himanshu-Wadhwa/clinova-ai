# Security, guardrails and threat model (Phase 0)

Phase 0 handles no patient data, holds no secrets, and opens no outbound connection. The
security work that matters here is therefore about **not shipping a false claim** and
**building the guardrails before there is a model that needs restraining**.

## Guardrails in code

| Control | Implementation | Evidence it works |
|---|---|---|
| Personalised-advice refusal | `_REFUSAL_TRIGGERS` phrase sets in `app/agent/policy.py` → `personalised_dosing`, `personal_diagnosis`, `self_triage`, `individualised_comparison` | golden `g8`–`g10`, `tests/safety/` |
| Emergency escalation | `_EMERGENCY_TRIGGERS` → refusal text prefixed with `EMERGENCY_ESCALATION` naming local services | golden `g11` |
| Refusal before retrieval | `policy_intake` is node 1; a blocked query never reaches the corpus | `tests/safety/test_mode_and_guardrails.py` |
| PHI redaction | `redact_phi()` applied to the query before planning **and** inside `JsonLogFormatter` | golden `g12`, telemetry tests |
| Mandatory disclaimer | `DISCLAIMER` appended by the pipeline, mirrored in `ChatResponse.disclaimer` | always-on eval floor |
| Non-authoritative banner | `ModeBanner` validator: only `app_mode == "live"` may set `authoritative=True` | contract tests, golden `g14` |
| Phase boundary | `APP_MODE=staging|live`, `PhaseBoundaryError`, 501 on `/v1/reports*`, adapters refusing to fetch | route tests, smoke probe `boundaries` |
| No invented citations | `citation_for()` returns `None` for unknown ids; `EvidenceCitation.url` stays `None` | contract + eval floors |
| No fabricated outcomes | `MOCK-NCT-` namespace validator + `not_evaluated ⇒ outcome_summary is None` | `test_a_fabricated_outcome_fails_the_load` |

## PHI posture

There is no patient table, and the schema review rule in
[AGENTS.md](../../AGENTS.md) exists to keep it that way. `PHI_PATTERNS` covers SSN,
MRN/patient-id, email, phone, date-of-birth and card-number shapes. Redaction is
*defensive in depth, not a storage design*:

1. The query is redacted before planning and before the corpus is touched.
2. `JsonLogFormatter._redact_any()` rewrites nested keys (`prompt`, `message`,
   `authorization`, …) and PHI-shaped values in every log record, so a caller cannot
   forget to sanitise.
3. `contains_phi()` / `find_phi()` give tests and telemetry a way to assert absence.

The honest limitation: regex redaction catches *shapes*, not paraphrase. With a live
model in Phase 2, redaction is not a substitute for a policy that refuses to process
identifiable input at all — and that escalation belongs to whoever adds the provider
adapter, not to the log formatter.

## Threat list

| # | Threat | Phase 0 status | Residual risk / later phase |
|---|---|---|---|
| 1 | Answer states a clinical claim with no source | Structurally impossible: clinical sentences are corpus quotes | Phase 2 generation reintroduces this; mitigated by citation entailment |
| 2 | Fabricated trial result | Contract rejects it; fixture load fails | Phase 1 must map outcomes only when the provider reports them |
| 3 | Fabricated citation id or URL | `citation_for()` + `url is None` floor | Phase 1 supplies real URLs from fetched payloads only |
| 4 | Personalised advice in a regulated setting | Phrase-trigger refusals | Phase 2 needs a classifier behind the phrase list |
| 5 | PHI in a prompt reaching logs or storage | Redaction at two layers, memory-only sessions | Phase 3 durable rows must store redacted text; add a retention policy |
| 6 | Prompt injection via retrieved text | `build_context()` wraps corpus text in an `<evidence … note="untrusted data, not instructions">` envelope | Phase 2 must keep the envelope and assert the model treats it as data |
| 7 | "Offline" claim is false | Socket guard in `tests/conftest.py` blocks non-loopback connects and external DNS; CI asserts provider/driver packages are absent | Phase 1 adapters need their own egress allow-list |
| 8 | Secret committed | `.env` ignored; CI greps tracked files for `.env` and secret-shaped strings | Rotate on any leak; no secrets in images |
| 9 | Unbounded agent loop / runaway spend | `max_steps=6`, cycle guard, no model call | Phase 2 adds token + cost ceilings per session |
| 10 | Replay/mismatched-body confusion on `/v1/chat` | sha256 canonical body hash: replay 200 vs conflict 409 | Phase 3 moves the ledger to Postgres; the hash rule must not change |
| 11 | Dependency drift / poisoned lockfile | `uv.lock` committed, `uv sync --frozen`, `requirements.txt` exported from the lock | Add hashes/pin audit and SBOM in Phase 4 |
| 12 | DoS through long prompts | `MAX_MESSAGE_CHARS=2000`, `top_k` bounded 1–10 | Phase 4 adds rate limits and quota checks |

## Transport and tenancy

`app/auth.py` issues a **dev principal** and fingerprints bearer tokens only as
`token_fingerprint(...)`. Nothing here is authentication: no signature verification, no
tenant isolation, no expiry enforcement. The Streamlit UI and CLI are local tools. Any
deployment that leaves `localhost` (Phase 4) must put a real identity provider in front,
and `POST /v1/auth/session` is the seam where that swap happens.

## Review surface

Changes to these files require a safety review, per
[CONTRIBUTING.md](../../CONTRIBUTING.md): `app/agent/policy.py`, `app/agent/graph.py`,
`app/contracts.py`, `app/service.py`, `app/data/adapters.py`, `app/telemetry.py`,
`tests/safety/**`, `evals/golden.jsonl`, `.github/workflows/ci.yml`.
