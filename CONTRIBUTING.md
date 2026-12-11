# Contributing to Clinova AI

Start with [AGENTS.md](AGENTS.md) — it holds the phase boundaries and non-goals that
govern every change. This file covers mechanics.

## 1. Get the environment up

Windows:

```bat
git clone <your-fork-or-shared-path> clinova-ai
cd clinova-ai
scripts\setup_windows.bat
```

macOS / Linux / WSL:

```bash
git clone <your-fork-or-shared-path> clinova-ai
cd clinova-ai
sh scripts/setup_unix.sh
```

Both scripts stop with the uv install command if `uv` is not on PATH — they never
install it for you — then create `.venv` on Python 3.12, sync the locked dependencies,
copy `.env.example` to `.env`, and run the verification gate.
To verify by hand afterwards:

```bash
uv run python scripts/verify_environment.py
uv run pytest -q
```

`scripts/verify_environment.py` is the single source of truth for what "installed
correctly" means — read it before debugging a setup problem.

## 2. Branch and commit style

```bash
git checkout -b feat/short-imperative-subject
```

One logical change per commit. Subject line ≤ 72 characters, imperative mood, and
name the phase when relevant:

```
Phase 1: add ClinicalTrials.gov v2 adapter with quarantine
```

Do not commit, push, or open a pull request unless the work was asked for.

## 3. Before you submit

All of these must pass locally; paste the real output in the PR description:

```bash
uv run ruff check .
uv run ruff format .
uv run mypy app
uv run pytest -q
uv run python evals/run.py
uv run python scripts/smoke_test.py
uv lock --check
```

If you touched dependencies, regenerate both lock artifacts:

```bash
uv lock
uv export --format requirements-txt --no-hashes -o requirements.txt
```

If you touched a route, a contract, or a guardrail, update the matching page in
`docs/` and consider whether an ADR is needed.

## 4. Pull request expectations

- **What changed** and **which phase** it belongs to.
- **Why** — the demo, review, or correctness need it serves.
- **Evidence** — command output, test names, and any before/after response body.
- **Explicit non-claims** — if a capability is still a `501`, say so rather than
  describing the target design as if it shipped.

## 5. Clinical-safety review rules

Any diff touching these files needs a second reviewer and a safety test:

- `app/agent/policy.py` — refusals, PHI patterns, emergency escalation
- `app/contracts.py` — provenance and synthetic-marking validators
- `app/service.py` — mode banners and idempotency semantics
- `fixtures/**` — corpus provenance
- `evals/golden.jsonl` — expected refusal and citation behavior

Rule of thumb: if a change makes it easier to state something confidently about a
drug or trial, expect scrutiny.

## 6. What we will not merge

- Live API calls or paid-provider usage inside Phase 0 tests
- Fixtures containing real `NCT` identifiers, real outcomes, or anything patient-linked
- Personalized dosing or individual-diagnosis answers, even as a demo shortcut
- Secrets, tokens, or credential-bearing `.env` files
- README claims about deployments, badges, or accuracy that no command output supports
- Future-phase code disguised as working (silent fallbacks, canned "live" responses)
