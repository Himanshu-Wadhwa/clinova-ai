"""Database engine plumbing - created lazily, never on import.

Phase 0 defines this so that Phase 1 migrations and ingestion write against a
session factory that already exists, rather than retrofitting one. No Phase 0
test connects to a database, and ``get_engine`` refuses outright when no URL is
configured instead of guessing at one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import PhaseBoundaryError, get_settings

_ENGINE: Engine | None = None
_FACTORY: sessionmaker[Session] | None = None


def resolve_database_url(url: str | None = None) -> str:
    """Return a configured database URL or refuse with a phase pointer."""
    candidate = url if url is not None else get_settings().database_url
    if not candidate or not candidate.strip():
        raise PhaseBoundaryError(1, "database connection (DATABASE_URL is unset)")
    return candidate.strip()


def get_engine(url: str | None = None) -> Engine:
    """Build and memoise the engine. Requires ``[project.optional-dependencies].data``."""
    global _ENGINE, _FACTORY
    if _ENGINE is not None:
        return _ENGINE

    resolved = resolve_database_url(url)
    try:
        from sqlalchemy import create_engine
    except ImportError as exc:  # pragma: no cover - sqlalchemy is a core dep
        raise RuntimeError(f"SQLAlchemy unavailable: {exc}") from exc

    _ENGINE = create_engine(resolved, future=True, pool_pre_ping=True)
    _FACTORY = sessionmaker(bind=_ENGINE, expire_on_commit=False, future=True)
    return _ENGINE


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on error."""
    get_engine(url)
    assert _FACTORY is not None
    session = _FACTORY()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_engine() -> None:
    """Drop memoised engine state. Used by tests."""
    global _ENGINE, _FACTORY
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _FACTORY = None
