from pathlib import Path
import os
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_bronze_unique_indexes_in_init_sql():
    init_sql = (REPO_ROOT / "db" / "init.sql").read_text(encoding="utf-8")
    assert "uq_nodal_settlements_utr_number" in init_sql
    assert "uq_gateway_webhooks_payload_md5" in init_sql


def test_bronze_on_conflict_guards_in_pipeline():
    pipeline_src = (REPO_ROOT / "pipelines" / "run_medallion_recon.py").read_text(encoding="utf-8")
    assert "ON CONFLICT" in pipeline_src.upper()
    assert "utr_number" in pipeline_src
    assert "md5(raw_payload::text)" in pipeline_src


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="Set RUN_DB_TESTS=1 with a running Postgres instance to execute live DB idempotency test.",
)
def test_live_postgres_bronze_idempotency():
    psycopg = pytest.importorskip("psycopg")
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        pytest.skip("DATABASE_URL is not set.")

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = 'bronze'
                  AND indexname IN (
                    'uq_nodal_settlements_utr_number',
                    'uq_gateway_webhooks_payload_md5'
                  )
                """
            )
            indexes = {row[0] for row in cur.fetchall()}
            assert indexes == {
                "uq_nodal_settlements_utr_number",
                "uq_gateway_webhooks_payload_md5",
            }
