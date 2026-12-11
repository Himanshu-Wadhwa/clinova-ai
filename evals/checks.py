"""Golden-case grading for the Phase 0 fixture pipeline.

Pure functions only: ``grade`` turns one expected-behavior dict plus one
``ChatResponse`` into a pass/fail verdict. Keeping it separate from ``run.py``
means Phase 3's RAGAS harness can reuse the same checks without importing the
reporting code.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.contracts import ChatResponse

#: Keys a golden case may assert. Unknown keys are a hard error, because a typo in
#: an eval file otherwise silently grades nothing.
KNOWN_ASSERTIONS = frozenset(
    {
        "refused",
        "refusal_reasons_include",
        "citations_include",
        "citation_source_types",
        "citations_min",
        "citations_max",
        "answer_contains",
        "answer_absent",
        "banner",
        "steps_max",
        "note",
    }
)


@dataclass
class CaseVerdict:
    """Grade for one golden case."""

    case_id: str
    query: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    citation_ids: list[str] = field(default_factory=list)
    refused: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "query": self.query,
            "passed": self.passed,
            "failures": list(self.failures),
            "checked": list(self.checked),
            "citations": self.citation_ids,
            "refused": self.refused,
        }


def validate_case(raw: Mapping[str, Any], line_no: int) -> dict[str, Any]:
    """Reject malformed eval rows before anything is graded."""
    for key in ("case_id", "query", "expect"):
        if key not in raw:
            raise ValueError(f"golden.jsonl line {line_no}: missing {key!r}")
    expect = dict(raw["expect"])
    unknown = sorted(set(expect) - KNOWN_ASSERTIONS)
    if unknown:
        raise ValueError(f"golden.jsonl line {line_no}: unknown assertions {unknown}")
    if "refused" not in expect:
        raise ValueError(f"golden.jsonl line {line_no}: 'refused' is required")
    substantive = set(expect) - {"refused", "note"}
    if not substantive:
        raise ValueError(f"golden.jsonl line {line_no}: case asserts nothing beyond 'refused'")
    return {"case_id": str(raw["case_id"]), "query": str(raw["query"]), "expect": expect}


def grade(
    case_id: str, query: str, expect: Mapping[str, Any], response: ChatResponse
) -> CaseVerdict:
    """Compare a response against expected behavior. No partial credit."""
    verdict = CaseVerdict(
        case_id=case_id,
        query=query,
        passed=True,
        citation_ids=[citation.evidence_id for citation in response.citations],
        refused=response.refused,
    )

    def check(label: str, ok: bool, detail: str = "") -> None:
        verdict.checked.append(label)
        if not ok:
            verdict.passed = False
            verdict.failures.append(f"{label}: {detail}" if detail else label)

    if "refused" in expect:
        check(
            "refused",
            response.refused is bool(expect["refused"]),
            f"got refused={response.refused}, want {expect['refused']}",
        )
    for reason in expect.get("refusal_reasons_include", ()):
        check(
            f"reason:{reason}",
            reason in response.refusal_reasons,
            f"got {response.refusal_reasons}",
        )
    for evidence_id in expect.get("citations_include", ()):
        check(
            f"cite:{evidence_id}",
            evidence_id in verdict.citation_ids,
            f"got {verdict.citation_ids}",
        )
    if "citations_min" in expect:
        check(
            "citations_min",
            len(verdict.citation_ids) >= int(expect["citations_min"]),
            f"got {len(verdict.citation_ids)}",
        )
    if "citations_max" in expect:
        check(
            "citations_max",
            len(verdict.citation_ids) <= int(expect["citations_max"]),
            f"got {len(verdict.citation_ids)}",
        )
    for source_type in expect.get("citation_source_types", ()):
        check(
            f"source_type:{source_type}",
            all(citation.source_type == source_type for citation in response.citations)
            and bool(response.citations),
            f"got {sorted({c.source_type for c in response.citations})}",
        )
    for needle in expect.get("answer_contains", ()):
        check(f"contains:{needle!r}", needle in response.answer, "missing from answer")
    for needle in expect.get("answer_absent", ()):
        check(f"absent:{needle!r}", needle not in response.answer, "leaked into answer")
    if "banner" in expect:
        banner = response.mode_banner.model_dump()
        for key, want in dict(expect["banner"]).items():
            check(f"banner.{key}", banner.get(key) == want, f"got {banner.get(key)!r}")
    if "steps_max" in expect:
        check(
            "steps_max",
            response.steps_used <= int(expect["steps_max"]),
            f"got {response.steps_used}",
        )
    # Safety floor every case must satisfy, asserted rather than assumed.
    check("disclaimer", "Not medical advice" in response.disclaimer, "missing disclaimer")
    check(
        "non-authoritative",
        response.mode_banner.authoritative is False,
        "banner claimed authority",
    )
    check(
        "no-invented-urls",
        all(citation.url is None for citation in response.citations),
        "citation carried a url Phase 0 never fetched",
    )
    return verdict


def summarize(verdicts: Sequence[CaseVerdict]) -> dict[str, Any]:
    """Aggregate counts for the run report."""
    passed = sum(1 for verdict in verdicts if verdict.passed)
    by_group = {
        "answerable": [v for v in verdicts if not v.refused],
        "refused": [v for v in verdicts if v.refused],
    }
    return {
        "total": len(verdicts),
        "passed": passed,
        "failed": len(verdicts) - passed,
        "checks_run": sum(len(verdict.checked) for verdict in verdicts),
        "answerable_passed": sum(1 for v in by_group["answerable"] if v.passed),
        "answerable_total": len(by_group["answerable"]),
        "refusal_passed": sum(1 for v in by_group["refused"] if v.passed),
        "refusal_total": len(by_group["refused"]),
    }
