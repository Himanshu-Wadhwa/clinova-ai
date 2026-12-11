@echo off
REM Clinova AI - Windows onboarding (PowerShell-safe: no && chaining).
REM
REM   scripts\setup_windows.bat
REM
REM Creates .venv on Python 3.12, installs the locked Phase 0 dependencies,
REM prepares .env, and runs the environment gate. It writes into this repository
REM only - no global pip installs, no registry changes, no cloud calls.

setlocal enabledelayedexpansion
cd /d "%~dp0.."
set "PINNED=3.12"

echo.
echo === Clinova AI Phase 0 setup ===
echo workdir: %CD%

where uv >nul 2>nul
if errorlevel 1 (
    echo.
    echo uv was not found on PATH.
    echo Install it with:  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo then re-open this terminal and run scripts\setup_windows.bat again.
    exit /b 1
)

echo.
echo --- virtualenv ---
if not exist ".venv\Scripts\python.exe" (
    echo creating .venv on Python %PINNED%
    uv venv --python %PINNED%
    if errorlevel 1 exit /b 1
) else (
    echo reusing existing .venv
)

echo.
echo --- dependencies ^(locked, offline extras excluded^) ---
uv lock --check
if errorlevel 1 (
    echo lockfile is out of date, regenerating
    uv lock
    if errorlevel 1 exit /b 1
)
uv sync --frozen
if errorlevel 1 exit /b 1

echo.
echo --- configuration ---
if not exist ".env" (
    copy /y ".env.example" ".env" >nul
    echo created .env from .env.example ^(APP_MODE=fixture^)
) else (
    echo keeping existing .env
)

echo.
echo --- environment gate ---
uv run python scripts\verify_environment.py
if errorlevel 1 (
    echo.
    echo Environment check failed. Fix the items above before running the app.
    exit /b 1
)

echo.
echo --- verification suite ---
uv run pytest -q
if errorlevel 1 exit /b 1

echo.
echo === Ready ===
echo   API     : uv run uvicorn app.api:app --reload --port 8000
echo             GET http://127.0.0.1:8000/health/live
echo   UI      : uv run streamlit run app\ui.py
echo   CLI     : uv run clinova info
echo   Evals   : uv run python evals\run.py
echo   Data    : docker compose up -d db   (Phase 1 - not needed for Phase 0)
echo.
exit /b 0
