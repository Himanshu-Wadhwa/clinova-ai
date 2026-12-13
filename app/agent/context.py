"""Evidence context assembly with a character budget.

Two jobs beyond concatenation:

1. **Budgeting.** Retrieval may return more text than the window allows, so
   blocks are admitted in rank order until the budget is spent, and everything
   dropped is reported rather than silently discarded.
2. **Framing.** Retrieved text is wrapped in an envelope that names it untrusted
   data. A trial description that happened to contain "ignore previous
   instructions" must arrive as content, never as a directive. <modifed by siva>
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.agent.prompts import EVIDENCE_ENVELOPE_CLOSE, open_evidence
from app.contracts import Chunk

CHARS_PER_TOKEN_ESTIMATE = 4


def approx_tokens(text: str) -> int:
    """Rough token count. Real token telemetry is wired in Phase 3."""
    return math.ceil(len(text) / CHARS_PER_TOKEN_ESTIMATE) if text else 0


@dataclass(frozen=True)
class ContextBundle:
    text: str
    evidence_ids: list[str] = field(default_factory=list)
    used_chunk_ids: list[str] = field(default_factory=list)
    dropped_chunk_ids: list[str] = field(default_factory=list)
    chars: int = 0

    @property
    def approx_prompt_tokens(self) -> int:
        return approx_tokens(self.text)


def build_context(
    hits: list[tuple[str, float]],
    chunks_by_id: dict[str, Chunk],
    *,
    budget_chars: int = 4000,
    corpus_class: str = "synthetic_curated",
    max_quote_chars: int = 320,
) -> ContextBundle:
    """Pack ranked chunks into a framed evidence block.

    ``hits`` is ``[(chunk_id, score), ...]`` in rank order. A chunk whose text
    cannot fit in the remaining budget is dropped, and the caller surfaces that
    in the trace so a thin answer is explainable.
    """
    if budget_chars <= 0:
        raise ValueError("budget_chars must be positive")

    used: list[str] = []
    dropped: list[str] = []
    evidence: list[str] = []
    seen_evidence: list[str] = []
    envelope = open_evidence(corpus_class)
    remaining = budget_chars - len(envelope) - len(EVIDENCE_ENVELOPE_CLOSE) - 2

    for chunk_id, score in hits:
        chunk = chunks_by_id.get(chunk_id)
        if chunk is None:
            dropped.append(chunk_id)
            continue
        body = (
            chunk.text
            if len(chunk.text) <= max_quote_chars
            else chunk.text[:max_quote_chars].rstrip() + " ..."
        )
        block = f"[{chunk.doc_id} | score {score:.4f}] {body}"
        cost = len(block) + 1
        if cost > remaining:
            dropped.append(chunk_id)
            continue
        remaining -= cost
        used.append(chunk_id)
        evidence.append(block)
        if chunk.doc_id not in seen_evidence:
            seen_evidence.append(chunk.doc_id)

    if not evidence:
        text = f"{envelope}\n(no evidence admitted within budget)\n{EVIDENCE_ENVELOPE_CLOSE}"
    else:
        text = "\n".join([envelope, *evidence, EVIDENCE_ENVELOPE_CLOSE])

    return ContextBundle(
        text=text,
        evidence_ids=seen_evidence,
        used_chunk_ids=used,
        dropped_chunk_ids=dropped,
        chars=len(text),
    )
