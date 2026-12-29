#!/usr/bin/env bash
# Manual local validation for the Phase 1 ingest path against Neon (or compose).
#
# Prerequisites:
#   1. .env contains DATABASE_URL (gitignored) — Neon or local pgvector
#   2. Rotate any password that was pasted into chat before sharing the repo
#   3. Python 3.12 via uv / the clinova venv
#
# Run from the clinova-ai repo root:
#   chmod +x scripts/validate_ingest_local.sh
#   ./scripts/validate_ingest_local.sh
#
# Or run each STEP block yourself one at a time.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

if [[ -f /Users/perumalla.sambasivaharikrishna/Documents/.clinova-ai/bin/activate ]]; then
  # shellcheck disable=SC1091
  source /Users/perumalla.sambasivaharikrishna/Documents/.clinova-ai/bin/activate
  export UV_PROJECT_ENVIRONMENT=/Users/perumalla.sambasivaharikrishna/Documents/.clinova-ai
fi

echo "=== STEP 1: confirm .env is present and gitignored ==="
test -f .env || { echo "missing .env — copy .env.example and set DATABASE_URL"; exit 1; }
git check-ignore -v .env
grep -q '^DATABASE_URL=.\+' .env || { echo "DATABASE_URL is empty in .env"; exit 1; }
echo "ok"

echo "=== STEP 2: install data extras (psycopg, pgvector) ==="
uv sync --frozen --extra data
export CLINOVA_ALLOW_DATA_EXTRA=1
# Corporate SSL-inspecting proxies often break Python's trust store while curl works.
# Prefer installing the org CA into SSL_CERT_FILE; otherwise for local only:
#   INGEST_SSL_VERIFY=false
echo "ok"

echo "=== STEP 3: connectivity probe ==="
uv run python - <<'PY'
from sqlalchemy import create_engine, text
from app.config import get_settings, reset_settings_cache
reset_settings_cache()
url = get_settings().database_url.strip()
assert url, "DATABASE_URL unset"
engine = create_engine(url, pool_pre_ping=True)
with engine.connect() as conn:
    one = conn.execute(text("SELECT 1")).scalar()
    assert one == 1
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    ver = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()
    print(f"connected; pgvector={ver!r}")
PY

echo "=== STEP 4: alembic upgrade head ==="
uv run alembic -c migrations/alembic.ini upgrade head
uv run alembic -c migrations/alembic.ini current
echo "ok"

echo "=== STEP 5: first ingest (bounded pages/limits from .env) ==="
uv run clinova ingest --source all --json | tee /tmp/clinova-ingest-1.json
echo "ok"

echo "=== STEP 6: second ingest must be idempotent (bronze_reused) ==="
uv run clinova ingest --source all --json | tee /tmp/clinova-ingest-2.json
uv run python - <<'PY'
import json
from pathlib import Path
reports = json.loads(Path("/tmp/clinova-ingest-2.json").read_text())["reports"]
assert reports, "empty reports"
for row in reports:
    assert row["bronze_reused"] is True, row
print("idempotency ok")
PY

echo "=== STEP 7: row counts ==="
uv run python - <<'PY'
from sqlalchemy import create_engine, text
from app.config import get_settings, reset_settings_cache
reset_settings_cache()
engine = create_engine(get_settings().database_url, pool_pre_ping=True)
tables = (
    "bronze.snapshots",
    "silver.extracted_studies",
    "silver.extracted_labels",
    "silver.studies",
    "silver.labels",
    "silver.quarantine",
    "gold.chunks",
)
with engine.connect() as conn:
    for table in tables:
        n = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
        print(f"{table}: {n}")
PY

echo
echo "All local ingest validation steps passed."
