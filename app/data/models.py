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


# --------------------------------------------------------------------------
# Phase 1 medallion layers — dedicated Postgres schemas
#   bronze.*  raw provider payloads
#   silver.*  extracted + curated (+ quarantine)
#   gold.*    retrieval chunks
# --------------------------------------------------------------------------

SCHEMA_BRONZE = "bronze"
SCHEMA_SILVER = "silver"
SCHEMA_GOLD = "gold"


class BronzeSnapshotRow(Base):
    """Verbatim provider payload, content-addressed for idempotent re-runs."""

    __tablename__ = "snapshots"
    __table_args__ = (
        UniqueConstraint("source", "sha256", name="uq_bronze_source_sha"),
        Index("ix_bronze_fetched_at", "fetched_at"),
        {"schema": SCHEMA_BRONZE},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(64), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    payload_json: Mapped[str] = mapped_column(Text)


class ExtractedStudyRow(Base):
    """Pre-gate Silver: flattened ClinicalTrials.gov fields, checks not applied."""

    __tablename__ = "extracted_studies"
    __table_args__ = (
        UniqueConstraint("bronze_sha256", "record_ordinal", name="uq_extracted_study_bronze_ord"),
        Index("ix_extracted_studies_study_id", "study_id"),
        {"schema": SCHEMA_SILVER},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bronze_sha256: Mapped[str] = mapped_column(String(64), index=True)
    record_ordinal: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(64), default="clinicaltrials_gov_v2")
    study_id: Mapped[str] = mapped_column(String(64), default="")
    evidence_id: Mapped[str] = mapped_column(String(80), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    condition: Mapped[str] = mapped_column(String(256), default="")
    condition_raw: Mapped[str] = mapped_column(Text, default="")
    intervention: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    eligibility: Mapped[str] = mapped_column(Text, default="")
    phase: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(64), default="")
    sponsor: Mapped[str | None] = mapped_column(String(512), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    has_results: Mapped[int] = mapped_column(Integer, default=0)
    extract_ok: Mapped[int] = mapped_column(Integer, default=1)
    extract_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_json: Mapped[str] = mapped_column(Text, default="{}")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ExtractedLabelRow(Base):
    """Pre-gate Silver: flattened openFDA label fields, checks not applied."""

    __tablename__ = "extracted_labels"
    __table_args__ = (
        UniqueConstraint("bronze_sha256", "record_ordinal", name="uq_extracted_label_bronze_ord"),
        Index("ix_extracted_labels_set_id", "set_id"),
        Index("ix_extracted_labels_drug_name", "drug_name"),
        {"schema": SCHEMA_SILVER},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bronze_sha256: Mapped[str] = mapped_column(String(64), index=True)
    record_ordinal: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(64), default="openfda_labels")
    set_id: Mapped[str] = mapped_column(String(64), default="")
    evidence_id: Mapped[str] = mapped_column(String(80), default="")
    drug_name: Mapped[str] = mapped_column(String(256), default="")
    indication_class: Mapped[str] = mapped_column(String(64), default="type_2_diabetes")
    indications_and_usage: Mapped[str] = mapped_column(Text, default="")
    warnings: Mapped[str] = mapped_column(Text, default="")
    mechanism_of_action: Mapped[str] = mapped_column(Text, default="")
    dosage_form: Mapped[str] = mapped_column(Text, default="")
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    extract_ok: Mapped[int] = mapped_column(Integer, default=1)
    extract_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_json: Mapped[str] = mapped_column(Text, default="{}")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StudyEvidenceRow(Base):
    """Curated Silver study row — validation gates have passed."""

    __tablename__ = "studies"
    __table_args__ = (
        Index("ix_studies_condition", "condition"),
        {"schema": SCHEMA_SILVER},
    )

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    study_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(1024))
    condition: Mapped[str] = mapped_column(String(128))
    intervention: Mapped[str] = mapped_column(String(512))
    phase: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(64), default="not_evaluated")
    sponsor: Mapped[str | None] = mapped_column(String(512), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str] = mapped_column(Text)
    eligibility: Mapped[str] = mapped_column(Text, default="")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    results_provenance: Mapped[str] = mapped_column(String(32), default="live_pending")
    outcome_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(64))
    is_synthetic: Mapped[int] = mapped_column(Integer, default=0)
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), index=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class LabelEvidenceRow(Base):
    """Curated Silver drug-label row — validation gates have passed."""

    __tablename__ = "labels"
    __table_args__ = ({"schema": SCHEMA_SILVER},)

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    set_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    drug_name: Mapped[str] = mapped_column(String(256), index=True)
    indication_class: Mapped[str] = mapped_column(String(64), default="type_2_diabetes")
    indications_and_usage: Mapped[str] = mapped_column(Text)
    warnings: Mapped[str] = mapped_column(Text)
    mechanism_of_action: Mapped[str] = mapped_column(Text, default="")
    dosage_form: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(64))
    is_synthetic: Mapped[int] = mapped_column(Integer, default=0)
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), index=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class QuarantineRow(Base):
    """Failed Silver validation: keep the payload, never guess a repair."""

    __tablename__ = "quarantine"
    __table_args__ = (
        Index("ix_quarantine_source_created", "source", "created_at"),
        {"schema": SCHEMA_SILVER},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(64))
    adapter_version: Mapped[str] = mapped_column(String(32), default="1")
    reason: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ChunkRow(Base):
    """Gold retrieval unit. Chunk ids are ``{doc_id}#{ordinal}``."""

    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_doc_id", "doc_id"),
        {"schema": SCHEMA_GOLD},
    )

    chunk_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(64))
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer, default=0)
    char_end: Mapped[int] = mapped_column(Integer, default=0)
    source_type: Mapped[str] = mapped_column(String(16))
    content_sha256: Mapped[str] = mapped_column(String(64), index=True)
