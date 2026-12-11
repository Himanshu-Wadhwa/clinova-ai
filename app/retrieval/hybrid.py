"""Lexical search and hybrid rank fusion.

BM25 is implemented from scratch (Okapi formula) so retrieval quality is
testable offline and identical on every machine. Reciprocal Rank Fusion merges
the lexical leg with the vector leg; in Phase 0 the vector leg is empty and is
reported as skipped instead of silently vanishing.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from app.contracts import Chunk

_TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
    }
)

RRF_K = 60


def tokenize(text: str) -> list[str]:
    """Lowercase word/number tokens with stopwords removed."""
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]


class BM25Index:
    """In-memory Okapi BM25 over a set of chunks."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._doc_len: dict[str, int] = {}
        self._freqs: dict[str, Counter[str]] = {}
        self._postings: dict[str, set[str]] = defaultdict(set)
        self.chunks: dict[str, Chunk] = {}

    def __len__(self) -> int:
        return len(self._doc_len)

    @property
    def is_empty(self) -> bool:
        return not self._doc_len

    def add(self, chunk: Chunk) -> None:
        doc_id = chunk.chunk_id
        if doc_id in self._doc_len:
            return
        tokens = tokenize(chunk.text)
        freqs: Counter[str] = Counter(tokens)
        self._doc_len[doc_id] = len(tokens)
        self._freqs[doc_id] = freqs
        for token in freqs:
            self._postings[token].add(doc_id)
        self.chunks[doc_id] = chunk

    def add_all(self, chunks: list[Chunk]) -> None:
        for chunk in chunks:
            self.add(chunk)

    def _idf(self, term: str) -> float:
        n_docs = len(self._doc_len)
        df = len(self._postings.get(term, ()))
        if not df:
            return 0.0
        return math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))

    def search(self, query: str, top_k: int = 5) -> list[tuple[str, float]]:
        """Return ``(chunk_id, score)`` sorted by score desc, then id asc."""
        terms = tokenize(query)
        if not terms or self.is_empty:
            return []
        avgdl = sum(self._doc_len.values()) / len(self._doc_len)
        scores: dict[str, float] = {}
        for term in terms:
            idf = self._idf(term)
            if idf <= 0.0:
                continue
            for doc_id in self._postings.get(term, ()):
                tf = self._freqs[doc_id][term]
                dl = self._doc_len[doc_id]
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / avgdl))
                scores[doc_id] = scores.get(doc_id, 0.0) + idf * (tf * (self.k1 + 1.0)) / denom
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return ranked[: max(top_k, 0)]


def reciprocal_rank_fusion(
    rankings: dict[str, list[str]],
    *,
    k: int = RRF_K,
) -> dict[str, float]:
    """Fuse ranked doc lists into one score map.

    ``rankings`` maps a leg name ("bm25", "vector") to doc ids in rank order.
    Absent legs simply contribute nothing, which is why callers must report the
    legs they skipped.
    """
    fused: dict[str, float] = defaultdict(float)
    for leg_docs in rankings.values():
        for rank, doc_id in enumerate(leg_docs, start=1):
            fused[doc_id] += 1.0 / (k + rank)
    return dict(fused)


class HybridHit:
    """One fused retrieval result with per-leg provenance."""

    __slots__ = ("chunk_id", "legs", "ranks", "score")

    def __init__(
        self,
        chunk_id: str,
        score: float,
        legs: list[str],
        ranks: dict[str, int],
    ) -> None:
        self.chunk_id = chunk_id
        self.score = score
        self.legs = legs
        self.ranks = ranks


def hybrid_search(
    query: str,
    index: BM25Index,
    *,
    vector_ranking: list[str] | None = None,
    top_k: int = 5,
    candidate_pool: int = 20,
) -> tuple[list[HybridHit], list[str], list[str]]:
    """Run BM25 (+ vector when supplied) and fuse.

    Returns ``(hits, legs_used, legs_skipped)``. The caller surfaces both lists
    in the ToolResult so a reader can see that semantic search is not active.
    """
    legs: dict[str, list[str]] = {}
    used: list[str] = []
    skipped: list[str] = []

    lexical = index.search(query, top_k=candidate_pool)
    if lexical:
        legs["bm25"] = [doc_id for doc_id, _ in lexical]
        used.append("bm25")

    if vector_ranking is None:
        skipped.append("vector")
    else:
        if vector_ranking:
            legs["vector"] = list(vector_ranking)
            used.append("vector")
        else:
            skipped.append("vector")

    if not legs:
        return [], used, skipped

    fused = reciprocal_rank_fusion(legs)
    ranks = {
        leg: {doc_id: i for i, doc_id in enumerate(docs, start=1)} for leg, docs in legs.items()
    }
    hits: list[HybridHit] = []
    for doc_id, score in sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]:
        contributing = sorted(leg for leg, docs in ranks.items() if doc_id in docs)
        hits.append(
            HybridHit(
                chunk_id=doc_id,
                score=score,
                legs=contributing,
                ranks={leg: ranks[leg][doc_id] for leg in contributing},
            )
        )
    return hits, used, skipped
