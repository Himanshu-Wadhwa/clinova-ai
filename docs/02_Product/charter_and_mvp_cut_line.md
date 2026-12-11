# Product charter and the MVP cut line

## The problem

Clinical and regulatory staff spend hours reconciling three kinds of text — trial
registries, published results, and drug labels — for one indication. Generic
assistants answer fluently and cite nothing, or invent a plausible citation. In a
regulated context an uncited answer is worse than no answer, because it is
indistinguishable from a sourced one.

## The bet

**Retrieval-grounded, citation-first, refusal-honest.** Clinova only says what the
corpus says, quotes it verbatim, names the record it came from, and states the gap
when the corpus is thin. It refuses personalised questions rather than hedging them.

The demonstrable core of that bet exists in Phase 0 and is testable offline:

| Promise | Mechanism | Proof |
|---|---|---|
| Every clinical sentence is corpus text | `_compose`/`_excerpt` copy quoted passages out of chunks; nothing is generated | `tests/unit/test_fixture_service.py::test_answer_passages_are_verbatim_and_fit_the_answer_budget` |
| Every answer is traceable | `EvidenceCitation.evidence_id` resolves inside the loaded corpus; `url is None` because nothing was fetched | `evals/checks.py` always-on `no-invented-urls` floor |
| No invented trial results | `MOCK-NCT-` namespace + `results_provenance="not_evaluated"` ⇒ `outcome_summary` must be null | `tests/contracts/test_contracts_and_errors.py`, `fixtures/manifest.json` |
| No personalised advice | phrase triggers for dosing / diagnosis / self-triage / comparison; emergency escalation | 4 golden refusal cases + `tests/safety/` |
| No PHI capture or echo | `redact_phi` before planning and inside the log formatter | golden case `g12-phi-never-echoed` |
| Honest mode | banner `authoritative=false`; only a `live` corpus may be authoritative | `ModeBanner` validator + golden `g14` |

## Who it is for

Primary: clinical research associates, medical affairs, regulatory strategy.
Secondary: an FDE/squad audience that needs to see an agent architecture that could
survive a safety review — bounded steps, deterministic ordering, explicit skipped
work.

## MVP cut line

**In the MVP (Phases 0–3):** one indication (type 2 diabetes), public sources only
(ClinicalTrials.gov v2, openFDA), hybrid lexical + vector retrieval with RRF,
bounded agent graph, cited extractive answers, durable sessions, reviewer-approved
reports, offline eval harness, read-only MCP surface.

**Out of the MVP, regardless of how easy it looks:**

- Personalised dosing, diagnosis or triage. Refused by policy, permanently.
- Patient data of any kind. There is no patient table and the schema review blocks
  adding one; PHI patterns are redacted on the way in.
- Generating or inferring trial outcomes that a source does not state.
- Multi-indication sprawl before the retrieval quality bar is met on one.
- Any claim in a UI that a record is authoritative while `APP_MODE != live`.

## Why Phase 0 is a scaffold and not a demo fake

The temptation in a program like this is to ship a chat window over a model call and
describe the missing parts as "next sprint". Phase 0 inverts that: the transport,
contracts, retrieval, budgets, policy and eval harness are real and green offline,
while everything that needs a credential, a database or a registry is a named refusal
returning 501. The result is a repository where the honest parts are provable and the
unfinished parts are impossible to mistake for finished.

## Success measure for the demo

A five-minute walkthrough that ends with an auditor able to take the answer text,
find the same characters in `fixtures/*.json`, and see the citation id that produced
them — plus one question that is refused, and one that reports no evidence.
See [11_Demo_and_Submission](../11_Demo_and_Submission/demo_script_and_uat_checklist.md).
