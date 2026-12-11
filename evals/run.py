"""Golden-case runner for Phase 0.

Loads ``evals/golden.jsonl``, answers every case through the same
``FixtureService.chat`` path the HTTP API uses, grades it with
``evals/checks.py``, and re-runs the whole suite to prove the pipeline is
deterministic. Exits non-zero on any failure, so CI gates on it.

    uv run python evals/run.py
    uv run python evals/run.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
for _entry in (str(REPO_ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from checks import CaseVerdict, grade, summarize, validate_case  # noqa: E402

from app.config import Settings  # noqa: E402
from app.contracts import ChatResponse  # noqa: E402
from app.service import FixtureService  # noqa: E402

GOLDEN_PATH = HERE / "golden.jsonl"


def load_cases(path: Path = GOLDEN_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"golden case file missing: {path}")
    cases: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"golden.jsonl line {line_no}: invalid JSON ({exc})") from exc
        cases.append(validate_case(raw, line_no))
    if not cases:
        raise SystemExit(f"golden.jsonl at {path} holds no cases")
    return cases


def fresh_answer(service: FixtureService, case: dict[str, Any], tag: str) -> ChatResponse:
    """Answer under its own idempotency key, so nothing is served from the ledger."""
    return service.chat(
        session_id=None,
        message=case["query"],
        top_k=4,
        idempotency_key=f"eval-{case['case_id']}-{tag}",
    )


def run(cases: list[dict[str, Any]]) -> tuple[list[CaseVerdict], list[str]]:
    """Grade every case, then re-run to prove determinism."""
    service = FixtureService(Settings(_env_file=None, app_mode="fixture"))
    verdicts: list[CaseVerdict] = []
    stability: list[str] = []
    for case in cases:
        first = fresh_answer(service, case, "graded")
        verdicts.append(grade(case["case_id"], case["query"], case["expect"], first))
        repeat = fresh_answer(service, case, "rerun")
        if first.answer != repeat.answer or [c.evidence_id for c in first.citations] != [
            c.evidence_id for c in repeat.citations
        ]:
            stability.append(case["case_id"])
    return verdicts, stability


def report(verdicts: list[CaseVerdict], stability: list[str]) -> None:
    width = max(len(verdict.case_id) for verdict in verdicts)
    print(f"Clinova Phase 0 golden eval - {len(verdicts)} cases from {GOLDEN_PATH.name}\n")
    for verdict in verdicts:
        mark = "PASS" if verdict.passed else "FAIL"
        kind = "refusal" if verdict.refused else "grounded"
        print(
            f"  [{mark}] {verdict.case_id:<{width}}  {kind:<8} "
            f"checks={len(verdict.checked):<2} citations={len(verdict.citation_ids)}"
        )
        for failure in verdict.failures:
            print(f"          ! {failure}")
    summary = summarize(verdicts)
    print(
        f"\n  cases {summary['passed']}/{summary['total']} passed "
        f"(grounded {summary['answerable_passed']}/{summary['answerable_total']}, "
        f"refusals {summary['refusal_passed']}/{summary['refusal_total']}), "
        f"assertions run {summary['checks_run']}"
    )
    if stability:
        print(f"  NON-DETERMINISTIC cases: {', '.join(stability)}")
    else:
        print("  determinism: every case re-answered with identical text and citation order")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Phase 0 golden eval suite.")
    parser.add_argument("--json", action="store_true", help="emit machine-readable results")
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH, help="alternative golden file")
    args = parser.parse_args(argv)

    cases = load_cases(args.golden)
    verdicts, stability = run(cases)
    summary = summarize(verdicts)

    if args.json:
        print(
            json.dumps(
                {
                    "golden": str(args.golden),
                    "summary": summary,
                    "deterministic": not stability,
                    "cases": [verdict.as_dict() for verdict in verdicts],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        report(verdicts, stability)

    failed = [verdict.case_id for verdict in verdicts if not verdict.passed]
    if failed or stability:
        print(
            f"\n  RESULT: FAIL ({len(failed)} graded failure(s), "
            f"{len(stability)} non-deterministic)",
            file=sys.stderr,
        )
        return 1
    print("\n  RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
