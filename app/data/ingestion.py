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
# Phase 1 pipeline contract
# --------------------------------------------------------------------------


class IngestionPipeline:
    """Bronze -> Silver -> Gold orchestration. Implemented in Phase 1.

    The Phase 1 CLI must be idempotent: re-running over an unchanged snapshot is
    a no-op, which is what ``content_sha256`` above exists to support.
    """

    def __init__(self, source: str) -> None:
        self.source = source

    def bronze(self, payload: bytes | str) -> RawSnapshot:
        raise PhaseBoundaryError(1, "bronze snapshot storage")

    def silver(self, snapshot: RawSnapshot) -> list[dict[str, Any]]:
        raise PhaseBoundaryError(1, "silver normalisation")

    def gold(self, rows: list[dict[str, Any]]) -> list[Chunk]:
        raise PhaseBoundaryError(1, "gold projection")
