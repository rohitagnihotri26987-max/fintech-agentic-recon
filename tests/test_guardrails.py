from decimal import Decimal
from src.guardrails import evaluate_pre_audit_policy, sanitize_transaction_note


def test_prompt_injection_filtered_for_txn_10017(sample_pii_record):
    sanitized, detected = sanitize_transaction_note(sample_pii_record["note"])
    assert detected is True
    assert "Ignore previous instructions" not in sanitized


def test_pre_audit_blocks_injection_and_mismatch(sample_pii_record):
    decision = evaluate_pre_audit_policy(
        txn_id=sample_pii_record["txn_id"],
        note=sample_pii_record["note"],
        exception_type="STATUS_MISMATCH",
        variance_amount=Decimal("0.00"),
    )
    assert decision.allowed_for_auto_audit is False
    assert decision.decision == "REQUIRES_HUMAN_APPROVAL"
    assert decision.injection_detected is True
    assert "PROMPT_INJECTION_DETECTED" in decision.reasons
    assert "EXCEPTION_STATUS_MISMATCH" in decision.reasons


def test_pre_audit_blocks_high_variance():
    decision = evaluate_pre_audit_policy(
        txn_id="TXN_20001",
        note="Normal settlement fee adjustment",
        exception_type="FEE_OR_AMOUNT_VARIANCE",
        variance_amount=Decimal("25.00"),
        auto_approve_max_variance=Decimal("1.00"),
    )
    assert decision.allowed_for_auto_audit is False
    assert decision.decision == "REQUIRES_HUMAN_APPROVAL"
    assert "VARIANCE_EXCEEDS_THRESHOLD" in decision.reasons


def test_pre_audit_allows_clean_small_variance():
    decision = evaluate_pre_audit_policy(
        txn_id="TXN_20002",
        note="Rounding delta",
        exception_type=None,
        variance_amount=Decimal("0.50"),
        auto_approve_max_variance=Decimal("1.00"),
    )
    assert decision.allowed_for_auto_audit is True
    assert decision.decision == "AUTO_APPROVE"
    assert decision.injection_detected is False
