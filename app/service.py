"""Transport-neutral clinical service.

`ClinicalService` is what the API, the CLI and the Streamlit UI all depend on.
Nothing above this layer knows whether answers came from fixtures or Postgres,
which is the whole point: Phase 1 and Phase 2 add implementations, not call
sites.

The Phase 0 idempotency ledger is **in-process**. The durable counterpart is
already modelled in ``app/data/models.py`` and lands in Phase 3; the replay and
conflict semantics below are the ones that survive that move.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.agent.graph import run_query
from app.agent.policy import DISCLAIMER
from app.auth import issue_session, new_answer_id, new_session_id, resolve_principal
from app.config import ClinovaError, PhaseBoundaryError, Settings, get_settings
from app.contracts import (
    AuthSession,
    ChatResponse,
    ModeBanner,
    SessionRecord,
    Usage,
    utc_now_iso,
)
from app.data.ingestion import FixtureCorpus, FixtureError, load_fixture_corpus
from app.telemetry import UsageCounter, get_logger

logger = get_logger("service")


class MissingIdempotencyKey(ClinovaError):
    """`POST /v1/chat` was called without an Idempotency-Key header."""

    code = "idempotency_key_required"
    http_status = 400


class IdempotencyConflict(ClinovaError):
    """The key was reused with a different request body."""

    code = "idempotency_conflict"
    http_status = 409


class UnknownSession(ClinovaError):
    """No session with that id exists in this process."""

    code = "session_not_found"
    http_status = 404


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class Readiness:
    ready: bool
    checks: list[ReadinessCheck]
    corpus: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "checks": [
                {"name": item.name, "ok": item.ok, "detail": item.detail} for item in self.checks
            ],
            "corpus": self.corpus,
        }


class ClinicalService(Protocol):
    """The surface every implementation must provide."""

    def readiness(self) -> Readiness: ...
    def describe_mode(self) -> ModeBanner: ...

    def create_session(self) -> SessionRecord: ...

    def get_session(self, session_id: str) -> SessionRecord: ...

    def chat(
        self,
        *,
        session_id: str | None,
        message: str,
        top_k: int = 4,
        idempotency_key: str | None = None,
    ) -> ChatResponse: ...

    def auth_session(self, principal_hint: str | None = None) -> AuthSession: ...

    def stats(self) -> dict[str, Any]: ...

    def usage(self) -> dict[str, Any]: ...


@dataclass
class _LedgerEntry:
    request_hash: str
    response: ChatResponse


class FixtureService:
    """Answers from the bundled T2D corpus. No network, no model, no database."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.require_supported_mode()
        fixtures_dir: Path = self.settings.fixtures_dir
        self._lock = threading.Lock()
        self._corpus: FixtureCorpus | None = None
        self._load_error: str | None = None
        self._sessions: dict[str, SessionRecord] = {}
        self._ledger: dict[str, _LedgerEntry] = {}
        self._counters = UsageCounter()
        try:
            self._corpus = load_fixture_corpus(fixtures_dir)
        except (FixtureError, OSError) as exc:
            self._load_error = str(exc)
            logger.warning("fixture corpus failed to load: %s", exc)

    # -- lifecycle ----------------------------------------------------------

    @property
    def corpus(self) -> FixtureCorpus:
        if self._corpus is None:
            raise FixtureError(f"fixture corpus unavailable: {self._load_error or 'not loaded'}")
        return self._corpus

    def readiness(self) -> Readiness:
        """Revalidate the corpus. Drives `GET /health/ready`."""
        checks: list[ReadinessCheck] = []
        try:
            corpus = load_fixture_corpus(self.settings.fixtures_dir)
            checks.append(ReadinessCheck("manifest", True, corpus.manifest.corpus_id))
            checks.append(
                ReadinessCheck(
                    "records",
                    True,
                    f"{corpus.study_count} studies + {corpus.label_count} labels",
                )
            )
            checks.append(
                ReadinessCheck(
                    "provenance",
                    all(record.outcome_summary is None for record in corpus.studies),
                    "no study carries an outcome summary",
                )
            )
            checks.append(
                ReadinessCheck(
                    "synthetic_marking",
                    all(record.is_synthetic for record in corpus.studies)
                    and all(record.is_synthetic for record in corpus.labels),
                    "every record declares is_synthetic",
                )
            )
            with self._lock:
                self._corpus = corpus
                self._load_error = None
            return Readiness(True, checks, corpus.stats())
        except (FixtureError, OSError) as exc:
            self._load_error = str(exc)
            checks.append(ReadinessCheck("fixture_load", False, str(exc)[:400]))
            return Readiness(False, checks, {})

    def describe_mode(self) -> ModeBanner:
        corpus_class = (
            self.corpus.manifest.corpus_class if self._corpus is not None else "unavailable"
        )
        return ModeBanner(
            app_mode=self.settings.app_mode,
            label=(
                "FIXTURE DATA - synthetic curated corpus, not live sources and not "
                "authoritative clinical evidence"
            ),
            authoritative=False,
            corpus_class=corpus_class,
        )

    # -- sessions -----------------------------------------------------------

    def create_session(self) -> SessionRecord:
        with self._lock:
            session = SessionRecord(
                session_id=new_session_id(),
                created_at=utc_now_iso(),
                app_mode=self.settings.app_mode,
            )
            self._sessions[session.session_id] = session
        logger.info("session created", extra={"session_id": session.session_id})
        return session

    def get_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            known = self._sessions.get(session_id)
        if known is None:
            raise UnknownSession(f"no session {session_id!r} in this process")
        return known

    def auth_session(self, principal_hint: str | None = None) -> AuthSession:
        return issue_session(principal_hint or resolve_principal(None).split(":")[0])

    # -- chat ---------------------------------------------------------------

    def chat(
        self,
        *,
        session_id: str | None,
        message: str,
        top_k: int = 4,
        idempotency_key: str | None = None,
    ) -> ChatResponse:
        """Grounded answer plus citations, with idempotent replay semantics."""
        if not idempotency_key or not idempotency_key.strip():
            raise MissingIdempotencyKey("Idempotency-Key header is required for /v1/chat")

        request_hash = _hash_request(session_id, message, top_k)
        with self._lock:
            entry = self._ledger.get(idempotency_key)
            if entry is not None:
                if entry.request_hash != request_hash:
                    self._counters.conflicts += 1
                    raise IdempotencyConflict(
                        f"Idempotency-Key {idempotency_key!r} was already used with a "
                        "different request body"
                    )
                self._counters.replays += 1
                logger.info("idempotent replay", extra={"key_hash": entry.request_hash[:12]})
                return entry.response.model_copy(update={"replayed": True})

            record = self._resolve_session(session_id)
            outcome = run_query(self.corpus, message, top_k=top_k)
            response = ChatResponse(
                answer_id=new_answer_id(),
                session_id=record.session_id,
                answer=outcome.answer,
                citations=outcome.citations,
                mode_banner=self.describe_mode(),
                disclaimer=DISCLAIMER,
                grounded_on="none" if outcome.refused else outcome.grounded_on,
                refused=outcome.refused,
                refusal_reasons=outcome.refusal_reasons,
                replayed=False,
                steps_used=outcome.steps_used,
                usage=Usage(
                    prompt_chars=outcome.prompt_chars,
                    completion_chars=outcome.completion_chars,
                    retrieved_chars=outcome.retrieved_chars,
                ),
            )
            self._sessions[record.session_id] = record.model_copy(
                update={"last_answer_id": response.answer_id}
            )
            self._ledger[idempotency_key] = _LedgerEntry(request_hash, response)
            self._counters.record_chat(
                outcome.prompt_chars,
                outcome.completion_chars,
                outcome.retrieved_chars,
                outcome.refused,
            )
        logger.info(
            "chat served",
            extra={
                "session_id": record.session_id,
                "citations": len(outcome.citations),
                "refused": outcome.refused,
                "steps": outcome.steps_used,
            },
        )
        return response

    def _resolve_session(self, session_id: str | None) -> SessionRecord:
        """Return the named session, or create one when the caller omits it.

        Caller must hold ``self._lock``; ``threading.Lock`` is not reentrant.
        """
        if session_id is None:
            created = SessionRecord(
                session_id=new_session_id(),
                created_at=utc_now_iso(),
                app_mode=self.settings.app_mode,
            )
            self._sessions[created.session_id] = created
            return created
        known = self._sessions.get(session_id)
        if known is None:
            raise UnknownSession(f"no session {session_id!r} in this process")
        return known.model_copy(
            update={"message_count": known.message_count + 1, "last_answer_id": None}
        )

    # -- introspection ------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "app_mode": self.settings.app_mode,
                "fixtures_dir": str(self.settings.fixtures_dir),
                "corpus_loaded": self._corpus is not None,
                "load_error": self._load_error,
                "sessions": len(self._sessions),
                "idempotency_keys": len(self._ledger),
                "ledger_backend": "in-process (durable Postgres ledger is Phase 3)",
                "usage": self._counters.snapshot(),
                "corpus": self.corpus.stats() if self._corpus is not None else {},
            }

    def usage(self) -> dict[str, Any]:
        with self._lock:
            return self._counters.snapshot()


class StagingService:
    """Placeholder for the Phase 1 read-only mirror of production data."""

    def __init__(self, settings: Settings | None = None) -> None:
        raise PhaseBoundaryError(1, "APP_MODE=staging")


class LiveService:
    """Placeholder for the Phase 2 live-source, live-model service."""

    def __init__(self, settings: Settings | None = None) -> None:
        raise PhaseBoundaryError(2, "APP_MODE=live")


def get_service(settings: Settings | None = None) -> ClinicalService:
    """Build the service for the configured mode.

    Fixture mode is the only one Phase 0 can construct; the others refuse with a
    phase pointer instead of returning a half-real object.
    """
    resolved = settings or get_settings()
    resolved.require_supported_mode()
    return FixtureService(resolved)


def _hash_request(session_id: str | None, message: str, top_k: int) -> str:
    """Canonicalise the body so semantically identical requests hash alike."""
    payload = f"{session_id or ''}|{message.strip()}|{top_k}".encode()
    return hashlib.sha256(payload).hexdigest()
