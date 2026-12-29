"""Typed, frozen data contracts shared by the API, service, tools and fixtures.

These models are the repository's single source of truth for shape. Two
invariants are enforced here rather than merely documented, because violating
them is the fastest way to turn a demo into a fabricated clinical claim:

1. A study whose results are ``not_evaluated`` must not carry an outcome text.
2. A synthetic drug-label record must announce itself as synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SOURCE_TYPES = ("study", "drug_label")

MAX_QUOTE_CHARS = 480
MAX_MESSAGE_CHARS = 2000


def utc_now_iso() -> str:
    """Wall-clock timestamp in UTC, ISO-8601 with an explicit offset."""
    return datetime.now(UTC).isoformat(timespec="seconds")


class _Frozen(BaseModel):
    """Immutable, closed-shape base for every contract."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class _Closed(BaseModel):
    """Mutable but closed-shape base (used for things we increment in place)."""

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------
# Grounding metadata
# --------------------------------------------------------------------------


class ModeBanner(_Frozen):
    """Always attached to an answer so the corpus class can never be ambiguous."""

    app_mode: Literal["fixture", "staging", "live"]
    label: str
    authoritative: bool = False
    corpus_class: str = "synthetic_curated"

    @model_validator(mode="after")
    def _live_is_authoritative(self) -> ModeBanner:
        if self.app_mode != "live" and self.authoritative:
            raise ValueError("only a live corpus may be marked authoritative")
        return self


class Usage(_Frozen):
    """Cheap deterministic counters. Model token telemetry arrives in Phase 3."""

    prompt_chars: int = Field(default=0, ge=0)
    completion_chars: int = Field(default=0, ge=0)
    retrieved_chars: int = Field(default=0, ge=0)


# --------------------------------------------------------------------------
# Corpus records
# --------------------------------------------------------------------------

ResultsProvenance = Literal["not_evaluated", "live_pending"]


class StudyRecord(_Frozen):
    """A curated, explicitly non-authoritative clinical study scaffold.

    ``MOCK-NCT-*`` ids live in a namespace that cannot collide with a real
    ClinicalTrials.gov identifier, and ``outcome_summary`` is pinned to ``None``
    while provenance says the study was never evaluated.
    """

    evidence_id: str = Field(min_length=1)
    study_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    condition: str = Field(min_length=1)
    intervention: str = Field(min_length=1)
    phase: str | None = None
    status: str = "not_evaluated"
    sponsor: str | None = None
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    completion_year: int | None = Field(default=None, ge=1900, le=2100)
    description: str = Field(min_length=1)
    eligibility: str = ""
    tags: list[str] = Field(default_factory=list)
    results_provenance: ResultsProvenance = "not_evaluated"
    outcome_summary: str | None = None
    source: str = "synthetic_curated"
    is_synthetic: bool = True

    @field_validator("study_id")
    @classmethod
    def _mock_namespace(cls, value: str) -> str:
        if not value.startswith("MOCK-NCT-"):
            raise ValueError(
                "fixture study ids must use the MOCK-NCT- namespace so they "
                "can never be mistaken for a registered ClinicalTrials.gov id"
            )
        return value

    @field_validator("is_synthetic")
    @classmethod
    def _must_be_synthetic(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Phase 0 study records must declare is_synthetic=true")
        return value

    @model_validator(mode="after")
    def _unevaluated_has_no_outcome(self) -> StudyRecord:
        if self.results_provenance == "not_evaluated" and self.outcome_summary is not None:
            raise ValueError(
                "results_provenance='not_evaluated' forbids an outcome_summary; "
                "fabricating a trial result is a Phase 0 non-goal"
            )
        return self


class DrugLabelRecord(_Frozen):
    """openFDA *shaped* drug label scaffolding for retrieval tests.

    Field names mirror the openFDA drug-label JSON shape so that the Phase 1
    adapter can populate the same contract, but the prose is authored for this
    repository and is not transcribed label copy.
    """

    evidence_id: str = Field(min_length=1)
    set_id: str = Field(min_length=1)
    drug_name: str = Field(min_length=1)
    indication_class: str = "type_2_diabetes"
    indications_and_usage: str = Field(min_length=1)
    warnings: str = Field(min_length=1)
    mechanism_of_action: str = ""
    dosage_form: str = ""
    source: Literal["synthetic_openfda_shape"] = "synthetic_openfda_shape"
    is_synthetic: Literal[True] = True
    ingested_at: str = Field(default_factory=utc_now_iso)


class LiveStudyRecord(_Frozen):
    """Registry study landed from ClinicalTrials.gov v2 (never MOCK-NCT)."""

    evidence_id: str = Field(min_length=1)
    study_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    condition: str = Field(min_length=1)
    intervention: str = Field(min_length=1)
    phase: str | None = None
    status: str = "live_pending"
    sponsor: str | None = None
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    completion_year: int | None = Field(default=None, ge=1900, le=2100)
    description: str = Field(min_length=1)
    eligibility: str = ""
    tags: list[str] = Field(default_factory=list)
    results_provenance: ResultsProvenance = "live_pending"
    outcome_summary: str | None = None
    source: str = "clinicaltrials_gov_v2"
    is_synthetic: Literal[False] = False
    source_url: str | None = None

    @field_validator("study_id")
    @classmethod
    def _real_nct_namespace(cls, value: str) -> str:
        if not value.startswith("NCT"):
            raise ValueError("live study ids must be ClinicalTrials.gov NCT identifiers")
        if value.startswith("MOCK-NCT-"):
            raise ValueError("live studies must not use the MOCK-NCT- fixture namespace")
        return value

    @model_validator(mode="after")
    def _no_fabricated_outcome(self) -> LiveStudyRecord:
        if self.outcome_summary is not None:
            raise ValueError(
                "live ingest must not map outcome_summary until results are explicitly evaluated"
            )
        return self


class LiveDrugLabelRecord(_Frozen):
    """Drug label landed from a real openFDA fetch."""

    evidence_id: str = Field(min_length=1)
    set_id: str = Field(min_length=1)
    drug_name: str = Field(min_length=1)
    indication_class: str = "type_2_diabetes"
    indications_and_usage: str = Field(min_length=1)
    warnings: str = Field(min_length=1)
    mechanism_of_action: str = ""
    dosage_form: str = ""
    source: Literal["openfda_labels"] = "openfda_labels"
    is_synthetic: Literal[False] = False
    source_url: str | None = None
    ingested_at: str = Field(default_factory=utc_now_iso)


class FixtureManifest(_Frozen):
    """Self-describing header for the bundled corpus."""

    corpus_id: str
    version: str
    indication: str
    corpus_class: Literal["synthetic_curated"]
    authoritative: Literal[False]
    generated_on: str
    contains_phi: Literal[False]
    contains_real_trial_outcomes: Literal[False]
    files: dict[str, list[str]]
    notes: str = ""
    field_dictionary: dict[str, dict[str, str]] = Field(default_factory=dict)


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------


class EvidenceCitation(_Frozen):
    """Pointer from an answer back into the bundled corpus."""

    evidence_id: str
    source_type: Literal["study", "drug_label"]
    title: str
    locator: str = ""
    quote: str = Field(default="", max_length=MAX_QUOTE_CHARS)
    score: float = 0.0
    #: Deliberately absent in Phase 0: pointing at a URL we did not fetch would
    #: be a fabricated source. The live adapters fill this in Phase 1+.
    url: str | None = None


class Chunk(_Frozen):
    """A retrieval unit produced by app.retrieval.chunking."""

    chunk_id: str
    doc_id: str
    ordinal: int = Field(ge=0)
    text: str
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    source_type: Literal["study", "drug_label"] = "study"


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


class ToolResult(_Closed):
    """Uniform envelope for every tool call, including failures."""

    tool: str
    ok: bool = True
    records: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[EvidenceCitation] = Field(default_factory=list)
    #: Which retrieval legs actually contributed a result.
    legs_used: list[str] = Field(default_factory=list)
    #: Names of legs that were requested but are not implemented yet.
    legs_skipped: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    app_mode: str = "fixture"
    error: str | None = None


# --------------------------------------------------------------------------
# HTTP surface
# --------------------------------------------------------------------------


class ChatRequest(_Closed):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = None
    top_k: int = Field(default=4, ge=1, le=10)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must contain non-whitespace text")
        return value


class ChatResponse(_Frozen):
    answer_id: str
    session_id: str
    answer: str
    citations: list[EvidenceCitation] = Field(default_factory=list)
    mode_banner: ModeBanner
    disclaimer: str
    grounded_on: str = "fixture_corpus"
    refused: bool = False
    refusal_reasons: list[str] = Field(default_factory=list)
    replayed: bool = False
    steps_used: int = Field(default=0, ge=0)
    usage: Usage = Field(default_factory=Usage)


class SessionRecord(_Frozen):
    session_id: str
    created_at: str
    app_mode: str
    message_count: int = 0
    last_answer_id: str | None = None


class AuthSession(_Frozen):
    """Dev principal issued by ``POST /v1/auth/session``.

    This is convenience identity for a local demo, not authentication: Phase 3's
    reviewer workflow owns real identity and authorization.
    """

    token: str
    principal: str
    issued_at: str
    expires_in_seconds: int = 3600
    scopes: list[str] = Field(default_factory=lambda: ["fixture:read", "chat:create"])
    production_ready: Literal[False] = False


class ErrorDetail(_Frozen):
    code: str
    message: str
    phase: int | None = None
    request_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(_Frozen):
    """The only error shape any Clinova endpoint may return."""

    error: ErrorDetail


def contract_schemas() -> dict[str, dict[str, Any]]:
    """JSON Schemas for every public contract, used by contract tests and docs."""
    models: list[type[BaseModel]] = [
        StudyRecord,
        DrugLabelRecord,
        LiveStudyRecord,
        LiveDrugLabelRecord,
        FixtureManifest,
        EvidenceCitation,
        Chunk,
        ToolResult,
        ChatRequest,
        ChatResponse,
        SessionRecord,
        AuthSession,
        ErrorEnvelope,
        ModeBanner,
    ]
    return {model.__name__: model.model_json_schema() for model in models}
