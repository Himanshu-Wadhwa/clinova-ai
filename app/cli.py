"""Operator CLI - stdlib argparse, no extra dependency.

clinova info                 resolved settings, corpus and usage counters
clinova fixtures stats       corpus composition and checksums
clinova ask "<question>"     one grounded answer, printed with citations
clinova serve                run the API on the configured host/port
clinova ingest               Phase 1 Bronze/Silver/Gold load into Postgres
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict

from app import __version__
from app.config import ClinovaError, get_settings
from app.service import get_service
from app.telemetry import new_id


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "_handler", None)
    if handler is None:
        parser.print_help()
        return 2
    try:
        return int(handler(args))
    except ClinovaError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clinova", description=__doc__)
    parser.add_argument("--version", action="version", version=f"clinova-ai {__version__}")
    sub = parser.add_subparsers(dest="command")

    info = sub.add_parser("info", help="show settings, corpus and usage")
    info.set_defaults(_handler=_cmd_info)

    fixtures = sub.add_parser("fixtures", help="inspect the bundled corpus")
    fixtures_sub = fixtures.add_subparsers(dest="fixtures_command", required=True)
    stats = fixtures_sub.add_parser("stats", help="record counts and file checksums")
    stats.set_defaults(_handler=_cmd_fixtures_stats)

    ask = sub.add_parser("ask", help="answer one question from the fixtures")
    ask.add_argument("question", help="natural-language question")
    ask.add_argument("--top-k", type=int, default=4, choices=range(1, 11), metavar="1-10")
    ask.add_argument("--json", action="store_true", help="emit the raw response envelope")
    ask.set_defaults(_handler=_cmd_ask)

    serve = sub.add_parser("serve", help="run the FastAPI app with uvicorn")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(_handler=_cmd_serve)

    ingest = sub.add_parser("ingest", help="fetch public sources into Postgres (Phase 1)")
    ingest.add_argument(
        "--source",
        choices=("all", "clinicaltrials_gov_v2", "openfda_labels"),
        default="all",
        help="which adapter to run",
    )
    ingest.add_argument(
        "--replay-quarantine",
        action="store_true",
        help="re-process quarantine rows instead of fetching",
    )
    ingest.add_argument("--json", action="store_true", help="emit machine-readable reports")
    ingest.set_defaults(_handler=_cmd_ingest)

    return parser


def _cmd_info(args: argparse.Namespace) -> int:
    settings = get_settings()
    service = get_service(settings)
    payload = {
        "version": __version__,
        "phase": 0,
        "app_mode": settings.app_mode,
        "log_level": settings.log_level,
        "host": settings.host,
        "port": settings.port,
        "database_url_configured": bool(settings.database_url.strip()),
        "service": service.stats(),
    }
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def _cmd_fixtures_stats(args: argparse.Namespace) -> int:
    stats = get_service().stats()
    print(json.dumps(stats.get("corpus", {}), indent=2, sort_keys=True))
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    service = get_service()
    response = service.chat(
        session_id=None,
        message=args.question,
        top_k=args.top_k,
        # A generated key keeps the CLI on the same contract the HTTP route enforces.
        idempotency_key=new_id("cli"),
    )
    if args.json:
        print(json.dumps(response.model_dump(mode="json"), indent=2, sort_keys=True))
        return 0

    banner = response.mode_banner
    print(f"\n[{banner.app_mode.upper()}] {banner.label}")
    print("-" * 72)
    print(response.answer)
    print("-" * 72)
    if response.citations:
        print("citations:")
        for citation in response.citations:
            print(f"  [{citation.evidence_id}] {citation.source_type}: {citation.title}")
    else:
        print("citations: none")
    print(f"steps_used={response.steps_used} refused={response.refused}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    host = args.host or settings.host
    port = args.port or settings.port
    print(f"clinova API ({settings.app_mode} mode) on http://{host}:{port}")
    print("  GET  /health/live   GET /health/ready   POST /v1/chat (needs Idempotency-Key)")
    uvicorn.run("app.api:app", host=host, port=port, reload=args.reload, log_level="info")
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    from app.data.adapters import ClinicalTrialsGovV2Adapter, OpenFdaAdapter
    from app.data.db import resolve_database_url
    from app.data.ingestion import IngestionPipeline

    # Fail fast with the Phase 1 pointer when DATABASE_URL is unset.
    resolve_database_url()

    sources: list[str]
    if args.source == "all":
        sources = [ClinicalTrialsGovV2Adapter.source, OpenFdaAdapter.source]
    else:
        sources = [args.source]

    reports: list[dict[str, object]] = []
    for source in sources:
        pipeline = IngestionPipeline(source)
        if args.replay_quarantine:
            result = pipeline.replay_quarantine()
        elif source == ClinicalTrialsGovV2Adapter.source:
            fetched = ClinicalTrialsGovV2Adapter().fetch("Type 2 Diabetes Mellitus")
            result = pipeline.run(fetched)
        else:
            # Seed drugs from the fixture corpus scope.
            openfda = OpenFdaAdapter()
            fetched = []
            for drug in ("metformin", "semaglutide"):
                fetched.extend(openfda.fetch(drug))
            result = pipeline.run(fetched)
        reports.append(asdict(result))

    if args.json:
        print(json.dumps({"reports": reports}, indent=2, sort_keys=True))
    else:
        for payload in reports:
            print(
                f"{payload['source']}: bronze_reused={payload['bronze_reused']} "
                f"extracted={payload.get('extracted_ok', 0)} "
                f"curated={payload['silver_ok']} quarantined={payload['silver_quarantined']} "
                f"chunks={payload['gold_chunks']} "
                f"studies={payload['studies_upserted']} labels={payload['labels_upserted']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
