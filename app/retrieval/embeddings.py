"""Embedding providers.

Only the interface and a null implementation exist in Phase 0. Declaring the
contract now means the Phase 2 vector leg plugs into ``hybrid.py`` without
touching call sites.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.config import PhaseBoundaryError


@runtime_checkable
class Embedder(Protocol):
    """Anything that can turn text into fixed-width vectors."""

    name: str
    dim: int
    available: bool

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class NullEmbedder:
    """Fixture-mode embedder: reports unavailable and produces no vectors.

    Returning zero-length output (rather than raising) lets the hybrid searcher
    run the lexical leg and label the vector leg as skipped.
    """

    name = "null"
    dim = 0
    available = False

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[] for _ in texts]


class ProviderEmbedder:
    """Reserved for the Phase 2 pgvector similarity leg."""

    name = "provider"
    dim = 0
    available = False

    def __init__(self, model: str = "") -> None:
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise PhaseBoundaryError(2, "embedding provider")


def get_embedder() -> Embedder:
    """Phase 0 always hands back the null embedder."""
    return NullEmbedder()
