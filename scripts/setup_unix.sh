#!/bin/sh
# Clinova AI - macOS / Linux / WSL onboarding.
#
#   sh scripts/setup_unix.sh
#
# Creates .venv on Python 3.12, installs the locked Phase 0 dependencies,
# prepares .env, and runs the environment gate. Repository-local only: no sudo,
# no global pip installs, no cloud calls.
set -eu

cd "$(dirname "$0")/.."
PINNED=3.12

echo
echo "=== Clinova AI Phase 0 setup ==="
echo "workdir: $(pwd)"

if ! command -v uv >/dev/null 2>&1; then
    echo
    echo "uv was not found on PATH."
    echo "Install it with:  curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "then re-open this shell and run: sh scripts/setup_unix.sh"
    exit 1
fi

echo
echo "--- virtualenv ---"
if [ -d .venv ]; then
    echo "reusing existing .venv"
else
    echo "creating .venv on Python ${PINNED}"
    uv venv --python "${PINNED}"
fi

echo
echo "--- dependencies (locked, offline extras excluded) ---"
if ! uv lock --check; then
    echo "lockfile is out of date, regenerating"
    uv lock
fi
uv sync --frozen

echo
echo "--- configuration ---"
if [ ! -f .env ]; then
    cp .env.example .env
    echo "created .env from .env.example (APP_MODE=fixture)"
else
    echo "keeping existing .env"
fi

echo
echo "--- environment gate ---"
if ! uv run python scripts/verify_environment.py; then
    echo
    echo "Environment check failed. Fix the items above before running the app."
    exit 1
fi

echo
echo "--- verification suite ---"
uv run pytest -q

echo
echo "=== Ready ==="
echo "  API     : uv run uvicorn app.api:app --reload --port 8000"
echo "            GET http://127.0.0.1:8000/health/live"
echo "  UI      : uv run streamlit run app/ui.py"
echo "  CLI     : uv run clinova info"
echo "  Evals   : uv run python evals/run.py"
echo "  Data    : docker compose up -d db   (Phase 1 - not needed for Phase 0)"
echo
exit 0
