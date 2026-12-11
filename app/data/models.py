"""Relational schema for durable state.

Modelled now, migrated in Phase 1. Two deliberate omissions:

* **No vector column.** pgvector similarity belongs to Phase 2 and needs the
  ``data`` extra; declaring an untestable column would put unverifiable schema
  in front of a real Alembic revision.
* **No patient or PHI column anywhere.** These tables hold sessions, answers and
  citations about drugs and trials, never about an identified person.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base shared by ``migrations/env.py`` and the models."""


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    app_mode: Mapped[str] = mapped_column(String(16), default="fixture")
    principal: Mapped[str] = mapped_column(String(128), default="dev-principal")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    last_answer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    messages: Mapped[list[MessageRow]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class MessageRow(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_session_created", "session_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    answer_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.session_id"), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    reply: Mapped[str] = mapped_column(Text)
    refused: Mapped[int] = mapped_column(Integer, default=0)
    refusal_reasons: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0)
    completion_chars: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    session: Mapped[SessionRow] = relationship(back_populates="messages")
    citations: Mapped[list[EvidenceCitationRow]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class EvidenceCitationRow(Base):
    __tablename__ = "evidence_citations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    evidence_id: Mapped[str] = mapped_column(String(64), index=True)
    source_type: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(512))
    locator: Mapped[str | None] = mapped_column(String(256), nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    score: Mapped[float] = mapped_column(default=0.0)
    #: Null until a live adapter supplies a real source in Phase 1+.
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    message: Mapped[MessageRow] = relationship(back_populates="citations")


class ReportRow(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    body_json: Mapped[str] = mapped_column(Text, default="{}")
    reviewer: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IdempotencyLedgerRow(Base):
    """Durable counterpart to the in-process Phase 0 ledger.

    ``request_hash`` is what makes the 409 possible: a reused key whose body
    hashes differently is a conflict, not a replay.
    """

    __tablename__ = "idempotency_ledger"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_idempotency_key"),
        Index("ix_idempotency_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
