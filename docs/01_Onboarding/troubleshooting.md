# Troubleshooting

Real failure modes for this stack on Windows first, then the general ones. Each
entry names the symptom you will actually see.

## 1. 32-bit Python silently wins the venv

**Symptom:** `uv sync` fails to find a wheel, or `streamlit`/`pydantic-core`
installation errors mention "no matching distribution".

**Cause:** a 32-bit interpreter is on PATH and gets picked. Several dependencies in
this project publish 64-bit manylinux/Windows wheels only.

**Fix:** pin explicitly and confirm bitness.

```bat
uv venv --python 3.12
uv run python -c "import struct,sys;print(sys.version, struct.calcsize('P')*8)"
```

That must print `64`. `scripts/verify_environment.py` checks it on every run and the
smoke suite asserts the interpreter is the one inside `.venv`, so a wrong-arch venv
fails loudly instead of half-working.

## 2. Anaconda on PATH pollutes (or is polluted by) the venv

**Symptom:** `python -c "import sys; print(sys.executable)"` points at
`...\anaconda3\python.exe` while `uv run python` points at `...\.venv\Scripts\python.exe`,
or a package you "installed" is invisible to the tests.

**Cause:** an activated conda environment reorders PATH; activating a venv inside a
conda shell does not remove conda's site-packages from consideration.

**Fix:** never install into the conda root for this project. Use `uv run <command>`,
which resolves the interpreter from the lockfile and bypasses your shell's PATH
entirely. If you prefer activation, deactivate conda first
(`conda deactivate`), then `.venv\Scripts\activate`. The repository's own scripts
(`setup_windows.bat`, `setup_unix.sh`, `verify_environment.py`) only ever call `uv`,
so a fresh Anaconda install cannot change what CI sees.

## 3. `.env` handling

- `.env` is created by the setup scripts from `.env.example` and is
  **git-ignored**: `git check-ignore -v .env` prints the matching rule.
- A tracked `.env`, or any file containing a non-empty `GROQ_API_KEY`, fails the CI
  gate and `verify_environment.py`. Phase 0 needs no credentials at all.
- Settings are read once and memoised (`get_settings()` is `lru_cache`'d). After
  editing `.env`, restart the process; tests use an autouse fixture that resets the
  cache so ordering cannot matter.
- `APP_MODE=live` or `staging` parses fine and then raises `PhaseBoundaryError` at
  service construction (phase 2 and phase 1 respectively). That refusal is a test
  assertion, not a bug.

## 4. Port conflicts

`HOST=127.0.0.1 PORT=8000` is the default. If something already owns 8000:

```bat
uv run uvicorn app.api:app --port 8011
set API_BASE_URL=http://127.0.0.1:8011
uv run streamlit run app\ui.py
```

Streamlit's own default is 8501. The pgvector container in `compose.yaml` maps host
port **54328**, deliberately not 5432, so a locally installed Postgres keeps its
port; change the mapping in `compose.yaml` rather than installing a second server.

## 5. `uv lock --check` fails

The lockfile and `pyproject.toml` disagree. Regenerate deliberately:

```bash
uv lock
uv export --format requirements-txt --no-hashes --frozen --no-emit-project -o requirements.txt
uv sync --frozen
```

Committing a lock change without re-exporting `requirements.txt` breaks the Docker
build story in Phase 4, so the pair moves together. CI runs `uv lock --check` and
fails on drift.

## 6. A test complains about the network

`tests/conftest.py` blocks every socket connect that is not loopback and rejects
non-loopback DNS lookups. Phase 0 has no legitimate external call, so this is the
suite proving its own claim.

**Symptom:** `LiveNetworkBlocked: ...`.

**Fix:** the code under test should not be reaching out. If you are adding a Phase 1+
adapter, mark the test `@pytest.mark.integration` (deselected by
`addopts = "-m 'not integration'"`) rather than loosening the guard. Loopback is
allowed on purpose: anyio's blocking portal and Starlette's `TestClient` bootstrap
over `127.0.0.1`, and `scripts/smoke_test.py` runs a real uvicorn process on
localhost.

## 7. Starlette's TestClient deprecation notice

`pyproject.toml` escalates `DeprecationWarning` to an error — a stop sign for our own
code — with one narrow exception:

```toml
filterwarnings = [
  "error::DeprecationWarning",
  "ignore:.*starlette\\.testclient.*:UserWarning",
]
```

`StarletteDeprecationWarning` subclasses `UserWarning`, not `DeprecationWarning`, so
the filter has to match that category. It is a third-party packaging advisory about
the `httpx`/`httpx2` split, not a defect here. Do not widen this ignore to all
`UserWarning`s.

## 8. Docker is not installed

Phase 0 needs Docker for exactly one command — `docker compose config --quiet` — and
that only validates `compose.yaml`. Without Docker, skip that line; every other gate,
including the API, UI, CLI, tests and evals, is Python-only. No image is pulled or
built during Phase 0 verification either way.

## 9. Windows Defender / anti-malware deletes the venv

**Symptom:** `.venv` disappears, or `python.exe` inside it is blocked, right after
`uv sync`.

**Cause:** heuristic scanners treat freshly written interpreter binaries under a user
profile as suspicious. Third-party real-time protection in particular can quarantine
`.venv`, `.ruff_cache` and `.mypy_cache`.

**Fix:** exclude the workspace root in the scanner's allow-list (the equivalent of a
Defender exclusion path), then re-run `uv sync --frozen`. Do not add `.venv` to
`.gitignore`-adjacent hacks or move the project onto a drive the scanner watches more
aggressively — an explicit project exclusion is the reversible option.
