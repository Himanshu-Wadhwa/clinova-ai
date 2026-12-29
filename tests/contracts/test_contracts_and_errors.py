"""Phase 0 contract tests: schema surface, validators, error envelope.

These are the assertions that catch drift before a downstream phase inherits it:
the response shape clients parse, the closedness of every contract, and the three
provenance rules that keep the corpus from becoming a fabricated clinical claim.

Run: ``uv run pytest -q``
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import create_app
from app.config import Settings
from app.contracts import (
    MAX_MESSAGE_CHARS,
    MAX_QUOTE_CHARS,
    AuthSession,
    ChatRequest,
    ChatResponse,
    Chunk,
    DrugLabelRecord,
    ErrorEnvelope,
    EvidenceCitation,
    FixtureManifest,
    ModeBanner,
    SessionRecord,
    StudyRecord,
    ToolResult,
    contract_schemas,
    utc_now_iso,
)
from app.data.ingestion import FixtureError
from app.service import FixtureService

pytestmark = pytest.mark.contract

CONTRACT_NAMES = {
    "StudyRecord",
    "DrugLabelRecord",
    "LiveStudyRecord",
    "LiveDrugLabelRecord",
    "FixtureManifest",
    "EvidenceCitation",
    "Chunk",
    "ToolResult",
    "ChatRequest",
    "ChatResponse",
    "SessionRecord",
    "AuthSession",
    "ErrorEnvelope",
    "ModeBanner",
}

#: Response fields the demo, the UI and the eval harness all parse by name.
CHAT_RESPONSE_FIELDS = {
    "answer_id",
    "session_id",
    "answer",
    "citations",
    "mode_banner",
    "disclaimer",
    "grounded_on",
    "refused",
    "refusal_reasons",
    "replayed",
    "steps_used",
    "usage",
}


# --------------------------------------------------------------------------
# Schema surface
# --------------------------------------------------------------------------


def test_all_contracts_publish_a_json_schema() -> None:
    schemas = contract_schemas()
    assert set(schemas) == CONTRACT_NAMES
    for name, schema in schemas.items():
        assert schema["type"] == "object"
        assert schema["title"] == name


def test_public_contracts_are_closed_and_mostly_frozen() -> None:
    frozen = (
        StudyRecord,
        DrugLabelRecord,
        FixtureManifest,
        EvidenceCitation,
        Chunk,
        ChatResponse,
        SessionRecord,
        AuthSession,
        ErrorEnvelope,
        ModeBanner,
    )
    for model in frozen:
        assert model.model_config.get("extra") == "forbid", model.__name__
        assert model.model_config.get("frozen") is True, model.__name__
    # These two are mutated in place: the request body is validated then read,
    # and a tool envelope accumulates records while legs resolve.
    for model in (ChatRequest, ToolResult):
        assert model.model_config.get("extra") == "forbid"
        assert model.model_config.get("frozen") is not True


def test_chat_response_field_names_are_stable(service: FixtureService) -> None:
    response = service.chat(
        session_id=None, message="metformin warnings", idempotency_key="k-contract-shape"
    )
    assert set(response.model_dump(mode="json")) == CHAT_RESPONSE_FIELDS


def test_frozen_contract_rejects_mutation() -> None:
    citation = EvidenceCitation(evidence_id="X", source_type="study", title="T")
    with pytest.raises(ValidationError, match="frozen"):
        citation.title = "changed"  # type: ignore[misc]


def test_extra_fields_are_rejected_on_the_wire(client: object) -> None:
    response = client.post(  # type: ignore[attr-defined]
        "/v1/chat",
        json={"message": "metformin", "temperature": 0.9},
        headers={"Idempotency-Key": "k-extra"},
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "request_invalid"
    assert error["details"]["errors"][0]["type"] == "extra_forbidden"


# --------------------------------------------------------------------------
# Study provenance invariants
# --------------------------------------------------------------------------


def _study(**overrides: object) -> StudyRecord:
    base: dict[str, object] = {
        "evidence_id": "STD-T-1",
        "study_id": "MOCK-NCT-900001",
        "title": "Synthetic metformin scaffold",
        "condition": "type 2 diabetes",
        "intervention": "metformin",
        "description": "Scaffold record for retrieval tests only.",
    }
    return StudyRecord(**{**base, **overrides})  # type: ignore[arg-type]


def test_study_requires_the_mock_id_namespace() -> None:
    with pytest.raises(ValidationError, match="MOCK-NCT-"):
        _study(study_id="NCT00000001")


def test_unevaluated_study_may_not_carry_an_outcome() -> None:
    with pytest.raises(ValidationError, match="forbids an outcome_summary"):
        _study(outcome_summary="HbA1c fell 1.4 points.")
    # The only provenance that permits an outcome is a live pull, Phase 1+.
    assert _study(results_provenance="live_pending", outcome_summary="pending").outcome_summary


def test_study_must_declare_itself_synthetic() -> None:
    with pytest.raises(ValidationError, match="is_synthetic"):
        _study(is_synthetic=False)


def test_study_year_bounds_are_enforced() -> None:
    with pytest.raises(ValidationError):
        _study(start_year=1899)


def test_fixture_corpus_satisfies_every_study_rule(service: FixtureService) -> None:
    for study in service.corpus.studies:
        assert study.is_synthetic and study.outcome_summary is None
        assert study.source == "synthetic_curated"


# --------------------------------------------------------------------------
# Drug-label invariants
# --------------------------------------------------------------------------


def _label(**overrides: object) -> DrugLabelRecord:
    base: dict[str, object] = {
        "evidence_id": "LBL-T-1",
        "set_id": "SET-SYN-T-1",
        "drug_name": "testdrug",
        "indications_and_usage": "Adjunct to diet and exercise in type 2 diabetes.",
        "warnings": "Do not use when the label contraindicates it.",
    }
    return DrugLabelRecord(**{**base, **overrides})  # type: ignore[arg-type]


def test_label_source_is_pinned_to_the_synthetic_shape() -> None:
    assert _label().source == "synthetic_openfda_shape"
    with pytest.raises(ValidationError):
        _label(source="openfdA_live")


def test_label_must_be_marked_synthetic() -> None:
    with pytest.raises(ValidationError):
        _label(is_synthetic=False)


def test_label_requires_indication_and_warning_text() -> None:
    with pytest.raises(ValidationError):
        _label(warnings="")


# --------------------------------------------------------------------------
# Mode banner, citations, request bounds
# --------------------------------------------------------------------------


def test_only_live_may_claim_authoritative() -> None:
    with pytest.raises(ValidationError, match="authoritative"):
        ModeBanner(app_mode="fixture", label="x", authoritative=True)
    assert ModeBanner(app_mode="staging", label="x").authoritative is False


def test_citation_url_is_absent_by_design(service: FixtureService) -> None:
    response = service.chat(
        session_id=None, message="semaglutide warnings", idempotency_key="k-url"
    )
    assert response.citations
    for citation in response.citations:
        assert citation.url is None
        assert len(citation.quote) <= MAX_QUOTE_CHARS
        assert citation.locator == citation.evidence_id


def test_chat_request_bounds(service: FixtureService) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(message="   ")
    with pytest.raises(ValidationError):
        ChatRequest(message="x" * (MAX_MESSAGE_CHARS + 1))
    with pytest.raises(ValidationError):
        ChatRequest(message="metformin", top_k=0)
    with pytest.raises(ValidationError):
        ChatRequest(message="metformin", top_k=11)
    assert ChatRequest(message=" metformin ").message == " metformin "


def test_timestamps_carry_an_explicit_offset() -> None:
    stamp = utc_now_iso()
    assert stamp.endswith(("+00:00", "Z")) or "+00:00" in stamp


def test_auth_session_declares_itself_not_production_ready(client: object) -> None:
    response = client.post("/v1/auth/session")  # type: ignore[attr-defined]
    assert response.status_code == 200
    body = response.json()
    assert body["production_ready"] is False
    assert set(body) == {
        "token",
        "principal",
        "issued_at",
        "expires_in_seconds",
        "scopes",
        "production_ready",
    }


def test_session_record_shape_matches_contract(client: object) -> None:
    created = client.post("/v1/sessions")  # type: ignore[attr-defined]
    assert created.status_code == 201
    body = created.json()
    assert set(body) == set(SessionRecord.model_fields)
    fetched = client.get(f"/v1/sessions/{body['session_id']}")  # type: ignore[attr-defined]
    assert fetched.status_code == 200 and fetched.json() == body
    assert SessionRecord(**body).app_mode == "fixture"


# --------------------------------------------------------------------------
# Error envelope
# --------------------------------------------------------------------------


def test_every_error_route_returns_the_same_envelope(client: object) -> None:
    cases = [
        client.post("/v1/chat", json={"message": "metformin"}),  # type: ignore[attr-defined]
        client.get("/v1/sessions/ses_missing"),  # type: ignore[attr-defined]
        client.get("/v1/reports"),  # type: ignore[attr-defined]
        client.post("/v1/chat", json={"message": ""}, headers={"Idempotency-Key": "k-e"}),  # type: ignore[attr-defined]
        client.get("/v1/sessions/ses_missing;drop"),  # type: ignore[attr-defined]
    ]
    for response in cases:
        assert response.status_code in {400, 404, 501}, response.status_code
        assert set(response.json()) == {"error"}, response.json()
        ErrorEnvelope(**response.json())


def test_error_detail_keys_are_stable(client: object) -> None:
    body = client.get("/v1/reports").json()["error"]  # type: ignore[attr-defined]
    assert set(body) == set(ErrorEnvelope.model_fields["error"].annotation.model_fields)


def test_health_endpoints_never_use_the_error_envelope(client: object) -> None:
    for path in ("/health/live", "/health/ready"):
        response = client.get(path)
        assert response.status_code == 200
        assert "error" not in response.json()


def test_service_level_errors_map_to_http_status() -> None:
    from app.config import ClinovaError, PhaseBoundaryError
    from app.service import IdempotencyConflict, MissingIdempotencyKey, UnknownSession

    assert MissingIdempotencyKey.http_status == 400
    assert IdempotencyConflict.http_status == 409
    assert UnknownSession.http_status == 404
    assert PhaseBoundaryError(3, "x").http_status == 501
    assert ClinovaError.http_status == 500


def test_openapi_schema_is_served_for_clients(client: object) -> None:
    schema = client.get("/openapi.json").json()  # type: ignore[attr-defined]
    assert schema["info"]["version"]
    assert schema["paths"]["/v1/chat"]["post"]["parameters"][0]["name"] == "Idempotency-Key"


def test_broken_service_reports_unready_through_the_protocol(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, app_mode="fixture", fixtures_dir=tmp_path)
    broken = FixtureService(settings)
    assert broken.readiness().ready is False
    with pytest.raises(FixtureError):
        _ = broken.corpus
    with TestClient(create_app(broken, settings), raise_server_exceptions=False) as local:
        assert local.get("/health/ready").status_code == 503
        response = local.post(
            "/v1/chat",
            json={"message": "metformin"},
            headers={"Idempotency-Key": "k-broken"},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "fixture_invalid"
