"""Deterministic landscape brief.

Built entirely from corpus records, so two runs over the same fixtures produce
byte-identical output. This is the internal implementation that Phase 3's
reviewer-approved report workflow will wrap; the HTTP layer returns 501 for
``/v1/reports`` until then, because publishing an unreviewed clinical brief
would be exactly the wrong shortcut.
"""

from __future__ import annotations

from typing import Any

from app.contracts import ToolResult
from app.data.ingestion import FixtureCorpus
from app.tools.retrieval import citation_for, search_evidence

CAVEATS = [
    "Corpus is synthetic_curated and authoritative=false; nothing here is real-world evidence.",
    "No study in the corpus has an evaluated outcome, so no efficacy or safety "
    "conclusion is drawn.",
    "Drug-label text is generic scaffolding shaped like openFDA output, not "
    "transcribed label copy.",
    "Not medical advice and not a treatment recommendation for any individual.",
]


def build_brief(corpus: FixtureCorpus, topic: str, *, top_k: int = 5) -> ToolResult:
    """Assemble a topic brief: matched studies, matched labels, and the gaps."""
    studies_result = search_evidence(corpus, topic, top_k=top_k, source_types=["study"])
    labels_result = search_evidence(corpus, topic, top_k=top_k, source_types=["drug_label"])

    interventions: list[str] = []
    for record in studies_result.records:
        value = str(record.get("intervention", "")).replace("_", " ")
        if value and value not in interventions:
            interventions.append(value)

    mechanisms: list[dict[str, str]] = []
    for record in labels_result.records:
        mechanisms.append(
            {
                "drug_name": str(record.get("drug_name", "")),
                "set_id": str(record.get("set_id", "")),
                "evidence_id": str(record.get("evidence_id", "")),
                "mechanism": str(record.get("mechanism_of_action", "")),
            }
        )

    citations = [
        citation
        for citation in (
            *[
                citation_for(corpus, str(record["evidence_id"]), quote=str(record["description"]))
                for record in studies_result.records
            ],
            *[
                citation_for(
                    corpus,
                    str(record["evidence_id"]),
                    quote=str(record["warnings"]),
                    locator=str(record["set_id"]),
                )
                for record in labels_result.records
            ],
        )
        if citation is not None
    ]

    brief: dict[str, Any] = {
        "topic": topic,
        "indication": corpus.manifest.indication,
        "corpus_class": corpus.manifest.corpus_class,
        "authoritative": corpus.manifest.authoritative,
        "studied_interventions": interventions,
        "label_mechanisms": mechanisms,
        "evidence_count": len(citations),
        "outcome_data_available": False,
        "caveats": list(CAVEATS),
    }

    result = ToolResult(
        tool="build_brief",
        records=[brief],
        citations=citations,
        legs_used=sorted(set(studies_result.legs_used + labels_result.legs_used)),
        legs_skipped=sorted(set(studies_result.legs_skipped + labels_result.legs_skipped)),
        latency_ms=round(studies_result.latency_ms + labels_result.latency_ms, 3),
    )
    if not citations:
        result.ok = False
        result.error = f"no corpus evidence matched topic {topic!r}"
    return result
