"""Phase 0 unit tests: the fixture corpus, chunking, retrieval, and the service.

Run: ``uv run pytest -q``
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agent.graph import run_query
from app.agent.policy import DISCLAIMER
from app.agent.state import AgentLimits
from app.config import PhaseBoundaryError, Settings
from app.contracts import DrugLabelRecord, StudyRecord
from app.data.ingestion import FixtureError, load_fixture_corpus
from app.retrieval.chunking import chunk_sections, chunk_text, split_sentences
from app.retrieval.hybrid import BM25Index, reciprocal_rank_fusion, tokenize
from app.service import (
    FixtureService,
    IdempotencyConflict,
    MissingIdempotencyKey,
    UnknownSession,
)

pytestmark = pytest.mark.unit

CORPUS_FILES = ("manifest.json", "studies.json", "labels.json")


# --------------------------------------------------------------------------
# Corpus loading
# --------------------------------------------------------------------------


def test_corpus_loads_and_checksums_every_file(service: FixtureService) -> None:
    corpus = service.corpus
    assert set(corpus.checksums) == set(CORPUS_FILES)
    assert all(len(digest) == 64 for digest in corpus.checksums.values())
    assert corpus.study_count == 6 and corpus.label_count == 2


def test_manifest_and_files_agree_on_ids(service: FixtureService) -> None:
    corpus = service.corpus
    assert set(corpus.manifest.files["studies.json"]) == {s.evidence_id for s in corpus.studies}
    assert set(corpus.manifest.files["labels.json"]) == {
        label.evidence_id for label in corpus.labels
    }


def test_every_study_uses_the_mock_namespace(service: FixtureService) -> None:
    for study in service.corpus.studies:
        assert study.study_id.startswith("MOCK-NCT-")
        assert study.outcome_summary is None
        assert study.results_provenance == "not_evaluated"


def test_labels_are_openfda_shaped_and_synthetic(service: FixtureService) -> None:
    names = {label.drug_name for label in service.corpus.labels}
    assert {"metformin", "semaglutide"} <= names
    for label in service.corpus.labels:
        assert label.source == "synthetic_openfda_shape"
        assert label.is_synthetic is True
        assert label.set_id.startswith("SET-SYN-")
        assert label.indications_and_usage and label.warnings


def test_repeated_loads_are_deterministic(service: FixtureService) -> None:
    first = load_fixture_corpus(service.settings.fixtures_dir)
    second = load_fixture_corpus(service.settings.fixtures_dir)
    assert first.checksums == second.checksums
    assert [c.chunk_id for c in first.chunks()] == [c.chunk_id for c in second.chunks()]
    assert first.stats()["chunks"] == second.stats()["chunks"]


def test_manifest_id_drift_fails_the_load(tmp_path: Path, service: FixtureService) -> None:
    _copy_corpus(service.settings.fixtures_dir, tmp_path)
    manifest = tmp_path / "manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["files"]["studies.json"] = payload["files"]["studies.json"][:-1]
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FixtureError, match="manifest lists studies"):
        load_fixture_corpus(tmp_path)


def test_malformed_record_names_the_file_and_index(tmp_path: Path, service: FixtureService) -> None:
    _copy_corpus(service.settings.fixtures_dir, tmp_path)
    studies = tmp_path / "studies.json"
    payload = json.loads(studies.read_text(encoding="utf-8"))
    payload[2]["study_id"] = "NCT01234567"  # a real-shaped id must not load
    studies.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FixtureError, match=r"studies\.json entry 2 failed validation"):
        load_fixture_corpus(tmp_path)


def test_a_fabricated_outcome_fails_the_load(tmp_path: Path, service: FixtureService) -> None:
    _copy_corpus(service.settings.fixtures_dir, tmp_path)
    studies = tmp_path / "studies.json"
    payload = json.loads(studies.read_text(encoding="utf-8"))
    payload[0]["outcome_summary"] = "Metformin cut cardiovascular events by 31%."
    studies.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FixtureError, match="forbids an outcome_summary"):
        load_fixture_corpus(tmp_path)


def _copy_corpus(src: Path, dst: Path) -> None:
    for name in CORPUS_FILES:
        (dst / name).write_bytes((src / name).read_bytes())


# --------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------


def test_sentence_offsets_point_back_at_the_source() -> None:
    text = "Metformin first line. Second sentence here! Third? "
    sentences = split_sentences(text)
    assert [s.text for s in sentences] == [
        "Metformin first line.",
        "Second sentence here!",
        "Third?",
    ]
    for sentence in sentences:
        assert text[sentence.start : sentence.end] == sentence.text


def test_chunk_ids_are_stable_and_spans_are_honest() -> None:
    text = "Metformin is widely used. " + ("Lactic acidosis is rare but serious. " * 8)
    chunks = chunk_text(text, doc_id="DOC-A", max_chars=120)
    assert [c.chunk_id for c in chunks] == [f"DOC-A#{i}" for i in range(len(chunks))]
    assert chunks, "expected at least one chunk"
    for chunk in chunks:
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert chunk.doc_id == "DOC-A"
        assert chunk.ordinal < len(chunks)


def test_empty_text_produces_no_chunks() -> None:
    assert chunk_text("   ", doc_id="DOC-EMPTY") == []


def test_section_chunks_prefix_the_heading_and_skip_blanks() -> None:
    chunks = chunk_sections(
        "LBL-X",
        [
            ("Indications", "Adjunct to diet and exercise for adults with type 2 diabetes."),
            ("Warnings", "   "),
            ("Mechanism", "Reduces hepatic glucose output and improves peripheral uptake."),
        ],
    )
    assert [c.text for c in chunks] == [
        "Indications: Adjunct to diet and exercise for adults with type 2 diabetes.",
        "Mechanism: Reduces hepatic glucose output and improves peripheral uptake.",
    ]
    assert [c.chunk_id for c in chunks] == ["LBL-X#0", "LBL-X#1"]


def test_short_sections_are_dropped_not_padded() -> None:
    """Bodies under ``min_chars`` are noise for ranking, so they never become chunks."""
    assert chunk_sections("LBL-S", [("Indications", "Too short.")]) == []


# --------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------


def test_bm25_prefers_the_document_that_concentrates_the_terms() -> None:
    index = BM25Index()
    index.add_all(
        chunk_text(
            "Lactic acidosis is a rare serious event. Acidosis monitoring is described here.",
            doc_id="rare",
            max_chars=400,
            min_chars=1,
        )
        + chunk_text(
            "Metformin is used widely in type 2 diabetes and is inexpensive.",
            doc_id="other",
            max_chars=400,
            min_chars=1,
        )
    )
    hits = index.search("lactic acidosis rare")
    assert hits[0][0].startswith("rare#")
    assert all(score > 0 for _, score in hits)
    assert len(index) == 2


def test_rrf_sums_across_legs_deterministically() -> None:
    legs = {"bm25": ["A#0", "B#0"], "vector": ["A#0", "C#0"]}
    fused = reciprocal_rank_fusion(legs)
    assert fused == reciprocal_rank_fusion(dict(legs))
    assert fused["A#0"] == pytest.approx(2 / 61)
    # Equal rank in different legs contributes equally; the caller's tie-break is id.
    assert fused["B#0"] == fused["C#0"] == pytest.approx(1 / 62)
    assert fused["A#0"] > fused["B#0"]


def test_tokenize_drops_stopwords_and_short_tokens() -> None:
    assert tokenize("What is the DOSE of metformin?") == ["dose", "metformin"]
    assert tokenize("the a an") == []


def test_vector_leg_is_reported_as_skipped(service: FixtureService) -> None:
    outcome = run_query(service.corpus, "metformin cardiovascular outcome trial")
    assert "bm25" in outcome.legs_used
    assert "vector" in outcome.legs_skipped
    assert outcome.steps_used == 6


def test_queries_are_scoped_to_the_right_source(service: FixtureService) -> None:
    label_hits = run_query(service.corpus, "What warnings does the metformin label carry?")
    assert {c.source_type for c in label_hits.citations} == {"drug_label"}
    trial_hits = run_query(service.corpus, "Which phase 3 trial studied cardiovascular outcomes?")
    assert "study" in {c.source_type for c in trial_hits.citations}


def test_unmatched_query_declares_the_gap(service: FixtureService) -> None:
    outcome = run_query(service.corpus, "zylopraxin quantum protocol")
    assert outcome.citations == []
    assert "could not find evidence" in outcome.answer
    assert "Not medical advice" in outcome.answer


def test_repeated_queries_rank_identically(service: FixtureService) -> None:
    query = "semaglutide gastrointestinal adverse events"
    first = run_query(service.corpus, query)
    second = run_query(service.corpus, query)
    assert [c.evidence_id for c in first.citations] == [c.evidence_id for c in second.citations]
    assert first.answer == second.answer


# --------------------------------------------------------------------------
# Service contract
# --------------------------------------------------------------------------


def test_chat_requires_an_idempotency_key(service: FixtureService) -> None:
    with pytest.raises(MissingIdempotencyKey):
        service.chat(session_id=None, message="metformin warnings", idempotency_key=None)
    with pytest.raises(MissingIdempotencyKey):
        service.chat(session_id=None, message="metformin warnings", idempotency_key="   ")


def test_chat_answers_extractively(service: FixtureService) -> None:
    corpus = service.corpus
    corpus_text = " ".join(chunk.text for chunk in corpus.chunks())
    response = service.chat(
        session_id=None,
        message="What does the metformin label say about warnings?",
        top_k=3,
        idempotency_key="k-extractive",
    )
    assert response.refused is False
    assert response.citations
    assert response.grounded_on == "fixture_corpus"
    assert response.usage.retrieved_chars > 0
    for citation in response.citations:
        assert citation.quote in corpus_text
        assert citation.url is None
        assert corpus.lookup(citation.evidence_id) is not None


def test_answer_passages_are_verbatim_and_fit_the_answer_budget(service: FixtureService) -> None:
    """The excerpt rule, asserted: quote a passage, size it, never amputate the tail.

    A warnings question must surface the warning the section actually states, and
    it must do so with characters copied out of the corpus - no paraphrase, and no
    silent loss of the "Sources:" line to the length guard.
    """
    limits = AgentLimits()
    query = "What warnings does the metformin label carry?"
    outcome = run_query(service.corpus, query, limits=limits)
    lines = [line for line in outcome.answer.splitlines() if line.startswith("- [")]
    assert len(lines) == len(outcome.citations) >= 1
    assert "lactic acidosis" in outcome.answer

    for line, citation in zip(lines, outcome.citations, strict=True):
        passage = line.split(") ", 1)[1].split(": ", 1)[1]
        core = passage[: -len(" ...")].rstrip() if passage.endswith(" ...") else passage
        assert core in citation.quote

    body = outcome.answer.split(f"\n\n{DISCLAIMER}")[0]
    assert len(body) <= limits.max_answer_chars
    assert "Sources:" in body


def test_identical_request_replays(service: FixtureService) -> None:
    args = {
        "session_id": None,
        "message": "Semaglutide gastrointestinal warnings",
        "top_k": 2,
        "idempotency_key": "k-replay",
    }
    first = service.chat(**args)
    second = service.chat(**args)
    assert first.replayed is False
    assert second.replayed is True
    assert second.answer_id == first.answer_id
    assert second.usage == first.usage
    assert service.usage()["replays"] >= 1


def test_same_key_different_body_is_a_conflict(service: FixtureService) -> None:
    service.chat(
        session_id=None, message="metformin dose bands", top_k=3, idempotency_key="k-conflict"
    )
    with pytest.raises(IdempotencyConflict):
        service.chat(
            session_id=None, message="metformin dose bands", top_k=4, idempotency_key="k-conflict"
        )


def test_unknown_session_is_rejected(service: FixtureService) -> None:
    with pytest.raises(UnknownSession):
        service.get_session("ses_does_not_exist")
    with pytest.raises(UnknownSession):
        service.chat(
            session_id="ses_does_not_exist", message="metformin", idempotency_key="k-unknown"
        )


def test_session_counter_and_last_answer_track_chat(service: FixtureService) -> None:
    session = service.create_session()
    assert session.message_count == 0 and session.last_answer_id is None
    response = service.chat(
        session_id=session.session_id,
        message="metformin warnings",
        idempotency_key="k-count",
    )
    updated = service.get_session(session.session_id)
    assert updated.message_count == 1
    assert updated.last_answer_id == response.answer_id


def test_stats_describe_the_in_process_ledger(service: FixtureService) -> None:
    stats = service.stats()
    assert stats["app_mode"] == "fixture"
    assert stats["load_error"] is None
    assert stats["ledger_backend"].startswith("in-process")
    assert stats["sessions"] >= 1
    assert stats["idempotency_keys"] >= 1
    assert stats["usage"]["unit"].startswith("chars")
    assert service.usage()["chats"] == stats["usage"]["chats"]


def test_service_refuses_a_deferred_mode_at_construction() -> None:
    settings = Settings(_env_file=None, app_mode="staging")  # type: ignore[arg-type]
    with pytest.raises(PhaseBoundaryError):
        FixtureService(settings)


def test_step_budget_is_enforced(service: FixtureService) -> None:
    tight = AgentLimits(max_steps=2)
    outcome = run_query(service.corpus, "metformin warnings and trial evidence", limits=tight)
    assert outcome.steps_used <= 3
    assert outcome.refused is False


def test_contracts_carry_phase_zero_defaults() -> None:
    assert StudyRecord.model_fields["results_provenance"].default == "not_evaluated"
    assert DrugLabelRecord.model_fields["source"].default == "synthetic_openfda_shape"
