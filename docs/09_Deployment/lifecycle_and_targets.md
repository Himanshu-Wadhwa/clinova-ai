# Deployment

**Nothing in this repository is deployed.** `Dockerfile` and `compose.yaml` are
committed definitions so Phase 4 starts from a reviewed artifact, and so onboarding docs
describe one runtime instead of two. Phase 0 verification never pulls an image or builds
a container: the only Docker command in the gate is `docker compose config --quiet`,
which validates the file against the compose schema.

## Container model (Phase 0 definition)

| Property | Value | Reason |
|---|---|---|
| Base | `python:3.12-slim` | matches `.python-version`; small, supported |
| Install | `pip install --no-cache-dir -r requirements.txt` | `requirements.txt` is exported from `uv.lock`, so the image installs exactly what CI resolved |
| Layer order | dependencies copied before `app/` | dependency layer is reused on code-only changes |
| Copied in | `app/`, `fixtures/`, `migrations/`, `pyproject.toml`, `README.md` | Phase 0 is `APP_MODE=fixture`, so `fixtures/` is runtime data, deliberately not dockerignored |
| Excluded | `.env`, `tests/`, `docs/`, `evals/`, `scripts/`, `.venv/`, caches | no secrets, no dev surface in the image |
| User | non-root `clinova` (uid 10001) | never run as root |
| Healthcheck | `GET /health/live` | liveness must stay cheap and dependency-free — it never touches readiness semantics |
| Command | `uvicorn app.api:app --host 0.0.0.0 --port 8000` | one process, one port |

When you do want it (not part of any Phase 0 gate):

```bash
docker build -t clinova-ai:phase0 .
docker run --rm -p 8000:8000 --env-file .env clinova-ai:phase0
```

## Compose model

- `db`: `pgvector/pgvector:pg16`, host port **54328** so a local Postgres keeps 5432,
  `pg_isready` healthcheck, named volume `clinova-pgdata`. Unused in Phase 0.
- `api`: behind `profiles: [serve]`. This is a safety property, not tidiness — a plain
  `docker compose up` in Phase 0 cannot start a container that implies a live data path
  exists. `DATABASE_URL` is present only as a commented line for Phase 1.

## Release path (Phase 4)

```
long-lived branch, gates green
  └─ build image tagged by git SHA (never :latest)
       └─ scan + SBOM
            └─ staging deploy → smoke_test against the deployed URL
                 └─ canary / staged rollout → observe /health/ready + error envelope rate
                      └─ promote, or roll back to the previous tag (drill before release)
```

Immutable tag + digest pin means a rollback is `set image` to a known digest, not a
rebuild. Keep `APP_MODE` and `LOG_LEVEL` in the platform's environment, not in the image.

## Target options

| Target | Fit | Cost/complexity | Notes |
|---|---|---|---|
| **Cloud Run** (recommended) | The FastAPI service containerises cleanly, needs 8000/tcp and a healthcheck, and scales to zero between demos | Pay-per-request; Postgres moves to Cloud SQL + pgvector | Requires a serverless VPC connector or public DB endpoint for Phase 1+ data; identity in front of `POST /v1/auth/session` |
| **Streamlit Community Cloud** (fallback) | Fastest path to a shareable UI for the Phase 0 fixture demo | Free tier, no container control | The UI runs the service in-process; `requirements.txt` must be the install source; no durable sessions, so Phase 3 features do not fit here |
| Static VM / compose | Full control | You own patching | Fine for an internal pilot, not for a demo you forget about |

For a Phase 0 walkthrough, Streamlit Community Cloud is honest: the banner says
`FIXTURE DATA`, and nothing in the demo needs a database or a key.

## Pre-deploy checklist

1. `uv lock --check` and `requirements.txt` regenerated from the same lock.
2. No `.env` in the image build context (`docker build --no-cache` after checking
   `.dockerignore`) and no secret in `git ls-files`.
3. `/health/live` cheap; `/health/ready` reflecting the real data path once Phase 1 lands.
4. `APP_MODE` matches the corpus actually loaded, and the banner agrees.
5. Rate limits and `MAX_MESSAGE_CHARS` still enforced at the edge.
6. Rollback command written down and rehearsed with a digest, not a tag.
