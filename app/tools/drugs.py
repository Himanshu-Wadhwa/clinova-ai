"""Drug-label tool surface over the openFDA-shaped fixture records."""

from __future__ import annotations

from app.contracts import DrugLabelRecord, ToolResult
from app.data.ingestion import FixtureCorpus
from app.tools.retrieval import citation_for, search_evidence


def search_labels(corpus: FixtureCorpus, query: str, *, top_k: int = 4) -> ToolResult:
    """Lexical search restricted to drug-label records."""
    result = search_evidence(corpus, query, top_k=top_k, source_types=["drug_label"])
    result.tool = "search_labels"
    return result


def get_label_by_name(corpus: FixtureCorpus, drug_name: str) -> ToolResult:
    """Exact (case-insensitive) lookup by drug name."""
    wanted = drug_name.strip().lower()
    matched = [label for label in corpus.labels if label.drug_name.lower() == wanted]
    return _as_result("get_label_by_name", corpus, matched, wanted)


def get_label_by_set_id(corpus: FixtureCorpus, set_id: str) -> ToolResult:
    """Exact lookup by the openFDA-style ``set_id``."""
    wanted = set_id.strip()
    matched = [label for label in corpus.labels if label.set_id == wanted]
    return _as_result("get_label_by_set_id", corpus, matched, wanted)


def _as_result(
    tool: str, corpus: FixtureCorpus, matched: list[DrugLabelRecord], needle: str
) -> ToolResult:
    result = ToolResult(tool=tool, records=[label.model_dump() for label in matched])
    citations = [
        citation
        for citation in (
            citation_for(
                corpus,
                label.evidence_id,
                quote=label.warnings,
                locator=label.set_id,
            )
            for label in matched
        )
        if citation is not None
    ]
    result.citations = citations
    if not matched:
        result.ok = False
        result.error = f"no fixture drug label matched {needle!r}"
    return result
