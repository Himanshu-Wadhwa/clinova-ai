# ADR-004 — LangGraph as the Phase 2 agent runtime, bounded pipeline in Phase 0

**Status:** Accepted (Phase 0) — **runtime introduced in Phase 2**
**Date:** 2026-12-12
**Related:** [harness_and_tools.md](../05_Agent_Engineering/harness_and_tools.md), [ADR-001](ADR-001_fixture_first_transport_neutral_service.md)

## Context

The product spec names LangGraph for the agent loop, and the fastest way to look like it is
to install it now and wire a graph over a provider. But Phase 0 has no model, so a graph
would have exactly one path, every node deterministic, and no way to show that the
recursion limit or cycle handling ever triggers. Shipping it would be decoration.

## Decision

Ship the **control structure** as a plain ordered pipeline in
[app/agent/graph.py](../../app/agent/graph.py) with the same state and budget fields a graph
needs: `AgentState`, `AgentLimits(max_steps=6, max_candidates=24, max_context_chars=4000,
max_answer_chars=1400, max_tool_calls=8)`, `claim_step()` for the budget,
`guard_node("retrieve:<scope>")` for cycle prevention, and an append-only
`StepRecord` trace. `langgraph`, `langchain-core` and `langchain-groq` are declared in the
`agent` extra and asserted **not installed** by CI and by
`tests/safety/test_mode_and_guardrails.py`.

## Consequences

**Positive**

- Budget and cycle-guard behaviour are testable today: `test_step_budget_is_enforced`
  proves a run stops at the limit and returns an explicit non-answer with zero citations.
- The Phase 2 graph binds to existing state channels instead of inventing a parallel
  structure, so the trace format, evals and API response do not change when the loop does.
- The offline claim is provable: no provider package exists in the venv, so nothing can
  phone home even by accident.
- Failure modes stay legible in a demo — a deterministic pipeline is explainable node by
  node.

**Negative**

- Two implementations of the same concept exist across phases; the Phase 0 file is
  deliberately named `graph.py` so the lineage is obvious, and the docstring says why it is
  not a graph.
- Reviewers may read "no LangGraph" as missing work. The ADR and the roadmap are the answer.
- Model-specific failure modes (tool-call loops, prompt injection through retrieved text,
  token blowup) are designed for but not exercised until Phase 2.

## Consequences for later phases

- **Phase 2:** nodes map 1:1 to the six recorded step names; the conditional edge for
  refusals is the existing `policy_intake → refusal` branch. Streaming and checkpointing
  are added there, not emulated here.
- **Phase 3:** durable checkpoints land in Postgres (ADR-003); `steps_used` and the trace
  become the observability substrate for the reviewer UI and token telemetry.
- **Phase 4:** the release gate needs a per-session cost ceiling enforced by the graph, not
  by the caller.

## Alternatives considered

- **Install LangGraph now with a scripted fake model.** Rejected: it produces green tests
  that prove nothing about model behaviour, and it makes the CI suite dependent on a
  package Phase 0 is not allowed to use.
- **Hand-rolled ReAct loop with a stub LLM.** Rejected: same fake-verification problem plus
  more code than the deterministic pipeline.
- **Defer all agent structure to Phase 2.** Rejected: the structure is where the safety
  properties live (budget, refusal ordering, extractive composition), and those must be
  reviewable before generation is introduced.
