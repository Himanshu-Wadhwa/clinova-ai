# Onboarding — PowerShell, cmd, WSL, macOS, Linux

One script covers every POSIX-style shell (macOS, Linux, WSL):

```bash
sh scripts/setup_unix.sh        # or: bash scripts/setup_unix.sh
```

It is the same four steps as the Windows script: `uv venv --python 3.12`,
`uv lock --check && uv sync --frozen`, `cp .env.example .env`, then
`verify_environment.py` + `pytest`. No `sudo`, no global pip, no network calls
beyond uv's own package fetch.

## PowerShell specifics

PowerShell has no `&&` on Windows PowerShell 5.1, so chain with `;` and check
`$LASTEXITCODE`, or run the statements separately:

```powershell
uv venv --python 3.12
uv sync --frozen
Copy-Item .env.example .env -Force
uv run pytest -q
if ($LASTEXITCODE -ne 0) { throw "tests failed" }
```

Activating the venv in PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

If that fails with an execution-policy error, either use `uv run <command>` (which
never needs activation) or `Set-ExecutionPolicy -Scope Process CurrentUser`. `uv run`
is the recommended form throughout this repository precisely because it works
identically in cmd, PowerShell, bash and zsh.

## cmd specifics

Use the batch entry point rather than chaining inside a `.bat` you write yourself —
`cmd` does not support `&&` after a `call` of a program that itself returns an error
level in every situation, and quoting a JSON body needs doubled quotes:

```bat
scripts\setup_windows.bat
uv run clinova ask "Which phase 3 trial studied cardiovascular outcomes?"
```

## WSL / Linux / macOS

```bash
uv run uvicorn app.api:app --reload --port 8000 &
uv run streamlit run app/ui.py
```

To reach the API from the Windows host while the app runs inside WSL2, forward the
port or use `localhost` from the same network namespace; nothing in Phase 0 binds to
`0.0.0.0` unless you pass `--host` explicitly (`HOST=127.0.0.1` is the default in
`.env.example`).

## Container definitions (not built in Phase 0)

`Dockerfile` and `compose.yaml` are committed as definitions so Phase 1 and Phase 4
have a reviewed starting point. Phase 0 verifies them without pulling an image:

```bash
docker compose config --quiet && echo compose-ok
```

`docker compose up -d db` starts the pgvector container and is a **Phase 1** action:
no Phase 0 code path connects to a database, and `resolve_database_url()` raises
`PhaseBoundaryError(1, ...)` while `DATABASE_URL` is empty.

## What "done" looks like

```
$ uv run pytest -q
120 passed

$ uv run python evals/run.py
cases 14/14 passed (grounded 10/10, refusals 4/4), assertions run 92
determinism: every case re-answered with identical text and citation order
RESULT: PASS

$ uv run python scripts/smoke_test.py
... RESULT: PASS
```

If any of those differ, read [troubleshooting.md](troubleshooting.md) before
changing code — the suite is the contract.
