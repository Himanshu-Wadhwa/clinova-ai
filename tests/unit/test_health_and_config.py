"""Phase 0 unit tests: config gating, health surface, CLI, error envelope.

Run: ``uv run pytest -q``
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import __version__
from app.cli import main as cli_main
from app.config import PhaseBoundaryError, Settings, get_settings, reset_settings_cache
from app.service import FixtureService

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


def test_default_settings_are_offline() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_mode == "fixture"
    assert settings.session_backend == "memory"
    assert settings.database_url == ""
    assert settings.is_fixture


def test_mode_and_level_are_normalised() -> None:
    settings = Settings(_env_file=None, app_mode="  FIXTURE ", log_level=" info ")
    assert settings.app_mode == "fixture"
    assert settings.log_level == "INFO"


def test_unknown_mode_is_rejected_by_validation() -> None:
    with pytest.raises(ValueError, match="app_mode"):
        Settings(_env_file=None, app_mode="production")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("mode", "phase"),
    [("staging", 1), ("live", 2)],
)
def test_deferred_modes_refuse_with_a_phase_pointer(mode: str, phase: int) -> None:
    settings = Settings(_env_file=None, app_mode=mode)  # type: ignore[arg-type]
    with pytest.raises(PhaseBoundaryError) as excinfo:
        settings.require_supported_mode()
    assert excinfo.value.phase == phase
    assert excinfo.value.http_status == 501
    assert excinfo.value.code == "phase_not_implemented"
    assert f"Phase {phase}" in str(excinfo.value)


def test_settings_cache_is_resettable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    reset_settings_cache()
    cached = get_settings()
    assert cached.log_level == "WARNING"
    assert get_settings() is cached, "settings should be memoised between calls"

    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert get_settings().log_level == "WARNING", "cache must still be in effect"
    reset_settings_cache()
    assert get_settings().log_level == "DEBUG"


def test_fixtures_dir_is_resolved_and_absolute() -> None:
    settings = Settings(_env_file=None, fixtures_dir="fixtures")
    assert Path(settings.fixtures_dir).is_absolute()


# --------------------------------------------------------------------------
# Health surface
# --------------------------------------------------------------------------


def test_live_is_independent_of_data(client: object) -> None:
    response = client.get("/health/live")  # type: ignore[attr-defined]
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "alive",
        "service": "clinova-ai",
        "version": __version__,
        "app_mode": "fixture",
    }


def test_ready_passes_every_check(client: object) -> None:
    response = client.get("/health/ready")  # type: ignore[attr-defined]
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    names = {check["name"] for check in body["checks"]}
    assert names == {"manifest", "records", "provenance", "synthetic_marking"}
    assert all(check["ok"] for check in body["checks"])
    assert body["corpus"]["studies"] == 6
    assert body["corpus"]["labels"] == 2


@pytest.mark.parametrize(
    ("path", "verb"),
    [
        ("/health/live", "get"),
        ("/health/ready", "get"),
        ("/v1/sessions", "post"),
        ("/v1/chat", "post"),
        ("/v1/reports", "get"),
    ],
)
def test_mode_and_request_id_headers_are_always_present(
    client: object, path: str, verb: str
) -> None:
    """Every response, success or failure, identifies the mode and request."""
    response = getattr(client, verb)(path)
    assert response.headers["X-Clinova-Mode"] == "fixture"
    assert response.headers["X-Request-Id"].startswith("req_")


def test_unreadable_corpus_turns_ready_red(tmp_path: Path) -> None:
    """A broken fixture directory must fail readiness, never answer confidently."""
    settings = Settings(_env_file=None, app_mode="fixture", fixtures_dir=tmp_path)
    broken = FixtureService(settings)
    from fastapi.testclient import TestClient

    from app.api import create_app

    with TestClient(create_app(broken, settings), raise_server_exceptions=False) as local:
        response = local.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"][0]["name"] == "fixture_load"
    assert body["checks"][0]["ok"] is False
    assert "manifest.json not found" in body["checks"][0]["detail"]


# --------------------------------------------------------------------------
# Error envelope
# --------------------------------------------------------------------------


def test_reports_are_explicit_unimplemented(client: object) -> None:
    for call in (
        client.get("/v1/reports"),  # type: ignore[attr-defined]
        client.post("/v1/reports", json={}),  # type: ignore[attr-defined]
        client.get("/v1/reports/rep_123"),  # type: ignore[attr-defined]
    ):
        assert call.status_code == 501
        error = call.json()["error"]
        assert error["code"] == "phase_not_implemented"
        assert error["phase"] == 3
        assert error["request_id"].startswith("req_")


def test_validation_failure_uses_the_same_envelope(client: object) -> None:
    response = client.post(  # type: ignore[attr-defined]
        "/v1/chat",
        json={"message": "", "top_k": 4},
        headers={"Idempotency-Key": "k-validation"},
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "request_invalid"
    assert error["details"]["errors"][0]["loc"] == ["body", "message"]
    assert set(error) == {"code", "message", "phase", "request_id", "details"}


def test_openapi_documents_the_contract_surface(client: object) -> None:
    schema = client.get("/openapi.json").json()  # type: ignore[attr-defined]
    assert set(schema["paths"]) == {
        "/health/live",
        "/health/ready",
        "/v1/auth/session",
        "/v1/sessions",
        "/v1/sessions/{session_id}",
        "/v1/chat",
        "/v1/reports",
        "/v1/reports/{report_id}",
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def test_cli_info_reports_phase_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["info"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["phase"] == 0
    assert payload["app_mode"] == "fixture"
    assert payload["database_url_configured"] is False
    assert payload["service"]["corpus_loaded"] is True


def test_cli_fixtures_stats(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["fixtures", "stats"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["corpus_id"] == "clinova-t2d-fixture"
    assert stats["studies"] == 6 and stats["labels"] == 2


def test_cli_ask_prints_citations(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["ask", "What does the metformin label say about warnings?"]) == 0
    out = capsys.readouterr().out
    assert "[FIXTURE]" in out
    assert "Not medical advice" in out
    assert "citations:" in out


def test_cli_ask_json_is_a_valid_response_envelope(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["ask", "metformin trial", "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["mode_banner"]["app_mode"] == "fixture"
    assert body["mode_banner"]["authoritative"] is False


def test_cli_requires_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main([]) == 2
    assert "usage: clinova" in capsys.readouterr().out
