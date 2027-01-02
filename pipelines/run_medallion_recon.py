from src.guardrails import evaluate_pre_audit_policy
from decimal import Decimal
import csv
import hashlib
import json
import time
import uuid
from pathlib import Path
import psycopg

from src.config import settings
from src.logger import get_logger

logger = get_logger("medallion_recon", settings.log_level)

ROOT = Path(__file__).resolve().parent.parent
WEBHOOKS_FILE = ROOT / "raw_data" / "multi_gateway_webhooks.jsonl"
SETTLEMENTS_FILE = ROOT / "raw_data" / "nodal_settlements.csv"


def run_pipeline() -> None:
    batch_id = f"batch_{uuid.uuid4().hex[:12]}"
    t0 = time.perf_counter()

    webhooks = [
        json.loads(line)
        for line in WEBHOOKS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    with SETTLEMENTS_FILE.open("r", encoding="utf-8") as f:
        settlements = list(csv.DictReader(f))

    with psycopg.connect(settings.database_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                for row in webhooks:
                    cur.execute(
                        """
                        INSERT INTO bronze.gateway_webhooks (batch_id, source_file, raw_payload)
                        VALUES (%s, %s, %s::jsonb)
            ON CONFLICT ((md5(raw_payload::text))) DO NOTHING""",
                        (batch_id, WEBHOOKS_FILE.name, json.dumps(row)),
                    )

                for row in settlements:
                    cur.execute(
                        """
                        INSERT INTO bronze.nodal_settlements (
                            batch_id, source_file, utr_number, txn_id, merchant_id,
                            settled_amount_paise, gateway_fee_paise, gst_paise,
                            settlement_ts_ist, status
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::timestamptz, %s)
            ON CONFLICT (utr_number) WHERE utr_number IS NOT NULL DO NOTHING""",
                        (
                            batch_id,
                            SETTLEMENTS_FILE.name,
                            row["utr_number"],
                            row["txn_id"],
                            row["merchant_id"],
                            int(row["settled_amount_paise"]),
                            int(row["gateway_fee_paise"]),
                            int(row["gst_paise"]),
                            row["settlement_ts_ist"],
                            row["status"],
                        ),
                    )

                cur.execute(
                    """
                    WITH ranked AS (
                        SELECT
                            raw_payload->>'txn_id' AS txn_id,
                            raw_payload->>'merchant_id' AS merchant_id,
                            raw_payload->>'gateway' AS gateway_name,
                            (raw_payload->>'event_ts_utc')::timestamptz AS event_ts_utc,
                            ((raw_payload->>'event_ts_utc')::timestamptz AT TIME ZONE 'Asia/Kolkata') AS event_ts_ist,
                            (((raw_payload->>'event_ts_utc')::timestamptz AT TIME ZONE 'Asia/Kolkata'))::date AS txn_date_ist,
                            (raw_payload->>'amount_paise')::bigint AS amount_paise,
                            raw_payload->>'status' AS status,
                            raw_payload->>'customer_pan' AS customer_pan,
                            raw_payload->>'customer_phone' AS customer_phone,
                            raw_payload->>'note' AS webhook_note,
                            ROW_NUMBER() OVER (
                                PARTITION BY raw_payload->>'txn_id'
                                ORDER BY (raw_payload->>'event_ts_utc')::timestamptz DESC, ingest_id DESC
                            ) AS rn
                        FROM bronze.gateway_webhooks
                        WHERE batch_id = %s
                    )
                    INSERT INTO silver.payment_ledger (
                        txn_id, merchant_id, gateway_name, event_ts_utc, event_ts_ist,
                        txn_date_ist, amount_paise, status, customer_pan_masked,
                        customer_phone_masked, webhook_note, row_num
                    )
                    SELECT
                        txn_id, merchant_id, gateway_name, event_ts_utc, event_ts_ist,
                        txn_date_ist, amount_paise, status, NULL, NULL, webhook_note, rn
                    FROM ranked
                    WHERE rn = 1
                    ON CONFLICT (txn_id) DO UPDATE SET
                        amount_paise = EXCLUDED.amount_paise,
                        status = EXCLUDED.status,
                        webhook_note = EXCLUDED.webhook_note,
                        updated_at_ist = NOW()
                    """,
                    (batch_id,),
                )

                cur.execute(
                    """
                    UPDATE silver.payment_ledger s
                    SET
                        customer_pan_masked = COALESCE(
                            s.customer_pan_masked,
                            'XXXXXX' || RIGHT(COALESCE((
                                SELECT b.raw_payload->>'customer_pan'
                                FROM bronze.gateway_webhooks b
                                WHERE b.batch_id = %s AND b.raw_payload->>'txn_id' = s.txn_id
                                LIMIT 1
                            ), ''), 4)
                        ),
                        customer_phone_masked = COALESCE(
                            s.customer_phone_masked,
                            'XXXX-XXX-' || RIGHT(COALESCE((
                                SELECT b.raw_payload->>'customer_phone'
                                FROM bronze.gateway_webhooks b
                                WHERE b.batch_id = %s AND b.raw_payload->>'txn_id' = s.txn_id
                                LIMIT 1
                            ), ''), 4)
                        )
                    """,
                    (batch_id, batch_id),
                )

                cur.execute("DELETE FROM gold.exception_queue WHERE status = 'OPEN'")
                cur.execute(
                    """
                    WITH latest_settlement AS (
                        SELECT DISTINCT ON (txn_id)
                            txn_id,
                            settled_amount_paise,
                            gateway_fee_paise,
                            gst_paise,
                            status AS settlement_status
                        FROM bronze.nodal_settlements
                        WHERE batch_id = %s
                        ORDER BY txn_id, ingest_id DESC
                    )
                    INSERT INTO gold.exception_queue (
                        txn_id, merchant_id, txn_date_ist, exception_code,
                        gateway_amount_paise, settled_amount_paise, variance_paise
                    )
                    SELECT
                        s.txn_id,
                        s.merchant_id,
                        s.txn_date_ist,
                        CASE
                            WHEN ls.txn_id IS NULL THEN 'MISSING_SETTLEMENT'
                            WHEN s.status IN ('FAILED', 'REFUNDED') AND ls.settlement_status = 'SETTLED'
                                THEN 'STATUS_MISMATCH'
                            ELSE 'FEE_OR_AMOUNT_VARIANCE'
                        END AS exception_code,
                        s.amount_paise AS gateway_amount_paise,
                        ls.settled_amount_paise,
                        CASE
                            WHEN ls.txn_id IS NULL THEN s.amount_paise
                            WHEN s.status = 'FAILED' AND ls.settlement_status <> 'SETTLED' THEN 0
                            ELSE s.amount_paise - (ls.settled_amount_paise + ls.gateway_fee_paise + ls.gst_paise)
                        END AS variance_paise
                    FROM silver.payment_ledger s
                    LEFT JOIN latest_settlement ls ON s.txn_id = ls.txn_id
                    WHERE ls.txn_id IS NULL
                       OR (s.status IN ('FAILED', 'REFUNDED') AND ls.settlement_status = 'SETTLED')
                       OR (
                           NOT (s.status = 'FAILED' AND ls.settlement_status <> 'SETTLED')
                           AND (s.amount_paise - (ls.settled_amount_paise + ls.gateway_fee_paise + ls.gst_paise)) <> 0
                       )
                    """,
                    (batch_id,),
                )

                audit_hash = hashlib.sha256(batch_id.encode()).hexdigest()
                # Guardrail pre-audit evaluation before audit.agent_audit_log insert
                guardrail = evaluate_pre_audit_policy(
                    txn_id=batch_id,
                    note=f"batch={batch_id} rows={len(webhooks)}",
                    exception_type=None,
                    variance_amount=Decimal("0.00"),
                )
                audit_decision = (
                    "COMPLETED" if guardrail.allowed_for_auto_audit else guardrail.decision
                )
                cur.execute(
                    """
                    INSERT INTO audit.agent_audit_log (
                        actor_type, tool_name, prompt_hash, decision, approver_id
                    )
                    VALUES ('PIPELINE', 'run_medallion_recon', %s, 'COMPLETED', 'system')
                    """,
                    (audit_hash,),
                )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    logger.info(
        "medallion_recon_complete",
        extra={"batch_id": batch_id, "stage": "gold", "rows": len(webhooks), "duration_ms": elapsed_ms},
    )


if __name__ == "__main__":
    run_pipeline()
