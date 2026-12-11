"""Live source adapters - shape first, network later.

Phase 1 supplies the HTTP calls. What is genuinely implemented here is the
**payload normalisation**: given a ClinicalTrials.gov v2 or openFDA record, these
functions map it onto the Phase 0 contracts and refuse anything that would smuggle
in an unevidenced outcome. That means Phase 1 fills in a transport, not a design.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.config import PhaseBoundaryError
from app.contracts import DrugLabelRecord, StudyRecord

#: Fields a Bronze payload must carry before normalisation will touch it.
REQUIRED_STUDY_FIELDS = ("study_id", "title", "condition", "intervention", "description")
REQUIRED_LABEL_FIELDS = ("set_id", "evidence_id", "drug_name", "indications_and_usage", "warnings")


class AdapterContractError(ValueError):
    """A payload did not match the shape the adapter claims to understand."""


def _require(payload: Mapping[str, Any], fields: tuple[str, ...], source: str) -> None:
    missing = [name for name in fields if not str(payload.get(name, "")).strip()]
    if missing:
        raise AdapterContractError(f"{source} payload missing required fields: {missing}")


class ClinicalTrialsGovV2Adapter:
    """ClinicalTrials.gov API v2 (Phase 1)."""

    source = "clinicaltrials_gov_v2"
    base_url = "https://clinicaltrials.gov/api/v2"
    #: Documented public endpoint, referenced for provenance only. Phase 0 never
    #: issues a request against it and no citation points at it.
    search_path = "/studies/search"

    def fetch(self, query: str) -> list[dict[str, Any]]:
        raise PhaseBoundaryError(1, f"{self.source} fetch")

    def normalize(self, payload: Mapping[str, Any]) -> StudyRecord:
        """Map one v2 study object onto ``StudyRecord``.

        Live results always arrive as ``live_pending`` until the Phase 1 reader
        confirms a posted-results section, so an outcome can never be invented by
        omission.
        """
        _require(payload, REQUIRED_STUDY_FIELDS, self.source)
        study_id = str(payload["study_id"])
        if not study_id.startswith("MOCK-NCT-"):
            # Live registrations are recorded, never rewritten into the fixture
            # namespace; Phase 1 flips this by supplying an explicit live corpus.
            raise PhaseBoundaryError(1, f"{self.source} live study id landing ({study_id})")
        return StudyRecord(
            study_id=study_id,
            title=str(payload["title"]),
            condition=str(payload["condition"]),
            intervention=str(payload["intervention"]),
            description=str(payload["description"]),
            eligibility=str(payload.get("eligibility", "")),
            phase=payload.get("phase"),
            sponsor=payload.get("sponsor"),
            tags=list(payload.get("tags", [])),
            results_provenance="not_evaluated",
            outcome_summary=None,
            source=self.source,
            is_synthetic=True,
            evidence_id=str(payload.get("evidence_id") or f"STD-{study_id}"),
        )


class OpenFdaAdapter:
    """openFDA drug-label endpoint (Phase 1)."""

    source = "openfda_labels"
    base_url = "https://api.fda.gov/drug/label.json"

    def fetch(self, query: str) -> list[dict[str, Any]]:
        raise PhaseBoundaryError(1, f"{self.source} fetch")

    def normalize(self, payload: Mapping[str, Any]) -> DrugLabelRecord:
        """Map an openFDA label document onto ``DrugLabelRecord``.

        openFDA nests section text in single-element lists; this flattens that
        shape so the rest of the codebase never has to know about it.
        """
        _require(payload, REQUIRED_LABEL_FIELDS, self.source)
        return DrugLabelRecord(
            evidence_id=str(payload["evidence_id"]),
            set_id=str(payload["set_id"]),
            drug_name=str(payload["drug_name"]),
            indications_and_usage=_flatten(payload["indications_and_usage"]),
            warnings=_flatten(payload["warnings"]),
            mechanism_of_action=_flatten(payload.get("mechanism_of_action", "")),
            dosage_form=_flatten(payload.get("dosage_form", "")),
            # A live fetch still has to be labelled non-authoritative until the
            # Phase 3 reviewer signs the corpus off.
            source="synthetic_openfda_shape",
            is_synthetic=True,
        )


def _flatten(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()
