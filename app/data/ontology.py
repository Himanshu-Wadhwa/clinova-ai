"""Pure ontology helpers for Silver normalisation (offline-testable)."""

from __future__ import annotations

import re
from typing import Any

_T2D_MARKERS = (
    "type 2 diabetes",
    "type-2 diabetes",
    "diabetes mellitus, type 2",
    "diabetes mellitus type 2",
    "t2dm",
    "t2d",
    "niddm",
)

_PHASE_MAP = {
    "EARLY_PHASE1": "early_phase_1",
    "PHASE1": "phase_1",
    "PHASE2": "phase_2",
    "PHASE3": "phase_3",
    "PHASE4": "phase_4",
    "NA": "not_applicable",
}


def normalise_condition(raw: str) -> str:
    """Map free-text conditions onto the MVP indication slug when possible."""
    text = " ".join(str(raw or "").lower().split())
    if any(marker in text for marker in _T2D_MARKERS):
        return "type_2_diabetes"
    return text.replace(" ", "_") if text else "unknown"


def is_type_2_diabetes(raw: str) -> bool:
    return normalise_condition(raw) == "type_2_diabetes"


def normalise_phase(raw: str | list[str] | None) -> str | None:
    if raw is None:
        return None
    values = raw if isinstance(raw, list) else [raw]
    mapped: list[str] = []
    for item in values:
        key = str(item).strip().upper().replace(" ", "")
        if key in _PHASE_MAP:
            mapped.append(_PHASE_MAP[key])
        elif key:
            mapped.append(str(item).strip().lower().replace(" ", "_"))
    if not mapped:
        return None
    return mapped[0] if len(mapped) == 1 else ",".join(mapped)


def normalise_intervention(names: list[str]) -> str:
    cleaned = [re.sub(r"\s+", " ", name).strip() for name in names if str(name).strip()]
    if not cleaned:
        return "unspecified"
    # Prefer a stable single primary intervention string for retrieval.
    return cleaned[0].lower().replace(" ", "_")[:512]


def year_from_date_struct(value: dict[str, Any] | str | None) -> int | None:
    if value is None:
        return None
    raw = str(value.get("date") or "") if isinstance(value, dict) else str(value)
    match = re.match(r"^(\d{4})", raw.strip())
    if not match:
        return None
    year = int(match.group(1))
    if 1900 <= year <= 2100:
        return year
    return None
