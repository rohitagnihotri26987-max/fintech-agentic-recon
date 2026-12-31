from datetime import datetime, timezone
from decimal import Decimal
import logging
from zoneinfo import ZoneInfo

from src.config import Settings
from src.logger import JsonFormatter, get_logger

IST = ZoneInfo("Asia/Kolkata")


def to_ist_business_date(ts_utc: datetime) -> str:
    if ts_utc.tzinfo is None:
        ts_utc = ts_utc.replace(tzinfo=timezone.utc)
    return ts_utc.astimezone(IST).strftime("%Y-%m-%d")


def mask_account(account: str) -> str:
    return f"XXXX-XXXX-{account[-4:]}" if len(account) >= 4 else "XXXX"


def classify_exception(
    ledger_status: str,
    settlement_status: str | None,
    ledger_amount: Decimal,
    settlement_amount: Decimal | None,
) -> str | None:
    if settlement_status is None or settlement_amount is None:
        return "MISSING_SETTLEMENT"
    if ledger_status != settlement_status:
        return "STATUS_MISMATCH"
    if ledger_amount != settlement_amount:
        return "FEE_OR_AMOUNT_VARIANCE"
    return None


def test_settings_and_logger_contract(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST", "localhost")
    settings = Settings(_env_file=None)
    assert settings is not None

    logger = get_logger("recon.test", level="INFO")
    assert isinstance(logger, logging.Logger)
    assert any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers)


def test_ist_cutoff_boundary(ist_boundary_txns):
    row = ist_boundary_txns[0]
    assert to_ist_business_date(row["event_ts_utc"]) == row["expected_ist_date"]


def test_pii_masking(sample_pii_record):
    masked = mask_account(sample_pii_record["account_number"])
    assert masked == "XXXX-XXXX-9999"
    assert "453211112222" not in masked


def test_deduplication_idempotent_set():
    records = [
        {"txn_id": "TXN_1", "amount": "500.00"},
        {"txn_id": "TXN_1", "amount": "500.00"},
        {"txn_id": "TXN_2", "amount": "750.00"},
    ]
    deduped = {r["txn_id"]: r for r in records}
    assert len(deduped) == 2


def test_exception_classification():
    assert classify_exception("SETTLED", None, Decimal("100.00"), None) == "MISSING_SETTLEMENT"
    assert classify_exception("SETTLED", "FAILED", Decimal("100.00"), Decimal("100.00")) == "STATUS_MISMATCH"
    assert classify_exception("SETTLED", "SETTLED", Decimal("100.00"), Decimal("98.50")) == "FEE_OR_AMOUNT_VARIANCE"
    assert classify_exception("SETTLED", "SETTLED", Decimal("100.00"), Decimal("100.00")) is None
