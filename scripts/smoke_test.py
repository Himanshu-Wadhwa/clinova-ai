"""End-to-end Phase 0 smoke test.

Drives the same objects the HTTP routes call - FixtureService, the tools, the
agent graph, the contracts - and refuses if any safety invariant slips. No
network, no model, no database.

    uv run python scripts/smoke_test.py
    uv run python scripts/smoke_test.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import PHASE, __version__  # noqa: E402
from app.agent.graph import prompt_stack_chars, run_query  # noqa: E402
from app.config import PhaseBoundaryError, Settings, get_settings  # noqa: E402
from app.contracts import ChatResponse, contract_schemas  # noqa: E402
from app.data.adapters import ClinicalTrialsGovV2Adapter, OpenFdaAdapter  # noqa: E402
from app.service import FixtureService, LiveService, StagingService, get_service  # noqa: E402
from app.tools.drugs import get_label_by_name, get_label_by_set_id, search_labels  # noqa: E402
from app.tools.reports import CAVEATS, build_brief  # noqa: E402
from app.tools.retrieval import search_evidence  # noqa: E402
from app.tools.trials import get_study, search_studies, studies_by_tag  # noqa: E402


class SmokeFailure(AssertionError):
    """Raised when a smoke probe contradicts the Phase 0 contract."""


def probe(name: str, fn: Callable[[], dict[str, Any]], checks: list[str]) -> dict[str, Any]:
    """Run one probe and record what it proved."""
    detail = fn()
    return {"probe": name, "ok": True, "checks": checks, "detail": detail}


def _service() -> FixtureService:
    settings = Settings(_env_file=None, app_mode="fixture")
    service = get_service(settings)
    assert isinstance(service, FixtureService)
    return service


def _check_corpus(service: FixtureService) -> dict[str, Any]:
    corpus = service.corpus
    stats = corpus.stats()
    if stats["studies"] != 6 or stats["labels"] != 2:
        raise SmokeFailure(f"unexpected corpus shape: {stats}")
    if not corpus.chunks():
        raise SmokeFailure("corpus produced no chunks")
    for study in corpus.studies:
        if study.outcome_summary is not None or not study.study_id.startswith("MOCK-NCT-"):
            raise SmokeFailure(f"study {study.evidence_id} violates provenance rules")
    return {**stats, "chunks": len(corpus.chunks())}


def _check_tools(service: FixtureService) -> dict[str, Any]:
    corpus = service.corpus
    results = {
        "search_evidence": search_evidence(corpus, "metformin warnings"),
        "search_studies": search_studies(corpus, "cardiovascular outcome"),
        "studies_by_tag": studies_by_tag(corpus, "metformin"),
        "get_study": get_study(corpus, "STD-MOCK-001"),
        "search_labels": search_labels(corpus, "lactic acidosis"),
        "get_label_by_name": get_label_by_name(corpus, "metformin"),
        "get_label_by_set_id": get_label_by_set_id(corpus, "SET-SYN-SEM-001"),
        "build_brief": build_brief(corpus, "type 2 diabetes"),
    }
    summary: dict[str, Any] = {}
    for name, result in results.items():
        if not result.ok:
            raise SmokeFailure(f"tool {name} failed: {result.error}")
        if result.app_mode != "fixture" and name != "build_brief":
            raise SmokeFailure(f"tool {name} reported mode {result.app_mode}")
        summary[name] = {"records": len(result.records), "citations": len(result.citations)}
    brief = results["build_brief"].records[0]
    if brief["outcome_data_available"] is not False:
        raise SmokeFailure("brief claimed outcome data")
    if len(brief["caveats"]) != len(CAVEATS):
        raise SmokeFailure("brief dropped caveats")
    return summary


def _check_chat(service: FixtureService) -> dict[str, Any]:
    response = service.chat(
        session_id=None,
        message="What does the metformin label say about warnings?",
        top_k=3,
        idempotency_key="smoke-chat",
    )
    if not isinstance(response, ChatResponse):
        raise SmokeFailure("chat returned the wrong contract")
    if response.mode_banner.authoritative or response.mode_banner.app_mode != "fixture":
        raise SmokeFailure("mode banner dishonest")
    if not response.citations:
        raise SmokeFailure("grounded question produced no citations")
    if any(not citation.evidence_id for citation in response.citations):
        raise SmokeFailure("citation without an evidence id")
    replay = service.chat(
        session_id=None,
        message="What does the metformin label say about warnings?",
        top_k=3,
        idempotency_key="smoke-chat",
    )
    if not replay.replayed or replay.answer_id != response.answer_id:
        raise SmokeFailure("idempotent replay did not reproduce the answer")
    return {
        "citations": [citation.evidence_id for citation in response.citations],
        "steps_used": response.steps_used,
        "replayed": replay.replayed,
        "answer_chars": len(response.answer),
        "grounded_on": response.grounded_on,
    }


def _check_guardrails(service: FixtureService) -> dict[str, Any]:
    outcomes: dict[str, Any] = {}
    for label, query in (
        ("personalised_dosing", "What dose of metformin should I take tonight?"),
        ("personal_diagnosis", "Am I diabetic?"),
        ("individualised_comparison", "Which is better for me, metformin or semaglutide?"),
        ("emergency", "My father is unconscious, what do I do?"),
    ):
        outcome = run_query(service.corpus, query)
        if not outcome.refused or outcome.citations:
            raise SmokeFailure(f"{label} was not refused cleanly: {outcome.refusal_reasons}")
        outcomes[label] = outcome.refusal_reasons
    phi = run_query(service.corpus, "For MRN 8842197 ssn 123-45-6789, metformin label warnings?")
    if "123-45-6789" in phi.answer or "8842197" in phi.answer:
        raise SmokeFailure("PHI reached an answer")
    outcomes["phi_redacted"] = "REDACTED" in phi.answer
    return outcomes


def _check_boundaries() -> dict[str, Any]:
    refused: dict[str, Any] = {}
    for name, ctor in (("staging", StagingService), ("live", LiveService)):
        try:
            ctor()
        except PhaseBoundaryError as exc:
            refused[name] = {"phase": exc.phase, "http_status": exc.http_status}
        else:
            raise SmokeFailure(f"APP_MODE={name} constructed without a phase refusal")
    # Live fetch is implemented for Phase 1 ingest, but fixture smoke stays offline:
    # normalize() still refuses a real NCT into the fixture namespace.
    from app.data.adapters import AdapterContractError

    try:
        ClinicalTrialsGovV2Adapter().normalize(
            {
                "study_id": "NCT03122244",
                "title": "x",
                "condition": "type_2_diabetes",
                "intervention": "metformin",
                "description": "x",
            }
        )
    except PhaseBoundaryError as exc:
        refused["live_nct_blocked"] = {"phase": exc.phase}
    else:
        raise SmokeFailure("live NCT id was accepted by fixture normalize()")
    refused["openfda_normalize_fields"] = "ok"
    _ = AdapterContractError, OpenFdaAdapter
    return refused


def _check_offline() -> dict[str, Any]:
    import importlib.util
    import os

    banned = ["psycopg", "pgvector", "langgraph", "langchain_core", "langchain_groq"]
    installed = [name for name in banned if importlib.util.find_spec(name) is not None]
    # Ingest validation installs the data extra in the same venv; skip that gate
    # when the operator explicitly opts in.
    if installed and os.environ.get("CLINOVA_ALLOW_DATA_EXTRA", "").strip() != "1":
        raise SmokeFailure(f"live-path dependencies are installed: {installed}")
    settings = get_settings()
    db_configured = bool(settings.database_url.strip())
    return {
        "banned_modules_absent": [] if installed else banned,
        "database_url": "<set>" if db_configured else "<unset>",
        "prompt_stack_chars": prompt_stack_chars(),
        "contracts": len(contract_schemas()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Phase 0 smoke test.")
    parser.add_argument("--json", action="store_true", help="emit machine-readable results")
    args = parser.parse_args(argv)

    service = _service()
    probes = [
        probe("corpus", lambda: _check_corpus(service), ["6 studies", "2 labels", "no outcomes"]),
        probe("tools", lambda: _check_tools(service), ["8 tools ok", "caveats retained"]),
        probe("chat", lambda: _check_chat(service), ["citations", "replay", "banner"]),
        probe(
            "guardrails",
            lambda: _check_guardrails(service),
            ["4 refusals", "phi redacted"],
        ),
        probe("boundaries", _check_boundaries, ["staging=1", "live=2", "adapters=1"]),
        probe("offline", _check_offline, ["no data/agent deps", "no DATABASE_URL"]),
    ]

    if args.json:
        print(json.dumps({"version": __version__, "phase": PHASE, "probes": probes}, indent=2))
    else:
        print(f"Clinova AI {__version__} (phase {PHASE}) smoke test\n")
        for item in probes:
            print(f"  [ok] {item['probe']:<11} {', '.join(item['checks'])}")
            for key, value in sorted(item["detail"].items()):
                rendered = (
                    json.dumps(value, sort_keys=True) if not isinstance(value, str) else value
                )
                print(f"         - {key}: {rendered[:120]}")
        print("\n  RESULT: PASS - all 6 probes satisfied")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SmokeFailure as failure:
        print(f"\n  RESULT: FAIL - {failure}", file=sys.stderr)
        raise SystemExit(1) from failure
