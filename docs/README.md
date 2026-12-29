# Clinova AI — documentation map

Phase 0 (fixture chat path) remains the offline, CI-verified demo surface. Phase 1
adds the live **ingest write path** (Bronze → Silver → Gold into Postgres); the
operator runbook lives under [developer_guide](developer_guide/README.md). Where a
document describes a later phase that is not yet executable, it says so up front and
points at the code that currently refuses with `PhaseBoundaryError`.

| Section | Read it for |
|---|---|
| [01_Onboarding](01_Onboarding/windows_cmd.md) | Getting a running checkout on Windows CMD, PowerShell or a POSIX shell, plus the traps that actually bite |
| [02_Product](02_Product/charter_and_mvp_cut_line.md) | What Clinova is for, and the line between the MVP and the wishlist |
| [03_Architecture](03_Architecture/system_architecture.md) | Component inventory, dependency direction, [Mermaid diagrams](03_Architecture/diagrams.md) |
| [04_Data_Architecture](04_Data_Architecture/sources_and_erds.md) | Public sources, ERD, Bronze/Silver/Gold, the `studies`/`labels` split |
| [05_Agent_Engineering](05_Agent_Engineering/harness_and_tools.md) | The bounded pipeline, tool contracts, budgets and stop conditions |
| [06_Evaluation](06_Evaluation/golden_set_and_ragas_plan.md) | The deterministic golden harness now, RAGAS and entailment in Phase 3 |
| [07_Security](07_Security/guardrails_and_threat_model.md) | Refusals, PHI posture, log redaction, and the Phase 0 threat list |
| [08_Implementation](08_Implementation/roadmap_phases_0_to_4.md) | Phase entry/exit criteria and what is deliberately absent |
| [09_Deployment](09_Deployment/lifecycle_and_targets.md) | Container lifecycle, Cloud Run vs Streamlit fallback |
| [10_Squad_Collaboration](10_Squad_Collaboration/workstreams_and_review.md) | Workstreams, git workflow, review rules |
| [11_Demo_and_Submission](11_Demo_and_Submission/demo_script_and_uat_checklist.md) | Five-minute demo script and the UAT checklist |
| [developer_guide](developer_guide/README.md) | Phase 1 ingest execution: layer-by-layer Bronze/Silver/Gold runbook |
| [ADRs](ADRs/ADR-001_fixture_first_transport_neutral_service.md) | Seven accepted decisions with their consequences for later phases |

## How claims are backed

Nothing in these documents is the only evidence for a statement about behaviour.
Each claim names the file that implements it and the command that proves it:

```bash
uv run pytest -q                                     # 120 tests, network blocked
uv run python evals/run.py                           # 14 golden cases
uv run python scripts/verify_environment.py          # environment + wiring table
uv run python scripts/smoke_test.py                  # real HTTP round-trip on localhost
```
