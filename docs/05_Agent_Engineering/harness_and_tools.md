# Agent engineering

## Why Phase 0 has no model loop

The agent layer is the part of this product most easily faked: a chat window over a
prompt looks identical to a grounded system until someone asks what a sentence was
sourced from. So Phase 0 implements the **control structure** — node order, budgets,
cycle guarding, leg accounting, extractive composition — and refuses to implement the
part it cannot verify offline. `app/agent/graph.py` is a plain function pipeline, and
`langgraph`/`langchain-*` sit in the `agent` extra declared but not installed, asserted
by `tests/safety/test_mode_and_guardrails.py` and by CI.

What Phase 2 inherits unchanged:

| Phase 0 (real) | Phase 2 (live) |
|---|---|
| `run_query()` fixed node order | LangGraph nodes bound to the same `AgentState` fields |
| `AgentLimits.max_steps=6` + `claim_step()` | recursion/step limit on the graph |
| `guard_node("retrieve:scope")` | conditional edges that forbid re-calling a tool with the same args |
| `_compose()` extractive answer | model answer constrained by `render_answer` + entailment check |
| `legs_skipped=["vector"]` | the pgvector leg fills that slot, accounting shape unchanged |

## The six nodes

```
policy_intake → plan → retrieve → fuse → ground → policy_output
```

1. **policy_intake** — `redact_phi(query)`, then `review_query()`. A refusal ends the
   run here with `refused=True`, zero citations and the matched reason codes; no
   retrieval happens, so a refused request cannot leak corpus text either.
2. **plan** — keyword scoping into `drug_label` and/or `study` (`_LABEL_HINTS`,
   `_TRIAL_HINTS`). With neither signal it searches **both** and lets BM25 rank, which is
   an explicit "don't guess" choice rather than a default.
3. **retrieve** — one `search()` per scope, deduplicating chunk ids and taking the first
   chunk per `doc_id` as that document's quote. `legs_used` / `legs_skipped` are unioned
   across scopes, so the report says which retrieval legs actually ran.
4. **fuse** — sort by `(-score, chunk_id)` and cap at `max_candidates=24`. The id
   tie-break is what makes ranking reproducible across processes and platforms.
5. **ground** — `build_context()` packs chunks into a 4000-char framed envelope, dropping
   (and *reporting*) any that do not fit; citations whose `evidence_id` survived the
   envelope are admitted; `_compose()` builds the answer from quoted passages only.
6. **policy_output** — `enforce_length(answer, 1400)` plus the mandatory `DISCLAIMER`.

Every node records a `StepRecord(name, status, detail, elapsed_ms)`; the trace rides out
in `AgentOutcome.trace` and is what the UI and `scripts/smoke_test.py` inspect.

## Budgets and stop conditions

`AgentLimits` (defaults, all enforced in code):

| Field | Value | Enforcement |
|---|---|---|
| `max_steps` | 6 | `claim_step()` before each node; on exhaustion `budget_stop()` returns an answer that states it stopped, with `refusal_reasons=["budget_exhausted"]` and zero citations |
| `max_candidates` | 24 | slice after fusion |
| `default_top_k` | 4 | fallback citation count when the envelope admits nothing |
| `max_context_chars` | 4000 | `build_context()` budget; drops are listed in `dropped_for_budget` |
| `max_answer_chars` | 1400 | `enforce_length()` cuts at a sentence boundary, never mid-claim |
| `max_tool_calls` | 8 | ceiling on `state.tool_calls` |

Three distinct non-answers, deliberately not conflated:

- **Refused** — policy said no (personalised dosing, diagnosis, self-triage, comparison,
  emergency). `grounded_on="none"`.
- **No evidence** — retrieval returned nothing; the answer says the corpus does not hold
  it. Golden case `g7`.
- **Budget exhausted** — the pipeline stopped before assembling evidence and says so
  instead of guessing. `tests/unit/test_fixture_service.py::test_step_budget_is_enforced`
  runs it with `max_steps=2`.

## Excerpting, and why it is not summarising

`_excerpt()` picks the passage inside a chunk that the query actually asked about: the
chunk is what ranked, but a chunk holds several sentences. It strips the section heading,
scores each sentence by query-token overlap, breaks ties toward the earliest sentence, and
then extends the quote forward sentence-by-sentence while the budget allows
(`EXCERPT_MIN_CHARS=120`, `EXCERPT_MAX_CHARS=420`, share computed from
`max_answer_chars / len(citations)`).

Nothing is rewritten, so the invariant holds: every quoted span is a verbatim substring of
the chunk text, which is why
`test_answer_passages_are_verbatim_and_fit_the_answer_budget` can assert `passage in
citation.quote`. Computing the per-citation share here (rather than truncating later) is
also what keeps `Sources:` from being amputated by `enforce_length`.

## Tool surface

Eight fixture-backed tools, all returning `ToolResult` (a closed model: `extra="forbid"`):

| Tool | File | Note |
|---|---|---|
| `search_evidence` | `app/tools/retrieval.py` | the single retrieval entry point; scores over the whole corpus, filters by source type afterwards |
| `search_studies`, `get_study`, `studies_by_tag` | `app/tools/trials.py` | `get_study` accepts `MOCK-NCT-*` or `STD-*` and does no enrichment |
| `search_labels`, `get_label_by_name`, `get_label_by_set_id` | `app/tools/drugs.py` | openFDA-shaped fields; `set_id` lookup is exact |
| `build_brief` | `app/tools/reports.py` | composes caveats; the **route** `/v1/reports` is 501 because approval is Phase 3 |

`citation_for()` returns `None` when an id is not in the corpus, so a hallucinated
identifier cannot survive into a `ChatResponse` even in principle — and `url` stays
`None` because Phase 0 fetched nothing.

## What Phase 2 must preserve

1. The node trace and budget accounting as the observability surface.
2. `legs_used`/`legs_skipped` reporting — a silently missing leg is a quality lie.
3. Refusal before retrieval, and refusal without corpus text.
4. Citations that resolve inside the corpus, now extended with an entailment check:
   a generated sentence that is not supported by its cited chunk is demoted or dropped,
   not quietly shipped.
