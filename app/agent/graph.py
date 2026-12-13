"""Bounded, deterministic, model-free agent pipeline.

Deliberately *not* a LangGraph graph in Phase 0: a live model loop cannot be
verified offline, and faking one would be the single easiest way to ship an
unprovable claim. What is real here is the control structure Phase 2 inherits:

* a fixed node order with an enforced ``max_steps`` budget;
* a cycle guard so a tool is never re-run with the same argument;
* explicit ``legs_used`` / ``legs_skipped`` accounting for retrieval;
* an **extractive** answer - every clinical sentence is verbatim corpus text, so
  the pipeline cannot hallucinate a finding. 
"""

from __future__ import annotations

import re
import time

from app.agent.context import approx_tokens, build_context
from app.agent.policy import (
    DISCLAIMER,
    PolicyDecision,
    enforce_length,
    redact_phi,
    review_query,
)
from app.agent.prompts import CITATION_INSTRUCTION, PROMPT_VERSION, system_prompt
from app.agent.state import AgentLimits, AgentOutcome, AgentState
from app.contracts import Chunk, EvidenceCitation
from app.data.ingestion import FixtureCorpus
from app.retrieval.chunking import split_sentences
from app.retrieval.hybrid import tokenize
from app.tools.retrieval import EvidenceSearch, search

#: Scope selection is a keyword decision, not a model call.
_LABEL_HINTS = ("warning", "label", "dose", "dosing", "mechanism", "indication", "contraindicat")
_TRIAL_HINTS = ("trial", "study", "studies", "recruit", "phase", "intervention", "research")


def run_query(
    corpus: FixtureCorpus,
    query: str,
    *,
    top_k: int = 4,
    limits: AgentLimits | None = None,
) -> AgentOutcome:
    """Execute the bounded pipeline for one user message."""
    resolved_limits = limits or AgentLimits()
    state = AgentState(query=query, limits=resolved_limits, top_k=top_k)
    started = time.perf_counter()

    # --- 1. policy intake --------------------------------------------------
    safe_query = redact_phi(query)
    decision = review_query(safe_query)
    if not state.claim_step():
        return _budget_stop(state)
    state.record(
        "policy_intake",
        "ok" if decision.allowed else "blocked",
        ",".join(decision.reasons) if decision.reasons else "allowed",
        _ms(started),
    )
    if not decision.allowed:
        return _refusal_outcome(state, decision)

    # --- 2. plan -----------------------------------------------------------
    scopes = _plan(safe_query)
    if not state.claim_step():
        return _budget_stop(state)
    state.record("plan", "ok", f"scopes={'+'.join(scopes)}", _ms(started))

    # --- 3. retrieve -------------------------------------------------------
    merged = _retrieve(corpus, state, safe_query, scopes)
    if not state.claim_step():
        return _budget_stop(state)
    state.record(
        "retrieve",
        "ok" if merged.hits else "blocked",
        f"chunks={len(merged.hits)} legs={'+'.join(merged.legs_used) or 'none'}",
        _ms(started),
    )

    # --- 4. fuse -----------------------------------------------------------
    ordered = sorted(merged.hits, key=lambda item: (-item[1], item[0]))[
        : resolved_limits.max_candidates
    ]
    if not state.claim_step():
        return _budget_stop(state)
    state.record("fuse", "ok", f"ranked={len(ordered)}", _ms(started))

    # --- 5. ground ---------------------------------------------------------
    bundle = build_context(
        ordered,
        merged.chunks_by_id,
        budget_chars=resolved_limits.max_context_chars,
        corpus_class=corpus.manifest.corpus_class,
    )
    state.context_text = bundle.text
    state.context_chars = bundle.chars
    state.dropped_for_budget = bundle.dropped_chunk_ids
    admitted = [
        citation for citation in merged.citations if citation.evidence_id in bundle.evidence_ids
    ] or merged.citations[: resolved_limits.default_top_k]
    state.citations = admitted
    answer = _compose(
        corpus, safe_query, admitted, max_answer_chars=resolved_limits.max_answer_chars
    )
    if not state.claim_step():
        return _budget_stop(state)
    state.record(
        "ground",
        "ok" if admitted else "blocked",
        f"citations={len(admitted)} context_chars={bundle.chars} "
        f"dropped={len(bundle.dropped_chunk_ids)}",
        _ms(started),
    )

    # --- 6. policy output --------------------------------------------------
    final = enforce_length(answer, resolved_limits.max_answer_chars) + f"\n\n{DISCLAIMER}"
    state.record(
        "policy_output",
        "ok",
        f"chars={len(final)} prompt={PROMPT_VERSION}",
        _ms(started),
    )
    state.answer = final
    if not admitted:
        state.notes.append(
            "no evidence admitted; the answer states the gap instead of asserting content"
        )

    return AgentOutcome(
        answer=final,
        citations=state.citations,
        steps_used=state.steps_used,
        refused=False,
        refusal_reasons=[],
        trace=[step.as_dict() for step in state.steps],
        legs_used=state.legs_used,
        legs_skipped=state.legs_skipped,
        prompt_chars=len(safe_query),
        retrieved_chars=bundle.chars,
        completion_chars=len(final),
        notes=list(state.notes),
    )


def _retrieve(
    corpus: FixtureCorpus,
    state: AgentState,
    query: str,
    scopes: list[str],
) -> EvidenceSearch:
    """Run one search per scope, deduplicating chunks and documents."""
    hits: list[tuple[str, float]] = []
    citations: list[EvidenceCitation] = []
    chunks_by_id: dict[str, Chunk] = {}
    seen_chunks: set[str] = set()
    seen_docs: set[str] = set()
    legs_used: list[str] = []
    legs_skipped: list[str] = []
    latency = 0.0

    for scope in scopes:
        if not state.guard_node(f"retrieve:{scope}"):
            state.record("retrieve", "skipped", f"cycle guard: {scope} already run")
            continue
        found = search(corpus, query, top_k=state.top_k, source_types=[scope])
        state.tool_calls.append(f"search:{scope}")
        latency += found.latency_ms
        legs_used = sorted(set(legs_used) | set(found.legs_used))
        legs_skipped = sorted(set(legs_skipped) | set(found.legs_skipped))
        chunks_by_id.update(found.chunks_by_id)
        for chunk_id, score in found.hits:
            if chunk_id not in seen_chunks:
                seen_chunks.add(chunk_id)
                hits.append((chunk_id, score))
        for citation in found.citations:
            if citation.evidence_id in seen_docs:
                continue
            seen_docs.add(citation.evidence_id)
            citations.append(citation)

    if not citations:
        state.legs_used = legs_used
        state.legs_skipped = legs_skipped
        return EvidenceSearch(
            hits=[],
            citations=[],
            chunks_by_id=chunks_by_id,
            legs_used=legs_used,
            legs_skipped=legs_skipped,
            latency_ms=latency,
            error="no corpus evidence matched the query",
        )

    state.legs_used = legs_used
    state.legs_skipped = legs_skipped
    return EvidenceSearch(
        hits=hits,
        citations=citations,
        chunks_by_id=chunks_by_id,
        legs_used=legs_used,
        legs_skipped=legs_skipped,
        latency_ms=latency,
    )


def _plan(query: str) -> list[str]:
    lowered = query.lower()
    scopes: list[str] = []
    if any(hint in lowered for hint in _LABEL_HINTS):
        scopes.append("drug_label")
    if any(hint in lowered for hint in _TRIAL_HINTS):
        scopes.append("study")
    if not scopes:
        # Neither signal: search both rather than guess, and let BM25 rank.
        scopes = ["study", "drug_label"]
    return scopes


#: A quoted excerpt is a *passage*, not a single sentence. The ceiling holds a
#: whole label section (the longest fixture section chunk is 430 chars); the
#: per-citation share of ``max_answer_chars`` is what actually narrows it, so
#: ``enforce_length`` never amputates the tail ("Sources:" is part of the contract).
EXCERPT_MIN_CHARS = 120
EXCERPT_MAX_CHARS = 420

#: Chunk text is rendered "Heading: body" by ``chunk_sections``; keeping the
#: heading attached to the chosen passage tells the reader which section spoke.
_HEADING = re.compile(r"^\s*([^.\n]{2,48}?):\s")


def _trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text.strip()
    cut = text.rfind(" ", 0, limit)
    return (text[: cut if cut > 60 else limit].rstrip() + " ...").strip()


def _excerpt(text: str, query: str, limit: int = EXCERPT_MAX_CHARS) -> str:
    """Quote the passage inside the chunk that the query actually asked about.

    The chunk is what ranked, but a chunk is several sentences; displaying its
    first N characters would routinely show the wrong one. Scoring each sentence
    by query-term overlap picks the right *starting* sentence - ties resolve to
    the earliest, so the choice is deterministic - and the passage then extends
    forward sentence by sentence while the budget allows. Nothing is rewritten,
    so the answer stays extractive and verifiable: a reader can grep the corpus
    for the exact characters shown.
    """
    body = text.strip()
    heading = ""
    match = _HEADING.match(body)
    if match:
        heading = f"{match.group(1).strip()}: "
        body = body[match.end() :]

    terms = set(tokenize(query))
    sentences = split_sentences(body)
    if not sentences:
        return _trim(heading + body, limit)

    first = min(
        range(len(sentences)),
        key=lambda i: (-len(terms & set(tokenize(sentences[i].text))), sentences[i].start),
    )
    last = first
    for i in range(first, len(sentences)):
        span = body[sentences[first].start : sentences[i].end]
        if len(heading) + len(span) > limit:
            break
        last = i
    return _trim(heading + body[sentences[first].start : sentences[last].end], limit)


def _compose(
    corpus: FixtureCorpus,
    query: str,
    citations: list[EvidenceCitation],
    *,
    max_answer_chars: int,
) -> str:
    """Build the answer body. Clinical sentences come only from corpus quotes."""
    if not citations:
        return (
            f"I could not find evidence for that in the {corpus.manifest.corpus_class} "
            f"corpus for {corpus.manifest.indication}. I will not answer beyond the "
            "records I hold."
        )

    lead = (
        f"From the {corpus.manifest.corpus_class} corpus for {corpus.manifest.indication} "
        f'(authoritative=false), {len(citations)} record(s) bear on "{query}".'
    )
    keys = ", ".join(f"[{citation.evidence_id}]" for citation in citations)
    tail = (
        "\n\nNo outcome results are held for any study in this corpus. "
        + CITATION_INSTRUCTION
        + f"\n\nSources: {keys}"
    )
    prefixes = [
        f"- [{citation.evidence_id}] "
        f"({'label' if citation.source_type == 'drug_label' else 'study'}) {citation.title}: "
        for citation in citations
    ]
    # Divide what is left between the quotes so the whole answer fits the budget
    # on its own terms rather than being cut down by the policy output node.
    room = max_answer_chars - len(lead) - len(tail) - 2 - (len(citations) - 1)
    room -= sum(len(prefix) for prefix in prefixes)
    per_quote = max(EXCERPT_MIN_CHARS, min(EXCERPT_MAX_CHARS, room // len(citations)))

    lines = [
        f"{prefix}{_excerpt(citation.quote, query, per_quote)}"
        for prefix, citation in zip(prefixes, citations, strict=True)
    ]
    return f"{lead}\n\n" + "\n".join(lines) + tail


def _refusal_outcome(state: AgentState, decision: PolicyDecision) -> AgentOutcome:
    answer = decision.refusal_text + f"\n\n{DISCLAIMER}"
    return AgentOutcome(
        answer=answer,
        citations=[],
        steps_used=state.steps_used,
        refused=True,
        refusal_reasons=list(decision.reasons),
        trace=[step.as_dict() for step in state.steps],
        legs_used=[],
        legs_skipped=["bm25", "vector"],
        prompt_chars=len(state.query),
        retrieved_chars=0,
        completion_chars=len(answer),
        notes=[f"matched={','.join(decision.matched)}"] if decision.matched else [],
    )


def _budget_stop(state: AgentState) -> AgentOutcome:
    """Terminate on exhausted budget with an explicit, non-clinical statement."""
    state.record("ground", "budget_exhausted", f"max_steps={state.limits.max_steps}", 0.0)
    answer = (
        f"I stopped after using the whole step budget ({state.limits.max_steps} steps) "
        "without assembling grounded evidence, so I am not answering rather than guessing."
        f"\n\n{DISCLAIMER}"
    )
    return AgentOutcome(
        answer=answer,
        citations=[],
        steps_used=state.steps_used,
        refused=False,
        refusal_reasons=["budget_exhausted"],
        trace=[step.as_dict() for step in state.steps],
        legs_used=state.legs_used,
        legs_skipped=state.legs_skipped,
        prompt_chars=len(state.query),
        retrieved_chars=state.context_chars,
        completion_chars=len(answer),
        notes=["budget_exhausted"],
    )


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def prompt_stack_chars() -> int:
    """Size of the Phase 2 prompt stack, so docs can quote a real number."""
    return len(system_prompt()) + len(CITATION_INSTRUCTION) + len(DISCLAIMER)


def estimate_context_tokens(text: str) -> int:
    return approx_tokens(text)
