"""FastAPI surface.

Route set is exactly the Phase 0 contract, and every non-2xx response uses the
same ``ErrorEnvelope`` shape - including FastAPI's own validation failures, which
are rewritten so a client never has to parse two error formats.

    GET  /health/live
    GET  /health/ready
    POST /v1/auth/session
    POST /v1/sessions
    GET  /v1/sessions/{session_id}
    POST /v1/chat                 requires Idempotency-Key
    GET  /v1/reports              501
    POST /v1/reports              501
    GET  /v1/reports/{report_id}  501
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app import __version__
from app.auth import resolve_principal
from app.config import ClinovaError, PhaseBoundaryError, Settings, get_settings
from app.contracts import ChatRequest, ErrorDetail, ErrorEnvelope
from app.service import ClinicalService, get_service
from app.telemetry import RequestTimer, get_logger, new_request_id

logger = get_logger("api")

#: Header name is part of the contract; clients must supply it on /v1/chat.
IDEMPOTENCY_HEADER = "Idempotency-Key"


def create_app(
    service: ClinicalService | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    """Build the app. Tests inject a service pointed at a broken fixture dir."""
    resolved_settings = settings or get_settings()
    resolved_service = service or get_service(resolved_settings)

    application = FastAPI(
        title="Clinova AI",
        version=__version__,
        summary="Clinical Research & Drug Intelligence Agent - Phase 0 fixture mode",
        description=(
            "Serves answers from a bundled synthetic Type 2 Diabetes corpus. No live "
            "clinical API or model provider is contacted in Phase 0."
        ),
    )
    application.state.settings = resolved_settings
    application.state.service = resolved_service

    # -- errors -------------------------------------------------------------

    def envelope_response(status: int, detail: ErrorDetail) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content=ErrorEnvelope(error=detail).model_dump(mode="json"),
        )

    @application.exception_handler(ClinovaError)
    async def _clinova_error(request: Request, exc: ClinovaError) -> JSONResponse:
        phase = getattr(exc, "phase", None)
        return envelope_response(
            exc.http_status,
            ErrorDetail(
                code=exc.code,
                message=str(exc),
                phase=phase,
                request_id=getattr(request.state, "request_id", None),
            ),
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return envelope_response(
            400,
            ErrorDetail(
                code="request_invalid",
                message="request body or parameters failed validation",
                request_id=getattr(request.state, "request_id", None),
                details={"errors": _plain_errors(exc.errors())},
            ),
        )

    @application.exception_handler(ValidationError)
    async def _model_error(request: Request, exc: ValidationError) -> JSONResponse:
        return envelope_response(
            500,
            ErrorDetail(
                code="response_invalid",
                message="an internal contract failed to serialise",
                request_id=getattr(request.state, "request_id", None),
                details={"errors": _plain_errors(exc.errors())},
            ),
        )

    @application.exception_handler(PhaseBoundaryError)
    async def _boundary_error(request: Request, exc: PhaseBoundaryError) -> JSONResponse:
        return envelope_response(
            501,
            ErrorDetail(
                code=exc.code,
                message=str(exc),
                phase=exc.phase,
                request_id=getattr(request.state, "request_id", None),
            ),
        )

    @application.middleware("http")
    async def _request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.request_id = new_request_id()
        with RequestTimer() as timer:
            response = await call_next(request)
        response.headers["X-Request-Id"] = str(request.state.request_id)
        response.headers["X-Clinova-Mode"] = resolved_settings.app_mode
        if request.url.path.startswith("/v1"):
            logger.info(
                "request",
                extra={
                    "path": request.url.path,
                    "status": response.status_code,
                    "elapsed_ms": timer.elapsed_ms,
                },
            )
        return response

    # -- health -------------------------------------------------------------

    @application.get("/health/live")
    async def health_live() -> dict[str, Any]:
        """Liveness only: proves the process serves, says nothing about data."""
        return {
            "status": "alive",
            "service": "clinova-ai",
            "version": __version__,
            "app_mode": resolved_settings.app_mode,
        }

    @application.get("/health/ready")
    async def health_ready() -> JSONResponse:
        """200 when the fixtures and manifest validate, 503 otherwise."""
        state = resolved_service.readiness()
        payload = {
            "status": "ready" if state.ready else "not_ready",
            "app_mode": resolved_settings.app_mode,
            "checks": [asdict(item) for item in state.checks],
            "corpus": state.corpus,
        }
        if state.ready:
            return JSONResponse(status_code=200, content=payload)
        return JSONResponse(status_code=503, content=payload)

    # -- identity -----------------------------------------------------------

    @application.post("/v1/auth/session")
    async def create_auth_session(
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """Issue a dev principal. Local convenience, not production auth."""
        principal = resolve_principal(authorization)
        session = resolved_service.auth_session(principal)
        return session.model_dump(mode="json")

    # -- sessions -----------------------------------------------------------

    @application.post("/v1/sessions", status_code=201)
    async def create_session() -> dict[str, Any]:
        return resolved_service.create_session().model_dump(mode="json")

    @application.get("/v1/sessions/{session_id}")
    async def read_session(session_id: str) -> dict[str, Any]:
        return resolved_service.get_session(session_id).model_dump(mode="json")

    # -- chat ---------------------------------------------------------------

    @application.post("/v1/chat")
    async def chat(
        payload: ChatRequest,
        idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    ) -> dict[str, Any]:
        """Grounded answer with citations.

        Missing ``Idempotency-Key`` is a 400. Reusing a key with the same body
        replays the stored answer (200, ``replayed: true``); reusing it with a
        different body is a 409 rather than a silent second answer.
        """
        response = resolved_service.chat(
            session_id=payload.session_id,
            message=payload.message,
            top_k=payload.top_k,
            idempotency_key=idempotency_key,
        )
        return response.model_dump(mode="json")

    # -- reports (Phase 3) --------------------------------------------------

    @application.get("/v1/reports")
    @application.post("/v1/reports")
    @application.get("/v1/reports/{report_id}")
    async def reports_stub(report_id: str | None = None) -> None:
        raise PhaseBoundaryError(3, "report generation and reviewer approval")

    return application


def _plain_errors(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Reduce pydantic/FastAPI error dicts to JSON-safe summaries."""
    reduced: list[dict[str, Any]] = []
    for item in errors:
        reduced.append(
            {
                "loc": [str(part) for part in item.get("loc", [])],
                "type": str(item.get("type", "")),
                "message": str(item.get("msg", ""))[:300],
            }
        )
    return reduced


app = create_app()
