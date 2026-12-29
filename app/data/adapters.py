"""Live source adapters - shape first, network for Phase 1 ingest.

``normalize()`` stays fixture-safe (MOCK-NCT only). Live rows go through
``extract_*`` + ``normalize_live()`` so a real NCT id can never land in the
fixture namespace by accident.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import PhaseBoundaryError, get_settings
from app.contracts import DrugLabelRecord, LiveDrugLabelRecord, LiveStudyRecord, StudyRecord
from app.data.ontology import (
    is_type_2_diabetes,
    normalise_condition,
    normalise_intervention,
    normalise_phase,
    year_from_date_struct,
)

ADAPTER_VERSION = "1"

#: Fields a Bronze payload must carry before normalisation will touch it.
REQUIRED_STUDY_FIELDS = ("study_id", "title", "condition", "intervention", "description")
REQUIRED_LABEL_FIELDS = ("set_id", "evidence_id", "drug_name", "indications_and_usage", "warnings")


class AdapterContractError(ValueError):
    """A payload did not match the shape the adapter claims to understand."""


def _require(payload: Mapping[str, Any], fields: tuple[str, ...], source: str) -> None:
    missing = [name for name in fields if not str(payload.get(name, "")).strip()]
    if missing:
        raise AdapterContractError(f"{source} payload missing required fields: {missing}")


def _flatten(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _http_client() -> httpx.Client:
    """Shared HTTP client; honour INGEST_SSL_VERIFY / SSL_CERT_FILE."""
    import os

    settings = get_settings()
    verify: bool | str = settings.ingest_ssl_verify
    if verify:
        bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        if bundle:
            verify = bundle
    return httpx.Client(timeout=60.0, follow_redirects=True, verify=verify)


class ClinicalTrialsGovV2Adapter:
    """ClinicalTrials.gov API v2."""

    source = "clinicaltrials_gov_v2"
    base_url = "https://clinicaltrials.gov/api/v2"
    #: Public list endpoint (docs + live probe). ``/studies/search`` returns 400.
    search_path = "/studies"

    def fetch(self, query: str) -> list[dict[str, Any]]:
        """Page ClinicalTrials.gov for ``query`` (condition text)."""
        settings = get_settings()
        page_size = settings.ingest_ct_page_size
        max_pages = settings.ingest_ct_max_pages
        studies: list[dict[str, Any]] = []
        page_token: str | None = None
        with _http_client() as client:
            for _ in range(max_pages):
                params: dict[str, Any] = {
                    "query.cond": query,
                    "pageSize": page_size,
                    "format": "json",
                }
                if page_token:
                    params["pageToken"] = page_token
                url = f"{self.base_url}{self.search_path}?{urlencode(params)}"
                response = client.get(url)
                response.raise_for_status()
                body = response.json()
                batch = body.get("studies") or []
                if not isinstance(batch, list):
                    raise AdapterContractError(f"{self.source} studies field is not a list")
                studies.extend(item for item in batch if isinstance(item, dict))
                page_token = body.get("nextPageToken")
                if not page_token:
                    break
        return studies

    def extract(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        """Flatten one nested v2 study object into contract-oriented fields."""
        protocol = raw.get("protocolSection") or {}
        if not isinstance(protocol, Mapping):
            raise AdapterContractError(f"{self.source} missing protocolSection")

        identification = protocol.get("identificationModule") or {}
        status = protocol.get("statusModule") or {}
        sponsor_mod = protocol.get("sponsorCollaboratorsModule") or {}
        description = protocol.get("descriptionModule") or {}
        conditions = protocol.get("conditionsModule") or {}
        design = protocol.get("designModule") or {}
        arms = protocol.get("armsInterventionsModule") or {}
        eligibility = protocol.get("eligibilityModule") or {}

        nct_id = str(identification.get("nctId") or "").strip()
        title = str(
            identification.get("briefTitle") or identification.get("officialTitle") or ""
        ).strip()
        condition_list = conditions.get("conditions") or []
        if isinstance(condition_list, list) and condition_list:
            condition_raw = ", ".join(str(c) for c in condition_list)
        else:
            condition_raw = ""
        interventions = arms.get("interventions") or []
        intervention_names: list[str] = []
        if isinstance(interventions, list):
            for item in interventions:
                if isinstance(item, Mapping) and item.get("name"):
                    intervention_names.append(str(item["name"]))

        lead = sponsor_mod.get("leadSponsor") if isinstance(sponsor_mod, Mapping) else None
        sponsor = None
        if isinstance(lead, Mapping):
            sponsor = str(lead.get("name") or "").strip() or None

        brief = str(description.get("briefSummary") or description.get("detailedDescription") or "")
        elig = str(eligibility.get("eligibilityCriteria") or "")
        source_url = f"https://clinicaltrials.gov/study/{nct_id}" if nct_id else None

        return {
            "study_id": nct_id,
            "title": title,
            "condition": normalise_condition(condition_raw),
            "condition_raw": condition_raw,
            "intervention": normalise_intervention(intervention_names),
            "description": brief.strip() or title,
            "eligibility": elig.strip(),
            "phase": normalise_phase(design.get("phases")),
            "status": str(status.get("overallStatus") or "live_pending"),
            "sponsor": sponsor,
            "start_year": year_from_date_struct(status.get("startDateStruct")),
            "completion_year": year_from_date_struct(
                status.get("completionDateStruct") or status.get("primaryCompletionDateStruct")
            ),
            "tags": [],
            "evidence_id": f"STD-{nct_id}" if nct_id else "",
            "source_url": source_url,
            "has_results": bool(raw.get("hasResults")),
        }

    def normalize(self, payload: Mapping[str, Any]) -> StudyRecord:
        """Map a flat fixture-shaped payload onto ``StudyRecord`` (MOCK only)."""
        _require(payload, REQUIRED_STUDY_FIELDS, self.source)
        study_id = str(payload["study_id"])
        if not study_id.startswith("MOCK-NCT-"):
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

    def normalize_live(self, payload: Mapping[str, Any]) -> LiveStudyRecord:
        """Map an extracted live study onto ``LiveStudyRecord``."""
        _require(payload, REQUIRED_STUDY_FIELDS, self.source)
        if not is_type_2_diabetes(str(payload.get("condition_raw") or payload["condition"])):
            raise AdapterContractError(
                f"{self.source} study {payload.get('study_id')} is outside type_2_diabetes scope"
            )
        return LiveStudyRecord(
            evidence_id=str(payload.get("evidence_id") or f"STD-{payload['study_id']}"),
            study_id=str(payload["study_id"]),
            title=str(payload["title"]),
            condition=normalise_condition(str(payload["condition"])),
            intervention=str(payload["intervention"]),
            description=str(payload["description"]),
            eligibility=str(payload.get("eligibility", "")),
            phase=payload.get("phase"),
            status=str(payload.get("status") or "live_pending"),
            sponsor=payload.get("sponsor"),
            start_year=payload.get("start_year"),
            completion_year=payload.get("completion_year"),
            tags=list(payload.get("tags", [])),
            results_provenance="live_pending",
            outcome_summary=None,
            source=self.source,
            is_synthetic=False,
            source_url=payload.get("source_url"),
        )


class OpenFdaAdapter:
    """openFDA drug-label endpoint."""

    source = "openfda_labels"
    base_url = "https://api.fda.gov/drug/label.json"

    def fetch(self, query: str) -> list[dict[str, Any]]:
        """Fetch openFDA label documents for a generic-name query string."""
        settings = get_settings()
        limit = settings.ingest_fda_limit
        # Prefer indication-scoped search; ``query`` is the generic name seed.
        search = f'indications_and_usage:"type 2 diabetes" AND openfda.generic_name:"{query}"'
        params = {"search": search, "limit": limit}
        url = f"{self.base_url}?{urlencode(params)}"
        with _http_client() as client:
            response = client.get(url)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            body = response.json()
        results = body.get("results") or []
        if not isinstance(results, list):
            raise AdapterContractError(f"{self.source} results field is not a list")
        return [item for item in results if isinstance(item, dict)]

    def extract(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        openfda_raw = raw.get("openfda")
        openfda: Mapping[str, Any] = openfda_raw if isinstance(openfda_raw, Mapping) else {}
        set_id = str(raw.get("set_id") or "").strip()
        generics = openfda.get("generic_name") or []
        brands = openfda.get("brand_name") or []
        if isinstance(generics, list) and generics:
            drug_name = str(generics[0]).strip().lower()
        elif isinstance(brands, list) and brands:
            drug_name = str(brands[0]).strip().lower()
        else:
            drug_name = ""

        warnings = _flatten(raw.get("warnings"))
        if not warnings:
            warnings = _flatten(raw.get("boxed_warning"))
        dosage = _flatten(openfda.get("dosage_form"))
        if not dosage:
            dosage = _flatten(raw.get("dosage_forms_and_strengths"))

        evidence_id = f"LBL-{set_id[:8].upper()}" if set_id else ""
        source_url = f"{self.base_url}?search=set_id:{set_id}" if set_id else self.base_url

        return {
            "set_id": set_id,
            "evidence_id": evidence_id,
            "drug_name": drug_name,
            "indications_and_usage": _flatten(raw.get("indications_and_usage")),
            "warnings": warnings,
            "mechanism_of_action": _flatten(raw.get("mechanism_of_action")),
            "dosage_form": dosage,
            "indication_class": "type_2_diabetes",
            "source_url": source_url,
        }

    def normalize(self, payload: Mapping[str, Any]) -> DrugLabelRecord:
        """Map an openFDA-shaped (or fixture) payload onto ``DrugLabelRecord``."""
        _require(payload, REQUIRED_LABEL_FIELDS, self.source)
        return DrugLabelRecord(
            evidence_id=str(payload["evidence_id"]),
            set_id=str(payload["set_id"]),
            drug_name=str(payload["drug_name"]),
            indications_and_usage=_flatten(payload["indications_and_usage"]),
            warnings=_flatten(payload["warnings"]),
            mechanism_of_action=_flatten(payload.get("mechanism_of_action", "")),
            dosage_form=_flatten(payload.get("dosage_form", "")),
            source="synthetic_openfda_shape",
            is_synthetic=True,
        )

    def normalize_live(self, payload: Mapping[str, Any]) -> LiveDrugLabelRecord:
        _require(payload, REQUIRED_LABEL_FIELDS, self.source)
        return LiveDrugLabelRecord(
            evidence_id=str(payload["evidence_id"]),
            set_id=str(payload["set_id"]),
            drug_name=str(payload["drug_name"]),
            indication_class=str(payload.get("indication_class") or "type_2_diabetes"),
            indications_and_usage=_flatten(payload["indications_and_usage"]),
            warnings=_flatten(payload["warnings"]),
            mechanism_of_action=_flatten(payload.get("mechanism_of_action", "")),
            dosage_form=_flatten(payload.get("dosage_form", "")),
            source="openfda_labels",
            is_synthetic=False,
            source_url=payload.get("source_url"),
        )


def dumps_canonical(payload: Mapping[str, Any] | list[Any]) -> str:
    """Stable JSON for content hashing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
