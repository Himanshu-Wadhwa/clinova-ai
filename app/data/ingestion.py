"""Fixture loading (implemented) and the Bronze/Silver/Gold contract (Phase 1).

``load_fixture_corpus`` is the only data path Phase 0 actually runs, and it is
strict: a malformed record fails the load with a message naming the file and
index, because ``/health/ready`` depends on that behaviour.

The layered-pipeline pieces below are interfaces plus the one pure function the
Phase 1 CLI will need for idempotency (content hashing). The transforms
themselves raise ``PhaseBoundaryError`` rather than pretending to work.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.config import ClinovaError, PhaseBoundaryError
from app.contracts import Chunk, DrugLabelRecord, FixtureManifest, StudyRecord
from app.retrieval.chunking import chunk_sections
from app.retrieval.hybrid import BM25Index

Layer = Literal["bronze", "silver", "gold"]


class FixtureError(ClinovaError):
    """Raised when the bundled corpus cannot be trusted."""

    code = "fixture_invalid"
    http_status = 503


@dataclass(frozen=True)
class RawSnapshot:
    """Bronze tier: exactly what a source returned, plus integrity metadata."""

    source: str
    fetched_at: str
    sha256: str
    payload: dict[str, Any] = field(default_factory=dict)


def content_sha256(payload: bytes | str) -> str:
    """Stable digest used to skip re-processing an unchanged payload."""
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    return hashlib.sha256(data).hexdigest()


@dataclass
class FixtureCorpus:
    """Validated in-memory view of the bundled T2D corpus."""

    manifest: FixtureManifest
    studies: list[StudyRecord]
    labels: list[DrugLabelRecord]
    checksums: dict[str, str]
    base_dir: Path
    _index: BM25Index | None = None
    _chunks: list[Chunk] | None = None

    @property
    def study_count(self) -> int:
        return len(self.studies)

    @property
    def label_count(self) -> int:
        return len(self.labels)

    def evidence_ids(self) -> set[str]:
        ids = {study.evidence_id for study in self.studies}
        ids |= {label.evidence_id for label in self.labels}
        return ids

    def lookup(self, evidence_id: str) -> StudyRecord | DrugLabelRecord | None:
        for study in self.studies:
            if study.evidence_id == evidence_id:
                return study
        for label in self.labels:
            if label.evidence_id == evidence_id:
                return label
        return None

    def chunks(self) -> list[Chunk]:
        if self._chunks is None:
            self._chunks = self._build_chunks()
        return self._chunks

    def index(self) -> BM25Index:
        if self._index is None:
            built = BM25Index()
            built.add_all(self.chunks())
            self._index = built
        return self._index

    def _build_chunks(self) -> list[Chunk]:
        out: list[Chunk] = []
        for study in self.studies:
            out.extend(
                chunk_sections(
                    study.evidence_id,
                    [
                        (study.title, study.description),
                        ("Eligibility", study.eligibility),
                        ("Intervention", study.intervention.replace("_", " ")),
                    ],
                    source_type="study",
                )
            )
        for label in self.labels:
            out.extend(
                chunk_sections(
                    label.evidence_id,
                    [
                        ("Indications and usage", label.indications_and_usage),
                        ("Warnings", label.warnings),
                        ("Mechanism of action", label.mechanism_of_action),
                    ],
                    source_type="drug_label",
                )
            )
        return out

    def stats(self) -> dict[str, Any]:
        return {
            "corpus_id": self.manifest.corpus_id,
            "version": self.manifest.version,
            "indication": self.manifest.indication,
            "studies": self.study_count,
            "labels": self.label_count,
            "chunks": len(self.chunks()),
            "avgdl": round(sum(len(c.text) for c in self.chunks()) / max(len(self.chunks()), 1), 1),
            "checksums": self.checksums,
        }


def _read_json(path: Path, *, what: str) -> Any:
    if not path.exists():
        raise FixtureError(f"{what} not found at {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FixtureError(f"{what} at {path} is not valid JSON: {exc}") from exc


def _load_models(raw: Any, path: Path, model: Any, what: str) -> list[Any]:
    if not isinstance(raw, list) or not raw:
        raise FixtureError(f"{what} at {path} must be a non-empty list")
    records: list[Any] = []
    for position, item in enumerate(raw):
        if not isinstance(item, dict):
            raise FixtureError(f"{what} at {path} entry {position} is not an object")
        try:
            records.append(model(**item))
        except Exception as exc:
            raise FixtureError(
                f"{what} at {path} entry {position} failed validation: {exc}"
            ) from exc
    return records


def load_fixture_corpus(base_dir: Path) -> FixtureCorpus:
    """Load, validate and index the bundled corpus."""
    manifest_path = base_dir / "manifest.json"
    studies_path = base_dir / "studies.json"
    labels_path = base_dir / "labels.json"

    manifest = FixtureManifest(**_read_json(manifest_path, what="manifest.json"))
    studies = _load_models(
        _read_json(studies_path, what="studies.json"), studies_path, StudyRecord, "studies.json"
    )
    labels = _load_models(
        _read_json(labels_path, what="labels.json"), labels_path, DrugLabelRecord, "labels.json"
    )

    declared = set(manifest.files.get("studies.json", []))
    actual = {study.evidence_id for study in studies}
    if declared != actual:
        raise FixtureError(
            f"manifest lists studies {sorted(declared)} but studies.json holds {sorted(actual)}"
        )
    declared_labels = set(manifest.files.get("labels.json", []))
    actual_labels = {label.evidence_id for label in labels}
    if declared_labels != actual_labels:
        raise FixtureError(
            f"manifest lists labels {sorted(declared_labels)} but labels.json holds "
            f"{sorted(actual_labels)}"
        )

    checksums = {
        path.name: content_sha256(path.read_bytes())
        for path in (manifest_path, studies_path, labels_path)
        if path.exists()
    }
    return FixtureCorpus(
        manifest=manifest,
        studies=list(studies),
        labels=list(labels),
        checksums=checksums,
        base_dir=base_dir,
    )


# --------------------------------------------------------------------------
# Phase 1 pipeline
# --------------------------------------------------------------------------


@dataclass
class IngestReport:
    source: str
    bronze_sha256: str
    bronze_reused: bool
    extracted_ok: int = 0
    silver_ok: int = 0
    silver_quarantined: int = 0
    gold_chunks: int = 0
    studies_upserted: int = 0
    labels_upserted: int = 0


class IngestionPipeline:
    """Bronze -> Silver -> Gold orchestration against Postgres.

    Idempotent by content hash: an unchanged Bronze snapshot yields zero new
    Silver/Gold rows on a second run.
    """

    def __init__(self, source: str) -> None:
        self.source = source
        self._last_quarantined = 0
        self._last_extracted_ok = 0

    def bronze(self, payload: bytes | str | dict[str, Any] | list[Any]) -> RawSnapshot:
        from datetime import UTC, datetime

        from app.contracts import utc_now_iso
        from app.data.adapters import dumps_canonical
        from app.data.db import session_scope
        from app.data.models import BronzeSnapshotRow

        if isinstance(payload, (dict, list)):
            raw_text = dumps_canonical(payload)
            parsed: dict[str, Any] | list[Any] = payload
        elif isinstance(payload, bytes):
            raw_text = payload.decode("utf-8")
            parsed = json.loads(raw_text)
        else:
            raw_text = payload
            parsed = json.loads(raw_text)

        digest = content_sha256(raw_text)
        fetched_at = utc_now_iso()
        snapshot = RawSnapshot(
            source=self.source,
            fetched_at=fetched_at,
            sha256=digest,
            payload=parsed if isinstance(parsed, dict) else {"items": parsed},
        )

        from sqlalchemy import select

        with session_scope() as session:
            existing = session.scalar(
                select(BronzeSnapshotRow).where(
                    BronzeSnapshotRow.source == self.source,
                    BronzeSnapshotRow.sha256 == digest,
                )
            )
            if existing is None:
                session.add(
                    BronzeSnapshotRow(
                        source=self.source,
                        sha256=digest,
                        fetched_at=datetime.now(UTC),
                        payload_json=raw_text,
                    )
                )
        return snapshot

    def silver(self, snapshot: RawSnapshot) -> list[dict[str, Any]]:
        """Extract every bronze item into extracted_*; gate only curated rows.

        1. ``extract()`` → always land in ``silver.extracted_studies`` /
           ``silver.extracted_labels`` (even when extraction fails — ``extract_ok=0``).
        2. ``normalize_live()`` → curated candidates for ``silver.studies`` /
           ``silver.labels``. Failures go to ``silver.quarantine``.
        """
        from app.data.adapters import ClinicalTrialsGovV2Adapter, OpenFdaAdapter

        items = self._iter_bronze_items(snapshot)
        curated: list[dict[str, Any]] = []
        quarantined = 0
        extracted_ok = 0

        if self.source == ClinicalTrialsGovV2Adapter.source:
            adapter: ClinicalTrialsGovV2Adapter | OpenFdaAdapter = ClinicalTrialsGovV2Adapter()
            kind = "study"
        elif self.source == OpenFdaAdapter.source:
            adapter = OpenFdaAdapter()
            kind = "label"
        else:
            raise PhaseBoundaryError(1, f"unknown ingest source {self.source}")

        for ordinal, item in enumerate(items):
            extracted: dict[str, Any] = {}
            extract_error: str | None = None
            try:
                extracted = adapter.extract(item)
                extracted_ok += 1
            except Exception as exc:
                extract_error = str(exc)
                quarantined += 1
                self._quarantine(item, f"extract failed: {exc}")

            self._persist_extract(
                kind=kind,
                bronze_sha256=snapshot.sha256,
                ordinal=ordinal,
                extracted=extracted,
                extract_error=extract_error,
            )

            if extract_error is not None:
                continue

            try:
                record = adapter.normalize_live(extracted)
                curated.append(record.model_dump())
            except Exception as exc:
                quarantined += 1
                self._quarantine(item, f"curated validation failed: {exc}")

        self._last_quarantined = quarantined
        self._last_extracted_ok = extracted_ok
        return curated

    def gold(self, rows: list[dict[str, Any]]) -> list[Chunk]:
        """Persist curated Silver rows and project Gold chunks."""
        from app.data.db import session_scope
        from app.data.models import ChunkRow, LabelEvidenceRow, StudyEvidenceRow

        chunks: list[Chunk] = []
        with session_scope() as session:
            for row in rows:
                if "study_id" in row:
                    chunks.extend(self._upsert_study(session, row, StudyEvidenceRow, ChunkRow))
                elif "set_id" in row:
                    chunks.extend(self._upsert_label(session, row, LabelEvidenceRow, ChunkRow))
        return chunks

    def run(self, fetched: list[dict[str, Any]] | dict[str, Any]) -> IngestReport:
        """Fetch payload already in hand → Bronze → Silver → Gold."""
        from sqlalchemy import func, select

        from app.data.adapters import ClinicalTrialsGovV2Adapter, OpenFdaAdapter, dumps_canonical
        from app.data.db import session_scope
        from app.data.models import BronzeSnapshotRow, ExtractedLabelRow, ExtractedStudyRow

        raw_text = dumps_canonical(fetched)
        digest = content_sha256(raw_text)
        with session_scope() as session:
            existing = session.scalar(
                select(BronzeSnapshotRow).where(
                    BronzeSnapshotRow.source == self.source,
                    BronzeSnapshotRow.sha256 == digest,
                )
            )
            bronze_reused = existing is not None
            if self.source == ClinicalTrialsGovV2Adapter.source:
                extracted_count = session.scalar(
                    select(func.count())
                    .select_from(ExtractedStudyRow)
                    .where(ExtractedStudyRow.bronze_sha256 == digest)
                )
            elif self.source == OpenFdaAdapter.source:
                extracted_count = session.scalar(
                    select(func.count())
                    .select_from(ExtractedLabelRow)
                    .where(ExtractedLabelRow.bronze_sha256 == digest)
                )
            else:
                extracted_count = 0

        snapshot = self.bronze(fetched)
        # Skip only when bronze AND extracted silver already exist for this hash.
        if bronze_reused and int(extracted_count or 0) > 0:
            return IngestReport(
                source=self.source,
                bronze_sha256=digest,
                bronze_reused=True,
            )

        silver_rows = self.silver(snapshot)
        gold_chunks = self.gold(silver_rows)
        quarantined = int(getattr(self, "_last_quarantined", 0))
        extracted_ok = int(getattr(self, "_last_extracted_ok", 0))
        studies = sum(1 for row in silver_rows if "study_id" in row)
        labels = sum(1 for row in silver_rows if "set_id" in row)
        return IngestReport(
            source=self.source,
            bronze_sha256=digest,
            bronze_reused=False,
            extracted_ok=extracted_ok,
            silver_ok=len(silver_rows),
            silver_quarantined=quarantined,
            gold_chunks=len(gold_chunks),
            studies_upserted=studies,
            labels_upserted=labels,
        )

    def replay_quarantine(self) -> IngestReport:
        """Re-attempt Silver/Gold for every quarantine row of this source."""
        from sqlalchemy import select

        from app.data.db import session_scope
        from app.data.models import QuarantineRow

        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(QuarantineRow)
                    .where(QuarantineRow.source == self.source)
                    .order_by(QuarantineRow.id.asc())
                )
            )
            payloads = [json.loads(row.payload_json) for row in rows]
            for row in rows:
                session.delete(row)

        if not payloads:
            return IngestReport(source=self.source, bronze_sha256="", bronze_reused=True)
        return self.run(payloads)

    def _persist_extract(
        self,
        *,
        kind: str,
        bronze_sha256: str,
        ordinal: int,
        extracted: dict[str, Any],
        extract_error: str | None,
    ) -> None:
        from sqlalchemy import select

        from app.data.adapters import dumps_canonical
        from app.data.db import session_scope
        from app.data.models import ExtractedLabelRow, ExtractedStudyRow

        extract_ok = 0 if extract_error else 1
        payload_json = dumps_canonical(extracted) if extracted else "{}"

        with session_scope() as session:
            if kind == "study":
                existing_study = session.scalar(
                    select(ExtractedStudyRow).where(
                        ExtractedStudyRow.bronze_sha256 == bronze_sha256,
                        ExtractedStudyRow.record_ordinal == ordinal,
                    )
                )
                study_row = existing_study or ExtractedStudyRow(
                    bronze_sha256=bronze_sha256,
                    record_ordinal=ordinal,
                )
                study_row.source = self.source
                study_row.study_id = str(extracted.get("study_id") or "")
                study_row.evidence_id = str(extracted.get("evidence_id") or "")
                study_row.title = str(extracted.get("title") or "")
                study_row.condition = str(extracted.get("condition") or "")
                study_row.condition_raw = str(extracted.get("condition_raw") or "")
                study_row.intervention = str(extracted.get("intervention") or "")
                study_row.description = str(extracted.get("description") or "")
                study_row.eligibility = str(extracted.get("eligibility") or "")
                study_row.phase = extracted.get("phase")
                study_row.status = str(extracted.get("status") or "")
                study_row.sponsor = extracted.get("sponsor")
                study_row.start_year = extracted.get("start_year")
                study_row.completion_year = extracted.get("completion_year")
                study_row.source_url = extracted.get("source_url")
                study_row.has_results = 1 if extracted.get("has_results") else 0
                study_row.extract_ok = extract_ok
                study_row.extract_error = (extract_error or "")[:2000] or None
                study_row.extracted_json = payload_json
                session.add(study_row)
            else:
                existing_label = session.scalar(
                    select(ExtractedLabelRow).where(
                        ExtractedLabelRow.bronze_sha256 == bronze_sha256,
                        ExtractedLabelRow.record_ordinal == ordinal,
                    )
                )
                label_row = existing_label or ExtractedLabelRow(
                    bronze_sha256=bronze_sha256,
                    record_ordinal=ordinal,
                )
                label_row.source = self.source
                label_row.set_id = str(extracted.get("set_id") or "")
                label_row.evidence_id = str(extracted.get("evidence_id") or "")
                label_row.drug_name = str(extracted.get("drug_name") or "")
                label_row.indication_class = str(
                    extracted.get("indication_class") or "type_2_diabetes"
                )
                label_row.indications_and_usage = str(extracted.get("indications_and_usage") or "")
                label_row.warnings = str(extracted.get("warnings") or "")
                label_row.mechanism_of_action = str(extracted.get("mechanism_of_action") or "")
                label_row.dosage_form = str(extracted.get("dosage_form") or "")
                label_row.source_url = extracted.get("source_url")
                label_row.extract_ok = extract_ok
                label_row.extract_error = (extract_error or "")[:2000] or None
                label_row.extracted_json = payload_json
                session.add(label_row)

    def _quarantine(self, item: dict[str, Any], reason: str) -> None:
        from app.data.adapters import ADAPTER_VERSION, dumps_canonical
        from app.data.db import session_scope
        from app.data.models import QuarantineRow

        with session_scope() as session:
            session.add(
                QuarantineRow(
                    source=self.source,
                    adapter_version=ADAPTER_VERSION,
                    reason=reason[:2000],
                    payload_json=dumps_canonical(item),
                )
            )

    @staticmethod
    def _iter_bronze_items(snapshot: RawSnapshot) -> list[dict[str, Any]]:
        payload = snapshot.payload
        if "items" in payload and isinstance(payload["items"], list):
            return [item for item in payload["items"] if isinstance(item, dict)]
        if "studies" in payload and isinstance(payload["studies"], list):
            return [item for item in payload["studies"] if isinstance(item, dict)]
        if "results" in payload and isinstance(payload["results"], list):
            return [item for item in payload["results"] if isinstance(item, dict)]
        if payload.get("protocolSection"):
            return [payload]
        if payload.get("set_id"):
            return [payload]
        return []

    def _upsert_study(
        self, session: Any, row: dict[str, Any], study_cls: Any, chunk_cls: Any
    ) -> list[Chunk]:
        from sqlalchemy import delete

        digest = content_sha256(json.dumps(row, sort_keys=True))
        existing = session.get(study_cls, row["evidence_id"])
        if existing is not None and existing.content_sha256 == digest:
            return []
        tags = row.get("tags") or []
        session.merge(
            study_cls(
                evidence_id=row["evidence_id"],
                study_id=row["study_id"],
                title=row["title"],
                condition=row["condition"],
                intervention=row["intervention"],
                phase=row.get("phase"),
                status=str(row.get("status") or "live_pending"),
                sponsor=row.get("sponsor"),
                start_year=row.get("start_year"),
                completion_year=row.get("completion_year"),
                description=row["description"],
                eligibility=row.get("eligibility") or "",
                tags_json=json.dumps(tags),
                results_provenance=row.get("results_provenance") or "live_pending",
                outcome_summary=None,
                source=row.get("source") or self.source,
                is_synthetic=0 if not row.get("is_synthetic") else 1,
                source_url=row.get("source_url"),
                content_sha256=digest,
            )
        )
        session.execute(delete(chunk_cls).where(chunk_cls.doc_id == row["evidence_id"]))
        built = chunk_sections(
            row["evidence_id"],
            [
                (row["title"], row["description"]),
                ("Eligibility", row.get("eligibility") or ""),
                ("Intervention", str(row.get("intervention") or "").replace("_", " ")),
            ],
            source_type="study",
        )
        for chunk in built:
            session.add(
                chunk_cls(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    ordinal=chunk.ordinal,
                    text=chunk.text,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    source_type=chunk.source_type,
                    content_sha256=content_sha256(chunk.text),
                )
            )
        return built

    def _upsert_label(
        self, session: Any, row: dict[str, Any], label_cls: Any, chunk_cls: Any
    ) -> list[Chunk]:
        from sqlalchemy import delete

        digest = content_sha256(json.dumps(row, sort_keys=True))
        existing = session.get(label_cls, row["evidence_id"])
        if existing is not None and existing.content_sha256 == digest:
            return []
        session.merge(
            label_cls(
                evidence_id=row["evidence_id"],
                set_id=row["set_id"],
                drug_name=row["drug_name"],
                indication_class=row.get("indication_class") or "type_2_diabetes",
                indications_and_usage=row["indications_and_usage"],
                warnings=row["warnings"],
                mechanism_of_action=row.get("mechanism_of_action") or "",
                dosage_form=row.get("dosage_form") or "",
                source=row.get("source") or self.source,
                is_synthetic=0 if not row.get("is_synthetic") else 1,
                source_url=row.get("source_url"),
                content_sha256=digest,
            )
        )
        session.execute(delete(chunk_cls).where(chunk_cls.doc_id == row["evidence_id"]))
        built = chunk_sections(
            row["evidence_id"],
            [
                ("Indications and usage", row["indications_and_usage"]),
                ("Warnings", row["warnings"]),
                ("Mechanism of action", row.get("mechanism_of_action") or ""),
            ],
            source_type="drug_label",
        )
        for chunk in built:
            session.add(
                chunk_cls(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    ordinal=chunk.ordinal,
                    text=chunk.text,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    source_type=chunk.source_type,
                    content_sha256=content_sha256(chunk.text),
                )
            )
        return built
