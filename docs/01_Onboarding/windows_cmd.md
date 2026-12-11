# Onboarding — Windows (CMD)

Target: a Phase 0 checkout that answers questions from the bundled fixture corpus,
with no cloud account, no API key and no database running.

## Prerequisites

| Need | Check | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | `uv --version` | Installer: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"` — then open a new terminal so PATH refreshes |
| 64-bit Python 3.12 or 3.13 | `py -3.12 -c "import struct,sys;print(sys.version, struct.calcsize('P')*8)"` | Must print `64`. A 32-bit interpreter has no wheels for parts of this stack |
| Git | `git --version` | Phase 0 needs no remote |

If `uv venv --python 3.12` cannot find an interpreter, uv downloads a managed
standalone build. That is the least painful path on a machine where the only Python
is Anaconda — see [troubleshooting.md](troubleshooting.md).

## Setup

```bat
cd clinova-ai
scripts\setup_windows.bat
```

The script is idempotent and does exactly four things:

1. `uv venv --python 3.12` — a repository-local `.venv` (nothing global is touched).
2. `uv lock --check` then `uv sync --frozen` — installs the pinned Phase 0 set. The
   `data` and `agent` extras (psycopg, pgvector, langgraph, langchain-*) are declared
   in `pyproject.toml` but **not** installed, so an offline machine cannot reach them.
3. `copy .env.example .env` — local convenience only. `.env` is git-ignored.
4. `uv run python scripts/verify_environment.py` and `uv run pytest -q` — the gate.

## Run it

```bat
.venv\Scripts\activate
uv run uvicorn app.api:app --reload --port 8000
```

In a second terminal:

```bat
curl http://127.0.0.1:8000/health/live
curl -X POST http://127.0.0.1:8000/v1/chat -H "Content-Type: application/json" -H "Idempotency-Key: demo-1" -d "{\"message\":\"What warnings does the metformin label carry?\"}"
```

Or skip HTTP entirely and use the CLI:

```bat
uv run clinova info
uv run clinova fixtures stats
uv run clinova ask "What eligibility criteria appear in the basal insulin study?" --top-k 3
```

The Streamlit UI (`uv run streamlit run app\ui.py`) talks to the service in-process
when no API is running, and to `API_BASE_URL` when you set one. Both paths run the
same `app/service.py` logic, which is why the demo works with or without uvicorn.

## Verify the whole phase

```bat
uv run pytest -q
uv run python evals/run.py
uv run python scripts/smoke_test.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app
```

Expected: 120 tests, 14/14 golden cases, six smoke probes, clean lint and types.
PowerShell and POSIX instructions are in
[powershell_and_unix.md](powershell_and_unix.md).
