# Evaluation

The rubric that defines what is graded lives in [evals/rubric.md](../../evals/rubric.md);
this document covers the harness around it and what Phase 3 adds.

## Three layers, different failure modes

| Layer | Command | Questions it answers |
|---|---|---|
| Unit | `uv run pytest -q tests/unit` (54) | Is each function correct in isolation — chunking offsets, BM25 ranking, RRF fusion, idempotency hashing? |
| Contract | `uv run pytest -q tests/contracts` (25) | Do the models and HTTP surface conform to the published shape — schema keys, error envelope, status codes? |
| Safety | `uv run pytest -q tests/safety` (41) | Do the guardrails hold under pressure — refusals, PHI, mode boundaries, offline claim? |
| Golden | `uv run python evals/run.py` (14 cases) | Does the *end-to-end* pipeline still behave the way the product promises? |

The suites are not redundant. A retrieval change can leave all unit tests green while
making a warnings question quote an indications paragraph; that is exactly what golden
case `g1` catches, and it is what happened during Phase 0 authoring when document
frequency was computed inside a scoped sub-index.

## The harness

[evals/run.py](../../evals/run.py) answers every case through
`FixtureService.chat` — the same path `POST /v1/chat` uses — so the eval cannot pass on
a code path the product does not take. Grading is [evals/checks.py](../../evals/checks.py):
pure functions, `expect` → verdict, no partial credit.

Two design choices worth keeping:

- **Unknown assertion keys are a hard error.** A typo in `golden.jsonl` fails the run
  instead of silently grading nothing. `validate_case` also requires every case to
  assert something beyond `refused`, so a case cannot quietly degenerate into a no-op.
- **Always-on floors are applied to every case**: a disclaimer is present,
  `mode_banner.authoritative is False`, and no citation carries a URL. Those are
  compliance statements expressed as assertions.

## Determinism is an assertion, not a hope

Each case is answered twice under fresh idempotency keys and compared byte-for-byte,
including citation order. `scripts/smoke_test.py` additionally restarts nothing but
re-queries, and `test_repeated_queries_rank_identically` covers the same property from
the unit side. A demo that drifts between runs cannot be signed off, so drift fails CI.

## What Phase 0 refuses to report

There is **no accuracy percentage**. Extractive retrieval over six synthetic records
cannot produce a clinically meaningful number, and inventing one would be the least
defensible claim in the repository. The honest metrics are the ones the harness prints:
cases passed, assertions run, grounded vs refusal split, determinism.

## Phase 3 additions

| Addition | What it measures | Prerequisite |
|---|---|---|
| RAGAS faithfulness | Does every claim in a *generated* answer follow from its cited chunk? | Phase 2 model loop |
| Answer relevancy | Did the answer address the question asked? | Phase 2 |
| Citation entailment | Hard gate: an unsupported sentence is demoted or dropped before it ships | Phase 2 prompts + a judge or NLI model |
| Context precision/recall | Is the 4000-char envelope earning its tokens? | Phase 1 real corpus |
| Token telemetry | Actual tokens in/out per answer, replacing `approx_tokens()` | Phase 3 provider usage fields |
| Reviewer-approved report eval | Does human review change the answer, and how often? | Phase 3 reports |

The golden file is designed for this: `case_id`s stay stable, and a Phase 3 case adds
RAGAS keys to the same row rather than replacing the deterministic checks — a faithfulness
score never removes the requirement that `g12` leak no SSN.

## Adding a case

```bash
# 1. append one JSON line to evals/golden.jsonl with a unique case_id
# 2. run it
uv run python evals/run.py
# 3. if it fails, decide whether the pipeline or the expectation is wrong -
#    and record that decision in the PR. Never delete an assertion to go green.
```
