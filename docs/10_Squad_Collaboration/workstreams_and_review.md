# Squad collaboration

[AGENTS.md](../../AGENTS.md) governs what may change; [CONTRIBUTING.md](../../CONTRIBUTING.md)
governs how. This document covers who owns what and how review works, so a squad can work
in parallel without stepping on the invariants.

## Workstreams

| Workstream | Owns | Phase 1+ deliverables | Review partner |
|---|---|---|---|
| **Data** | `app/data/`, `fixtures/`, `migrations/` | live adapters, Bronze/Silver/Gold CLI, quarantine | Retrieval — chunk ids and provenance must not shift under it |
| **Retrieval** | `app/retrieval/`, `app/tools/retrieval.py` | pgvector embeddings + hybrid fusion, ranking quality | Eval — every ranking change is a golden-set change |
| **Agent** | `app/agent/`, prompts, budgets | LangGraph loop, tool routing, entailment gate | Safety — refusals stay upstream of retrieval |
| **Service & API** | `app/service.py`, `app/api.py`, `app/contracts.py` | durable sessions, reports, MCP surface | Data + Agent (the contract is where they meet) |
| **Trust** | `evals/`, `tests/safety/`, telemetry | RAGAS, token/cost telemetry, approval workflow | everyone — this stream is the gate |
| **Platform** | `Dockerfile`, `compose.yaml`, `.github/`, `scripts/` | release pipeline, scan/SBOM, staged deploy | Service & API |

Contracts are shared property: changing `app/contracts.py` means updating the JSON schema
test, `evals/checks.py` expectations, and the API reference in the same PR, or the change
is not complete.

## Git workflow

```
main            always green; nothing lands that breaks a Phase 0 gate
 └─ feat/phase1-trials-adapter
 └─ fix/chunk-offsets
```

- One logical change per commit; subject ≤ 72 chars, imperative, phase-prefixed when it
  belongs to a phase (`Phase 1: add ClinicalTrials.gov v2 adapter with quarantine`).
- Branch from `main`, rebase rather than merge when the branch is short, and never force
  push a shared branch.
- **No commit, push, PR or merge unless the maintainer asked in the current message.**
  The Phase 0 tree is intentionally uncommitted; that is a state, not an oversight.
- Lockfiles move with their export: `uv lock` → `uv export ... -o requirements.txt` in the
  same commit.

## Pull request evidence

The PR body contains the real output of:

```bash
uv run pytest -q
uv run python evals/run.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app
```

plus, when relevant: the golden cases added or changed, a before/after trace snippet for
ranking or budget changes, and an explicit statement of which phase boundary the change
crosses. Screenshots for UI changes. No pasted claim that a command passed without the
command output next to it.

## Review rules

**Every change needs:** a reader who can explain why the diff is smaller than the
temptation. **These need a second reviewer** (safety review, see `CONTRIBUTING.md` §5):
`app/agent/policy.py`, `app/agent/graph.py`, `app/agent/prompts.py`, `app/contracts.py`,
`app/service.py`, `app/api.py`, `app/data/adapters.py`, `app/telemetry.py`,
`tests/safety/**`, `evals/**`, `.github/workflows/ci.yml`.

Reviewer checklist:

1. Does any new response assert something the code did not fetch, compute or load?
2. Does a refusal path still refuse — and still emit zero citations?
3. Did a citation gain a URL, or a study gain an outcome summary? (Both are stop signs.)
4. Are dropped/failed cases still reported rather than swallowed?
5. Does CI stay offline? Any new import from an extra (`psycopg`, `pgvector`,
   `langgraph`, `langchain_*`) in a Phase 0 path breaks the suite by design.
6. Is the test for the *invariant*, so a later phase can swap the implementation without
   deleting assertions?

## Coordination rules that keep the gates meaningful

- Do not disable a guard to make a test pass; fix the code or split the change. Narrowing
  `tests/conftest.py`'s socket guard or widening `filterwarnings` requires a written reason.
- Do not edit `fixtures/manifest.json` to satisfy a failing test unless the corpus itself
  changed.
- Phase-boundary refusals are features. If you need `staging` to construct, you are
  starting Phase 1 — say so in the PR title.
- Sync `main` before review; a stale branch that passes is not evidence.
