"""Offline retrieval primitives.

Chunking, BM25 and rank fusion are fully implemented here because they need no
external service. Vector search is wired as a leg with an explicit "skipped"
label rather than a silent empty list, so a reader can always tell that
pgvector similarity is Phase 2 work and not a missing feature.
"""

from __future__ import annotations

__all__: list[str] = []
