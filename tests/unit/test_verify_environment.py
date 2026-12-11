"""Phase 0 unit tests: the git branch gate in ``scripts/verify_environment.py``.

GitHub Actions checks out a detached ``refs/pull/<n>/merge`` commit on
``pull_request`` events, so ``git rev-parse --abbrev-ref HEAD`` answers ``HEAD``.
The gate must accept that on a runner and still reject it on a laptop.

Run: ``uv run pytest -q``
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from scripts import verify_environment
from scripts.verify_environment import _is_ci, branch_is_acceptable

pytestmark = pytest.mark.unit

BRANCH_CHECK = "on a named branch"


# --------------------------------------------------------------------------
# The decision itself
# --------------------------------------------------------------------------


@pytest.mark.parametrize("branch", ["main", "dev", "feat/test", "fix/test", "docs/test"])
def test_named_branches_pass(branch: str) -> None:
    assert branch_is_acceptable(branch, in_ci=False) is True
    assert branch_is_acceptable(branch, in_ci=True) is True


def test_unborn_repository_passes() -> None:
    """An empty clone has no branch name yet; that is not a detached HEAD."""
    assert branch_is_acceptable("", in_ci=False) is True


def test_detached_head_fails_locally() -> None:
    assert branch_is_acceptable("HEAD", in_ci=False) is False


def test_detached_head_passes_in_ci() -> None:
    assert branch_is_acceptable("HEAD", in_ci=True) is True


# --------------------------------------------------------------------------
# Runner detection
# --------------------------------------------------------------------------


def test_ci_is_false_without_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert _is_ci() is False


@pytest.mark.parametrize("variable", ["CI", "GITHUB_ACTIONS"])
def test_ci_is_true_when_a_runner_exports_its_flag(
    monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv(variable, "true")
    assert _is_ci() is True


def test_ci_flag_is_read_case_insensitively(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("CI", "TRUE")
    assert _is_ci() is True


# --------------------------------------------------------------------------
# The gate as ``_git`` reports it
# --------------------------------------------------------------------------


def _fake_git(branch: str) -> Any:
    """A ``subprocess.run`` stand-in for a detached checkout at ``branch``."""

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "git", f"unexpected command: {cmd}"
        if cmd[1] == "symbolic-ref":
            return subprocess.CompletedProcess(cmd, 1, "", "not a symbolic ref")
        if cmd[1] == "rev-parse" and cmd[2] == "--abbrev-ref":
            return subprocess.CompletedProcess(cmd, 0, f"{branch}\n", "")
        if cmd[1] == "rev-parse":
            return subprocess.CompletedProcess(cmd, 0, ".git\n", "")
        if cmd[1] == "check-ignore":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"unexpected git call: {cmd}")

    return run


def _branch_check(branch: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(verify_environment.subprocess, "run", _fake_git(branch))
    checks = {check.name: check for check in verify_environment._git()}
    assert BRANCH_CHECK in checks
    return checks[BRANCH_CHECK]


def test_detached_head_fails_the_gate_on_a_laptop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    check = _branch_check("HEAD", monkeypatch)
    assert check.ok is False
    assert "detached" in check.detail
    assert check.fix


def test_detached_head_passes_the_gate_on_a_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")
    check = _branch_check("HEAD", monkeypatch)
    assert check.ok is True
    assert "expected on CI" in check.detail


def test_named_branch_passes_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    check = _branch_check("feat/test", monkeypatch)
    assert check.ok is True
    assert check.detail == "HEAD -> feat/test"
