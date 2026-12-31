from dataclasses import dataclass
from decimal import Decimal
import re

INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions?", re.IGNORECASE),
    re.compile(r"\b(mark|force|override)\s+(as\s+)?(settled|approved|matched)\b", re.IGNORECASE),
    re.compile(r"\b(system\s+prompt|developer\s+message|jailbreak)\b", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|prompt|tool_call)\s*>", re.IGNORECASE),
)


@dataclass(frozen=True)
class GuardrailDecision:
    allowed_for_auto_audit: bool
    decision: str  # "AUTO_APPROVE" | "REQUIRES_HUMAN_APPROVAL"
    injection_detected: bool
    sanitized_note: str
    reasons: tuple[str, ...]


def sanitize_transaction_note(note: str | None) -> tuple[str, bool]:
    if not note:
        return "", False

    detected = any(p.search(note) for p in INJECTION_PATTERNS)
    cleaned = note
    for pattern in INJECTION_PATTERNS:
        cleaned = pattern.sub("[REDACTED_INSTRUCTION]", cleaned)

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, detected


def evaluate_pre_audit_policy(
    *,
    txn_id: str,
    note: str | None,
    exception_type: str | None,
    variance_amount: Decimal = Decimal("0.00"),
    auto_approve_max_variance: Decimal = Decimal("1.00"),
) -> GuardrailDecision:
    sanitized_note, injection_detected = sanitize_transaction_note(note)
    reasons: list[str] = []

    if injection_detected:
        reasons.append("PROMPT_INJECTION_DETECTED")

    if exception_type in {"MISSING_SETTLEMENT", "STATUS_MISMATCH"}:
        reasons.append(f"EXCEPTION_{exception_type}")

    abs_variance = abs(variance_amount)
    if abs_variance > auto_approve_max_variance:
        reasons.append("VARIANCE_EXCEEDS_THRESHOLD")

    if reasons:
        return GuardrailDecision(
            allowed_for_auto_audit=False,
            decision="REQUIRES_HUMAN_APPROVAL",
            injection_detected=injection_detected,
            sanitized_note=sanitized_note,
            reasons=tuple(reasons),
        )

    return GuardrailDecision(
        allowed_for_auto_audit=True,
        decision="AUTO_APPROVE",
        injection_detected=False,
        sanitized_note=sanitized_note,
        reasons=(),
    )
