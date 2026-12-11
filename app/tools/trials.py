"""Trial/study tool surface."""

from __future__ import annotations

from app.contracts import ToolResult
from app.data.ingestion import FixtureCorpus
from app.tools.retrieval import citation_for, search_evidence


def search_studies(corpus: FixtureCorpus, query: str, *, top_k: int = 4) -> ToolResult:
    """Lexical search restricted to study records."""
    result = search_evidence(corpus, query, top_k=top_k, source_types=["study"])
    result.tool = "search_studies"
    return result


def get_study(corpus: FixtureCorpus, study_id: str) -> ToolResult:
    """Direct lookup by ``MOCK-NCT-`` identifier. No inference, no enrichment."""
    result = ToolResult(tool="get_study", records=[], citations=[])
    for study in corpus.studies:
        if study.study_id == study_id or study.evidence_id == study_id:
            result.records = [study.model_dump()]
            citation = citation_for(corpus, study.evidence_id, quote=study.description)
            if citation is not None:
                result.citations = [citation]
            return result
    result.ok = False
    result.error = f"no fixture study with id {study_id!r}"
    return result


def studies_by_tag(corpus: FixtureCorpus, tag: str) -> ToolResult:
    """Filter on curated tags; used by the report brief."""
    wanted = tag.strip().lower()
    matched = [study for study in corpus.studies if wanted in {t.lower() for t in study.tags}]
    result = ToolResult(tool="studies_by_tag", records=[study.model_dump() for study in matched])
    citations = [
        citation
        for citation in (
            citation_for(corpus, study.evidence_id, quote=study.description) for study in matched
        )
        if citation is not None
    ]
    result.citations = citations
    if not matched:
        result.ok = False
        result.error = f"no fixture study tagged {tag!r}"
    return result
