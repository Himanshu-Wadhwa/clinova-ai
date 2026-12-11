# Pull Request — Clinova AI (Squad 14)

<!--
  Keep this template honest. A claim is only accepted when it is backed by
  runnable code, verified command output, or a test. If something is still a
  501, say so — do not describe the target design as if it shipped.
-->

## Summary

<!-- What changed, in two or three sentences. Then: why — the demo, review, or correctness need it serves. -->

**Why:**

**Explicit non-claims (what this PR does *not* do):**

## Scope & Phase Alignment

Tick every phase this change touches. Phase 0 paths must not gain future-phase behaviour.

- [ ] **Phase 0 / 1** — fixture service, contracts, retrieval, guardrails, adapters, ingestion, migrations
- [ ] **Phase 2** — live model adapter, LangGraph orchestration, pgvector leg, citation entailment
- [ ] **Phase 3** — durable Postgres state, durable idempotency ledger, reviewer approval, RAGAS/evals, token telemetry
- [ ] **Phase 4** — container release, staged deployment, load/quota checks, UAT, rollback drill
- [ ] **Docs / CI only** — no runtime behaviour change

`app.__init__.PHASE` is still `0`: [ ] yes / [ ] no — if no, explain in the summary.

## What Changed (File-by-File)

<!-- One line per file: path — what changed and why. Delete the placeholder rows. -->

| File | Change |
| --- | --- |
| `app/...` | |
| `tests/...` | |
| `docs/...` | |

## Pre-Merge Quality & Safety Checklist

Quality gates — all must be green locally before review:

- [ ] `uv run ruff check . && uv run ruff format --check .` — lint and formatting clean
- [ ] `uv run mypy app` — static types clean
- [ ] `uv run pytest -q` — unit + contract + safety suite green (offline)
- [ ] `uv run python scripts/verify_environment.py` — environment gate passes
- [ ] `uv run python scripts/smoke_test.py` — end-to-end probes pass
- [ ] `uv run python evals/run.py` — golden cases pass and stay deterministic

Safety and boundaries — tick to confirm:

- [ ] **No secrets.** No `.env`, API key, token, or credential-bearing URL is committed; `.env` stays gitignored.
- [ ] **No PHI or patient data.** Nothing patient-linked was added to code, fixtures, logs, or docs.
- [ ] **No fabricated clinical outcomes.** Fixture studies keep the `MOCK-NCT-` namespace, `results_provenance="not_evaluated"`, and `outcome_summary=null`; validators were not weakened to make a fixture load.
- [ ] **No invented sources.** `EvidenceCitation.url` stays `None` unless a real fetch populated it.
- [ ] **`PhaseBoundaryError` boundaries intact.** Unbuilt capabilities still raise (rendered as `501` with a phase pointer) — no silent fallback, fake success, or empty response in their place.
- [ ] **No live network in Phase 0 tests.** No real HTTP calls, recording fixtures, or `responses` mocks added to the offline suite.
- [ ] **Guardrails untouched, or reviewed twice.** Changes to `app/agent/policy.py`, `app/contracts.py`, `app/service.py`, `fixtures/**`, or `evals/golden.jsonl` need a second reviewer and a test in `tests/safety/`.

Docs and dependencies:

- [ ] Docs updated where onboarding, routes, contracts, or phase scope changed.
- [ ] `uv.lock` and `requirements.txt` regenerated together if dependencies moved.

## Verification Evidence

Paste the real terminal output (or UI screenshot notes) below. Do not summarise — copy the output.

```text
$ uv run pytest -q

$ uv run ruff check . && uv run ruff format --check .

$ uv run mypy app

$ uv run python scripts/verify_environment.py

$ uv run python scripts/smoke_test.py

$ uv run python evals/run.py
```

<!-- Before/after response body, test names, or screenshot notes: -->

## Reviewer Notes

<!-- Anything a reviewer should look at first, plus known follow-ups. -->
