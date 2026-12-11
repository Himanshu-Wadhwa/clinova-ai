"""Evidence search tool - the single retrieval entry point.

Runs the lexical leg against chunks drawn from both fixture files, fuses with
the vector leg when one exists, and returns citations whose ``evidence_id``
values are guaranteed to resolve inside the loaded corpus.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.contracts import MAX_QUOTE_CHARS, Chunk, EvidenceCitation, ToolResult
from app.data.ingestion import FixtureCorpus
from app.retrieval.hybrid import hybrid_search, tokenize


@dataclass(frozen=True)
class EvidenceSearch:
    """Ranked chunks plus the citations and leg accounting that produced them."""

    hits: list[tuple[str, float]] = field(default_factory=list)
    citations: list[EvidenceCitation] = field(default_factory=list)
    chunks_by_id: dict[str, Chunk] = field(default_factory=dict)
    legs_used: list[str] = field(default_factory=list)
    legs_skipped: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str | None = None


def citation_for(
    corpus: FixtureCorpus,
    doc_id: str,
    *,
    quote: str = "",
    score: float = 0.0,
    locator: str = "",
) -> EvidenceCitation | None:
    """Build a citation only when the id exists in the corpus."""
    record = corpus.lookup(doc_id)
    if record is None:
        return None
    title = getattr(record, "title", None) or getattr(record, "drug_name", doc_id)
    source_type = "drug_label" if hasattr(record, "set_id") else "study"
    return EvidenceCitation(
        evidence_id=doc_id,
        source_type=source_type,
        title=str(title),
        locator=locator or doc_id,
        quote=quote[:MAX_QUOTE_CHARS],
        score=round(score, 6),
        url=None,
    )


def search(
    corpus: FixtureCorpus,
    query: str,
    *,
    tool: str = "search_evidence",
    top_k: int = 4,
    source_types: list[str] | None = None,
) -> EvidenceSearch:
    """Hybrid search over the fixture corpus, with explicit leg reporting.

    Scoring uses the whole corpus and the source-type filter is applied
    afterwards, deliberately: document frequency is a corpus property, and
    recomputing it over a 4-chunk scope collapses idf into noise, which is how a
    "warnings" question ends up quoting an indications paragraph.
    """
    started = time.perf_counter()
    if not tokenize(query):
        return EvidenceSearch(
            error="query produced no indexable tokens",
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    wanted = set(source_types) if source_types else None
    chunks_by_id: dict[str, Chunk] = {
        chunk.chunk_id: chunk
        for chunk in corpus.chunks()
        if wanted is None or chunk.source_type in wanted
    }

    # Phase 0 passes no vector ranking, so the vector leg is reported as skipped
    # rather than silently returning nothing. The fused pool is deliberately wider
    # than ``top_k`` so scope filtering cannot be starved by the other source type.
    pool = max(top_k * 6, 24)
    hits, legs_used, legs_skipped = hybrid_search(
        query,
        corpus.index(),
        vector_ranking=None,
        top_k=pool,
        candidate_pool=pool,
    )

    citations: list[EvidenceCitation] = []
    ranked: list[tuple[str, float]] = []
    seen_docs: set[str] = set()
    for hit in hits:
        chunk = chunks_by_id.get(hit.chunk_id)
        if chunk is None:
            continue  # a higher-scoring chunk from a scope the caller excluded
        if len(ranked) >= top_k:
            break
        ranked.append((chunk.chunk_id, hit.score))
        if chunk.doc_id in seen_docs:
            continue
        citation = citation_for(corpus, chunk.doc_id, quote=chunk.text, score=hit.score)
        if citation is None:
            continue
        seen_docs.add(chunk.doc_id)
        citations.append(citation)

    error = None if citations else "no corpus evidence matched the query"
    return EvidenceSearch(
        hits=ranked,
        citations=citations,
        chunks_by_id=chunks_by_id,
        legs_used=legs_used,
        legs_skipped=legs_skipped,
        latency_ms=(time.perf_counter() - started) * 1000,
        error=error,
    )


def search_evidence(
    corpus: FixtureCorpus,
    query: str,
    *,
    top_k: int = 4,
    source_types: list[str] | None = None,
) -> ToolResult:
    """Backward-friendly wrapper returning just the ToolResult envelope."""
    found = search(corpus, query, top_k=top_k, source_types=source_types)
    result = ToolResult(
        tool="search_evidence",
        records=[record.model_dump() for record in _unique_records(corpus, found.citations)],
        citations=list(found.citations),
        legs_used=list(found.legs_used),
        legs_skipped=list(found.legs_skipped),
        latency_ms=round(found.latency_ms, 3),
        app_mode=get_settings().app_mode,
        error=found.error,
    )
    return result


def _unique_records(corpus: FixtureCorpus, citations: list[EvidenceCitation]) -> list[Any]:
    seen: set[str] = set()
    out: list[Any] = []
    for citation in citations:
        if citation.evidence_id in seen:
            continue
        record = corpus.lookup(citation.evidence_id)
        if record is None:
            continue
        seen.add(citation.evidence_id)
        out.append(record)
    return out
