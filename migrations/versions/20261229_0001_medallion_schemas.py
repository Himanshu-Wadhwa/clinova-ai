"""medallion bronze silver gold schemas

Revision ID: 20261229_0001
Revises:
Create Date: 2026-12-29

Single Phase 1 revision: dedicated Postgres schemas per layer and all ingest
tables. Replaces earlier public-schema revisions.

  bronze.snapshots
  silver.extracted_studies / extracted_labels / studies / labels / quarantine
  gold.chunks
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEGACY_PUBLIC_TABLES = (
    "bronze_snapshots",
    "extracted_studies",
    "extracted_labels",
    "studies",
    "labels",
    "chunks",
    "quarantine",
)


def upgrade() -> None:
    # Drop legacy public-schema ingest tables from earlier revisions if present.
    for table in _LEGACY_PUBLIC_TABLES:
        op.execute(sa.text(f"DROP TABLE IF EXISTS public.{table} CASCADE"))

    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS bronze"))
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS silver"))
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS gold"))

    op.create_table(
        "snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.UniqueConstraint("source", "sha256", name="uq_bronze_source_sha"),
        schema="bronze",
    )
    op.create_index("ix_bronze_snapshots_source", "snapshots", ["source"], schema="bronze")
    op.create_index("ix_bronze_fetched_at", "snapshots", ["fetched_at"], schema="bronze")

    op.create_table(
        "extracted_studies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bronze_sha256", sa.String(length=64), nullable=False),
        sa.Column("record_ordinal", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("study_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=80), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("condition", sa.String(length=256), nullable=False),
        sa.Column("condition_raw", sa.Text(), nullable=False),
        sa.Column("intervention", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("eligibility", sa.Text(), nullable=False),
        sa.Column("phase", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("sponsor", sa.String(length=512), nullable=True),
        sa.Column("start_year", sa.Integer(), nullable=True),
        sa.Column("completion_year", sa.Integer(), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("has_results", sa.Integer(), nullable=False),
        sa.Column("extract_ok", sa.Integer(), nullable=False),
        sa.Column("extract_error", sa.Text(), nullable=True),
        sa.Column("extracted_json", sa.Text(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "bronze_sha256", "record_ordinal", name="uq_extracted_study_bronze_ord"
        ),
        schema="silver",
    )
    op.create_index(
        "ix_extracted_studies_bronze_sha256",
        "extracted_studies",
        ["bronze_sha256"],
        schema="silver",
    )
    op.create_index(
        "ix_extracted_studies_study_id", "extracted_studies", ["study_id"], schema="silver"
    )

    op.create_table(
        "extracted_labels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bronze_sha256", sa.String(length=64), nullable=False),
        sa.Column("record_ordinal", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("set_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=80), nullable=False),
        sa.Column("drug_name", sa.String(length=256), nullable=False),
        sa.Column("indication_class", sa.String(length=64), nullable=False),
        sa.Column("indications_and_usage", sa.Text(), nullable=False),
        sa.Column("warnings", sa.Text(), nullable=False),
        sa.Column("mechanism_of_action", sa.Text(), nullable=False),
        sa.Column("dosage_form", sa.Text(), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("extract_ok", sa.Integer(), nullable=False),
        sa.Column("extract_error", sa.Text(), nullable=True),
        sa.Column("extracted_json", sa.Text(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "bronze_sha256", "record_ordinal", name="uq_extracted_label_bronze_ord"
        ),
        schema="silver",
    )
    op.create_index(
        "ix_extracted_labels_bronze_sha256",
        "extracted_labels",
        ["bronze_sha256"],
        schema="silver",
    )
    op.create_index("ix_extracted_labels_set_id", "extracted_labels", ["set_id"], schema="silver")
    op.create_index(
        "ix_extracted_labels_drug_name", "extracted_labels", ["drug_name"], schema="silver"
    )

    op.create_table(
        "studies",
        sa.Column("evidence_id", sa.String(length=64), primary_key=True),
        sa.Column("study_id", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("condition", sa.String(length=128), nullable=False),
        sa.Column("intervention", sa.String(length=512), nullable=False),
        sa.Column("phase", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("sponsor", sa.String(length=512), nullable=True),
        sa.Column("start_year", sa.Integer(), nullable=True),
        sa.Column("completion_year", sa.Integer(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("eligibility", sa.Text(), nullable=False),
        sa.Column("tags_json", sa.Text(), nullable=False),
        sa.Column("results_provenance", sa.String(length=32), nullable=False),
        sa.Column("outcome_summary", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("is_synthetic", sa.Integer(), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("study_id"),
        schema="silver",
    )
    op.create_index("ix_studies_study_id", "studies", ["study_id"], schema="silver")
    op.create_index("ix_studies_condition", "studies", ["condition"], schema="silver")
    op.create_index("ix_studies_content_sha256", "studies", ["content_sha256"], schema="silver")

    op.create_table(
        "labels",
        sa.Column("evidence_id", sa.String(length=64), primary_key=True),
        sa.Column("set_id", sa.String(length=64), nullable=False),
        sa.Column("drug_name", sa.String(length=256), nullable=False),
        sa.Column("indication_class", sa.String(length=64), nullable=False),
        sa.Column("indications_and_usage", sa.Text(), nullable=False),
        sa.Column("warnings", sa.Text(), nullable=False),
        sa.Column("mechanism_of_action", sa.Text(), nullable=False),
        sa.Column("dosage_form", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("is_synthetic", sa.Integer(), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("set_id"),
        schema="silver",
    )
    op.create_index("ix_labels_set_id", "labels", ["set_id"], schema="silver")
    op.create_index("ix_labels_drug_name", "labels", ["drug_name"], schema="silver")
    op.create_index("ix_labels_content_sha256", "labels", ["content_sha256"], schema="silver")

    op.create_table(
        "quarantine",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("adapter_version", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="silver",
    )
    op.create_index(
        "ix_quarantine_source_created",
        "quarantine",
        ["source", "created_at"],
        schema="silver",
    )

    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.String(length=80), primary_key=True),
        sa.Column("doc_id", sa.String(length=64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        schema="gold",
    )
    op.create_index("ix_chunks_doc_id", "chunks", ["doc_id"], schema="gold")
    op.create_index("ix_chunks_content_sha256", "chunks", ["content_sha256"], schema="gold")


def downgrade() -> None:
    op.drop_table("chunks", schema="gold")
    op.drop_table("quarantine", schema="silver")
    op.drop_table("labels", schema="silver")
    op.drop_table("studies", schema="silver")
    op.drop_table("extracted_labels", schema="silver")
    op.drop_table("extracted_studies", schema="silver")
    op.drop_table("snapshots", schema="bronze")
    op.execute(sa.text("DROP SCHEMA IF EXISTS gold CASCADE"))
    op.execute(sa.text("DROP SCHEMA IF EXISTS silver CASCADE"))
    op.execute(sa.text("DROP SCHEMA IF EXISTS bronze CASCADE"))
