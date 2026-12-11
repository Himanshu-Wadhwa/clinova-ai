# ADR-005 — Extractive, citation-bound answers instead of generated prose

**Status:** Accepted (Phase 0)
**Date:** 2026-12-12
**Related:** [guardrails_and_threat_model.md](../07_Security/guardrails_and_threat_model.md), [golden_set_and_ragas_plan.md](../06_Evaluation/golden_set_and_ragas_plan.md)

## Context

A clinical evidence assistant fails in two different ways: it can be wrong, or it can be
unverifiable. Generated prose is fast to demo and hard to audit; a quote is slower to read
and trivially checkable. For the Phase 0 audience — an FDE review and, eventually, clinical
and regulatory staff — verifiability is the requirement, and fluency is not.

## Decision

Every clinical sentence in an answer is **verbatim corpus text**. `_compose()` builds a
fixed frame (corpus class, `authoritative=false`, the quoted records, the statement that no
outcome results are held, the `Sources:` line) and fills it with `_excerpt()` output, which
copies a contiguous span of sentences out of the cited chunk. `enforce_length()` trims at a
sentence boundary and `DISCLAIMER` is appended unconditionally.

The invariant is asserted, not described:
`tests/unit/test_fixture_service.py::test_answer_passages_are_verbatim_and_fit_the_answer_budget`
checks that each rendered passage is a substring of the stored quote, and `evals/checks.py`
applies always-on floors (disclaimer present, banner non-authoritative, no citation URL).

## Consequences

**Positive**

- Hallucination of a *finding* is structurally impossible in Phase 0: there is no generator
  to hallucinate with. Selection is the only model-free risk left, and it is visible in the
  trace.
- Reviewers can verify an answer without trusting the system — open the fixture, find the
  characters. That is the demo's strongest moment.
- Citation binding is testable end to end: ids resolve in the corpus, `url is None` because
  nothing was fetched.
- Answers are deterministic, so `evals/run.py` can require byte-identical repeats.

**Negative**

- Prose quality is limited by the corpus. Section text reads like a label, and the answer is
  a list of quotes plus a frame — less fluid than a generated summary. Accepted.
- Selection is still a judgement call: which sentence inside a chunk counts as the answer is
  decided by query-token overlap, so a poorly worded query can quote the wrong sentence.
  Mitigated by the heading prefix, the earliest-sentence tie-break, and golden cases.
- Extractive answers can mislead by omission (a warning quoted without its qualifier). The
  frame always shows the source title and `Sources:`; Phase 3's reviewer step is the real fix.

## Consequences for later phases

- **Phase 2** reintroduces generation. It must not silently supersede this ADR: `render_answer`
  and `SYSTEM_CONTRACT` stay the output frame, and a generated sentence is only admitted if it
  is entailed by its cited chunk — otherwise it is dropped, and the trace says so.
- **Phase 3** adds faithfulness scoring (RAGAS) against this same rule, plus human approval
  for anything that leaves the tool as a report.
- **Any phase:** if a sentence cannot be pointed at, it does not ship.

## Alternatives considered

- **Generate now with a hosted model, cite after the fact.** Rejected: post-hoc citation
  cannot distinguish a grounded sentence from a confident invention, and it makes the
  Phase 0 claim unfalsifiable offline.
- **Return raw chunks with no composition.** Rejected: unreadable at four chunks, and it
  hides whether the system understood the question at all.
