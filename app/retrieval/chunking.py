"""Deterministic text chunking.

Pure standard library, stable output, and every chunk carries its own char
span so that a citation can quote a bounded excerpt instead of paraphrasing a
whole document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.contracts import Chunk

DEFAULT_MAX_CHARS = 600
DEFAULT_MIN_CHARS = 40
DEFAULT_OVERLAP_SENTENCES = 1

#: A sentence terminator followed by whitespace (or end of text).
_TERMINATOR = re.compile(r"[.!?][\"')\]]*(?=\s|$)")


@dataclass(frozen=True)
class Sentence:
    start: int
    end: int
    text: str


def split_sentences(text: str) -> list[Sentence]:
    """Split on sentence terminators while preserving absolute char offsets.

    The terminator stays inside the sentence, so ``text[s.start : s.end] ==
    s.text`` holds and joined chunks keep their punctuation.
    """
    sentences: list[Sentence] = []
    cursor = 0
    for match in _TERMINATOR.finditer(text):
        segment = text[cursor : match.end()]
        _append(sentences, segment, cursor)
        cursor = match.end()
    _append(sentences, text[cursor:], cursor)
    return sentences


def _append(out: list[Sentence], segment: str, offset: int) -> None:
    stripped = segment.strip()
    if not stripped:
        return
    leading = len(segment) - len(segment.lstrip())
    start = offset + leading
    out.append(Sentence(start=start, end=start + len(stripped), text=stripped))


def chunk_text(
    text: str,
    *,
    doc_id: str,
    source_type: str = "study",
    max_chars: int = DEFAULT_MAX_CHARS,
    min_chars: int = DEFAULT_MIN_CHARS,
    overlap_sentences: int = DEFAULT_OVERLAP_SENTENCES,
) -> list[Chunk]:
    """Pack sentences into <=max_chars chunks with a small trailing overlap.

    Chunk ids are ``{doc_id}#{ordinal}``, so re-running over the same text
    yields the same ids - which is what makes Phase 1 ingestion idempotent.
    """
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    sentences = split_sentences(text)
    if not sentences:
        return []

    chunks: list[Chunk] = []
    window: list[Sentence] = []

    def flush() -> None:
        if not window:
            return
        body = " ".join(item.text for item in window)
        if len(body) < min_chars:
            return
        start = window[0].start
        end = window[-1].end
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id}#{len(chunks)}",
                doc_id=doc_id,
                ordinal=len(chunks),
                text=body,
                char_start=start,
                char_end=end,
                source_type=source_type,
            )
        )

    for sentence in sentences:
        candidate = [*window, sentence]
        projected = sum(len(item.text) for item in candidate) + len(candidate) - 1
        if window and projected > max_chars:
            flush()
            carried = window[-max(overlap_sentences, 0) :] if overlap_sentences > 0 else []
            window = [*carried, sentence]
        else:
            window = candidate

    flush()
    return chunks


def chunk_sections(
    doc_id: str,
    sections: list[tuple[str, str]],
    *,
    source_type: str = "study",
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[Chunk]:
    """Chunk labelled sections, prefixing each chunk with its section heading.

    Keeping the heading inside the chunk text means BM25 can rank "warnings"
    queries at the warnings section rather than at a lookalike sentence in the
    description.
    """
    chunks: list[Chunk] = []
    for heading, body in sections:
        if not body.strip():
            continue
        rendered = f"{heading}: {body}" if heading else body
        for chunk in chunk_text(
            rendered,
            doc_id=doc_id,
            source_type=source_type,
            max_chars=max_chars,
        ):
            chunks.append(chunk.model_copy(update={"chunk_id": f"{doc_id}#{len(chunks)}"}))
    return chunks
