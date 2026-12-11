"""Environment self-check for Clinova AI Phase 0.

Answers one question with an exit code: *is this machine able to run the
repository as specified?* It is what ``scripts/setup_windows.bat`` and
``scripts/setup_unix.sh`` finish with, and what to run first when a teammate says
"it doesn't work on my box".

    python scripts/verify_environment.py
    python scripts/verify_environment.py --json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

REQUIRED_PYTHON = (3, 12)
MINIMAL_ARTIFACTS = {
    "lock": "uv.lock",
    "requirements": "requirements.txt",
    "env_example": ".env.example",
    "env_local": ".env",
}
CORE_MODULES = (
    "fastapi",
    "uvicorn",
    "pydantic",
    "pydantic_settings",
    "sqlalchemy",
    "alembic",
    "httpx",
    "streamlit",
    "pytest",
    "ruff",
    "mypy",
)
#: Present in an extras group only, so their absence is the correct Phase 0 state.
MUST_BE_ABSENT = ("psycopg", "pgvector", "langgraph", "langchain_core", "langchain_groq")
APP_IMPORTS = (
    "app.api",
    "app.agent.graph",
    "app.agent.policy",
    "app.auth",
    "app.cli",
    "app.config",
    "app.contracts",
    "app.data.adapters",
    "app.data.db",
    "app.data.ingestion",
    "app.retrieval.hybrid",
    "app.service",
    "app.telemetry",
    "app.tools.trials",
    "app.ui",
)


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str
    fix: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail, "fix": self.fix}


def _interpreter() -> list[Check]:
    version = sys.version_info[:3]
    bits = struct.calcsize("P") * 8
    checks = [
        Check(
            "python >= 3.12",
            sys.version_info[:2] >= REQUIRED_PYTHON,
            f"{platform.python_version()} at {sys.executable}",
            "uv python install 3.12  (then: uv venv --python 3.12)",
        ),
        Check(
            "64-bit interpreter",
            bits == 64,
            f"{bits}-bit ({platform.machine()})",
            "Recreate the venv with a 64-bit build: uv venv --python 3.12 --clear",
        ),
        Check(
            "venv is the active interpreter",
            REPO_ROOT / ".venv" in Path(sys.executable).parents,
            f"executable={Path(sys.executable).name} under {Path(sys.executable).parent}",
            "Run scripts via `uv run ...`, or activate .venv first",
        ),
        Check(
            "version format",
            bool(re.fullmatch(r"\d+\.\d+\.\d+", ".".join(map(str, version)))),
            ".".join(map(str, version)),
        ),
    ]
    return checks


def _files() -> list[Check]:
    checks: list[Check] = []
    for label, rel in MINIMAL_ARTIFACTS.items():
        path = REPO_ROOT / rel
        checks.append(
            Check(
                f"{label} file",
                path.is_file(),
                f"{rel} exists" if path.is_file() else f"{rel} missing",
            )
        )
    for rel in ("fixtures/manifest.json", "fixtures/studies.json", "fixtures/labels.json"):
        path = REPO_ROOT / rel
        ok = path.is_file()
        checks.append(Check(f"fixture {Path(rel).name}", ok, rel))
    env = REPO_ROOT / ".env"
    if env.is_file():
        body = env.read_text(encoding="utf-8", errors="replace")
        has_live_key = bool(re.search(r"^(GROQ_API_KEY|OPENAI_API_KEY)=\S", body, re.M))
        checks.append(
            Check(
                ".env holds no live key",
                not has_live_key,
                "empty credential assignments only"
                if not has_live_key
                else "a non-empty API key is set",
                "Blank the key in .env; Phase 0 never needs one",
            )
        )
    return checks


def _is_ci() -> bool:
    """True on GitHub Actions and any runner that exports ``CI=true``."""
    return any(
        os.environ.get(name, "").strip().lower() == "true" for name in ("CI", "GITHUB_ACTIONS")
    )


def branch_is_acceptable(branch: str, *, in_ci: bool) -> bool:
    """Decide whether the working tree sits somewhere a teammate may build.

    A named branch always passes, as does ``""`` (an unborn repository with no
    commits yet). ``"HEAD"`` means a detached checkout: GitHub Actions does that
    on ``pull_request`` events because it checks out ``refs/pull/<n>/merge``, so
    it passes on a runner and fails on a laptop, where a detached HEAD is almost
    always an accident.
    """
    if branch == "HEAD":
        return in_ci
    return True


def _git() -> list[Check]:
    def run(*args: str) -> str:
        try:
            completed = subprocess.run(
                ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=20
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"error: {exc}"
        return completed.stdout.strip() if completed.returncode == 0 else ""

    branch = run("symbolic-ref", "--short", "HEAD") or run("rev-parse", "--abbrev-ref", "HEAD")
    in_ci = _is_ci()
    detached = branch == "HEAD"
    ignored = (
        subprocess.run(
            ["git", "check-ignore", "-q", ".env"], cwd=REPO_ROOT, capture_output=True, text=True
        ).returncode
        == 0
    )
    return [
        Check(
            "git repository", bool(run("rev-parse", "--git-dir")), f"branch={branch or 'unborn'}"
        ),
        Check(
            "on a named branch",
            branch_is_acceptable(branch, in_ci=in_ci),
            f"HEAD -> {branch or 'unborn'}"
            + (" (detached, expected on CI)" if detached and in_ci else "")
            + (" (detached)" if detached and not in_ci else ""),
            "Check out a branch first: git switch <branch>  (detached HEAD is only expected on CI)",
        ),
        Check(
            ".env is gitignored",
            ignored,
            ".env" if ignored else ".env would be committed",
            "Add .env to .gitignore",
        ),
    ]


def _modules() -> list[Check]:
    checks = [
        Check(
            f"import {name}",
            importlib.util.find_spec(name) is not None,
            "installed" if importlib.util.find_spec(name) is not None else "missing",
            "uv sync --frozen",
        )
        for name in CORE_MODULES
    ]
    for name in MUST_BE_ABSENT:
        present = importlib.util.find_spec(name) is not None
        checks.append(
            Check(
                f"{name} absent (extra only)",
                not present,
                "absent - Phase 0 stays offline" if not present else "INSTALLED",
                f"uv pip uninstall {name}  (Phase 1/2 installs it deliberately)",
            )
        )
    return checks


def _app_imports() -> list[Check]:
    import importlib

    checks: list[Check] = []
    for name in APP_IMPORTS:
        try:
            importlib.import_module(name)
            checks.append(Check(f"import {name}", True, "ok"))
        except Exception as exc:
            checks.append(Check(f"import {name}", False, f"{type(exc).__name__}: {exc}"))
    return checks


def _fixture_service() -> list[Check]:
    try:
        from app.config import Settings
        from app.service import FixtureService

        service = FixtureService(Settings(_env_file=None, app_mode="fixture"))
        corpus = service.corpus
        response = service.chat(
            session_id=None,
            message="What does the metformin label say about warnings?",
            idempotency_key="verify-env",
        )
        return [
            Check(
                "fixture corpus loads",
                corpus.study_count == 6 and corpus.label_count == 2,
                f"{corpus.study_count} studies, {corpus.label_count} labels, "
                f"{len(corpus.chunks())} chunks",
            ),
            Check(
                "chat returns grounded citations",
                bool(response.citations) and response.mode_banner.authoritative is False,
                f"citations={[c.evidence_id for c in response.citations]}",
            ),
        ]
    except Exception as exc:
        return [Check("fixture service", False, f"{type(exc).__name__}: {exc}")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the Phase 0 environment.")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    checks = [
        *_interpreter(),
        *_files(),
        *_git(),
        *_modules(),
        *_app_imports(),
        *_fixture_service(),
    ]
    failed = [check for check in checks if not check.ok]

    if args.json:
        print(json.dumps({"ok": not failed, "checks": [c.as_dict() for c in checks]}, indent=2))
    else:
        print(
            f"Clinova AI environment check - {platform.system()} {platform.release()} "
            f"({platform.machine()})"
        )
        print(
            f"interpreter: {platform.python_version()} {struct.calcsize('P') * 8}-bit "
            f"{Path(sys.executable).name}\n"
        )
        for check in checks:
            mark = "ok  " if check.ok else "FAIL"
            print(f"  [{mark}] {check.name:<34} {check.detail}")
            if not check.ok and check.fix:
                print(f"         fix: {check.fix}")
        print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
        if failed:
            print("blocked by:")
            for check in failed:
                print(f"  - {check.name}: {check.detail}")
        else:
            print("Phase 0 environment is ready. Next: uv run pytest -q")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
