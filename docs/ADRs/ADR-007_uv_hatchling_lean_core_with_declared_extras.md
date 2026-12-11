# ADR-007 — uv + hatchling, lean core with declared extras, offline CI

**Status:** Accepted (Phase 0)
**Date:** 2026-12-12
**Related:** [roadmap_phases_0_to_4.md](../08_Implementation/roadmap_phases_0_to_4.md), [ADR-002](ADR-002_in_repo_bm25_and_rrf_before_any_vector_store.md)

## Context

The program is reviewed by people who will run it on Windows, macOS and CI, some of whom
have an Anaconda interpreter first on PATH and some have no network egress at all. A
dependency story that needs a database driver or a model SDK to be *installed* before the
tests run is a dependency story that cannot prove it is offline.

## Decision

- **uv** manages everything: `uv venv --python 3.12` (isolated `.venv`, never the system or
  conda interpreter), `uv.lock` as the resolved truth, `uv sync --frozen` in CI, and
  `uv export --format requirements-txt --no-hashes --frozen --no-emit-project -o
  requirements.txt` for the container path.
- **hatchling** as build backend with `packages = ["app"]`; `clinova = "app.cli:main"` as the
  console entry point.
- **Lean core:** fastapi, uvicorn, pydantic, pydantic-settings, sqlalchemy, alembic, httpx,
  streamlit. **Extras declared, not installed:** `data` (psycopg, pgvector) and `agent`
  (langgraph, langchain-core, langchain-groq). Dev tooling lives in
  `[dependency-groups] dev` (pytest, ruff, mypy).
- **Offline CI:** one job runs the secret/.env grep, `uv lock --check`, `uv sync --frozen`,
  an inline assertion that none of `psycopg`, `pgvector`, `langgraph`, `langchain_core`,
  `langchain_groq` is importable, then ruff, mypy, pytest, evals, smoke, environment
  verification and `docker compose config --quiet`. No image is pulled.
- `requires-python = ">=3.12,<3.14"`, with `.python-version` pinning 3.12 and
  `scripts/verify_environment.py` asserting a **64-bit** interpreter.

## Consequences

**Positive**

- "Runs offline" is enforced three ways: extras are not installed, the test suite blocks
  non-loopback sockets, and CI asserts the provider packages are absent.
- A clean machine gets from clone to green suite with one script and no global state change.
- `requirements.txt` and `uv.lock` cannot drift silently — CI fails on `uv lock --check`, and
  the export step is documented as part of the same commit.
- Adding a real dependency later is a deliberate, reviewable act: it moves a package from an
  extra into the core, which changes what CI's absence assertion expects.

**Negative**

- Two dependency manifests (`uv.lock`, `requirements.txt`) must be kept in step by hand.
  Mitigated by the documented pair-movement rule and the CI lock check.
- Declared-but-uninstalled extras mean `app/data/db.py` and the adapters are import-checked
  but not run against their real drivers until Phase 1.
- uv is an external tool requirement for contributors. Accepted: it is the only practical way
  to keep Windows, POSIX and CI on identical resolutions, and the setup scripts print the
  install command instead of silently running it.

## Consequences for later phases

- **Phase 1:** `uv sync --extra data` becomes the documented install for ingestion work; CI
  keeps a separate offline job that still forbids the extra.
- **Phase 2:** `--extra agent` for the LangGraph/Groq path; the offline job must remain
  meaningful, so provider-dependent tests are marked `integration` and deselected by default.
- **Phase 3/4:** pin by lockfile in the image build, add a dependency review (advisories) and
  publish an SBOM alongside the immutable tag.

## Alternatives considered

- **pip + `requirements.txt` only.** Rejected: no cross-platform resolver guarantee, and
  Windows/conda PATH behaviour is exactly the failure this project must not inherit.
- **Poetry.** Viable, but slower on this stack and it duplicates what uv already provides
  (interpreter management plus locking).
- **Install all dependencies up front, including pgvector and langchain.** Rejected: it makes
  the Phase 0 offline claim unprovable and hides which code paths are actually exercised.
