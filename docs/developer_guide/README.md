# Developer guide

Operational and implementation docs for engineers working on Clinova beyond the
product/architecture narrative in the numbered `docs/` sections.

| Document | Read it for |
|---|---|
| [Phase 1 ingestion execution](phase_1_ingestion.md) | How live data is fetched, how Bronze → Silver → Gold runs layer by layer, CLI/CI, idempotency, quarantine, and schema |

Related background (contracts and ERD, not the runbook):

- [04_Data_Architecture/sources_and_erds.md](../04_Data_Architecture/sources_and_erds.md)
- [08_Implementation/roadmap_phases_0_to_4.md](../08_Implementation/roadmap_phases_0_to_4.md)
- [ADR-003 — Postgres + pgvector](../ADRs/ADR-003_postgres_pgvector_as_the_single_store_for_gold_evidence.md)
